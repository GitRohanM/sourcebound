"""One request, one immutable scope, at most one corrective retrieval."""

import asyncio
import json
import logging
import re
from contextlib import aclosing
from time import perf_counter
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from .contracts import Claim, Done, Error, Example, Passage, Query, Retrieval, Status
from .database import Scope
from .evidence import (
    UNTRUSTED,
    Answer,
    BadEvidence,
    Grade,
    check_scope,
    merge_grades,
    select,
    timeout_excerpts,
    validate_answer,
)
from .examples import find_example
from .grading import GradeIssue, GradingError
from .providers import Quota, Retryable, StorageFailure
from .requests import Route, route, unclear, wants_code, without_sample

LOG = logging.getLogger("uvicorn.error.sourcebound")
# The web client stops waiting after 90 s. Leave room for auth, catalog, recording and delivery.
BETA_WORKFLOW_SECONDS = 75
# Releases that outlive a cancelled request. The event loop keeps only weak references.
CLOSING = set()
STANDALONE = (
    "Please ask this as a complete question that names the topic. "
    "A follow-up needs more calls than your allowance has left. No calls were used."
)
NO_CODE = (
    "The cited passages have no complete code example. Open a citation to read more of the page."
)
IDENTIFIERS = re.compile(r"--[\w-]+|\x60[^\x60]+\x60|\b\w+_\w+\b|\b[A-Z]\w*[A-Z]\w*\b")


class State(TypedDict, total=False):
    query: Query
    scope: Scope
    question: str
    search_text: str
    saved_vector: object
    attempt: int
    rows: list[Passage]
    selected: list[Passage]
    grade: Grade
    search: str
    next_stage: str
    outcome: str
    message: str
    provider: str
    claims: list
    show_code: bool
    example: Example | None


def finish(outcome, message):
    return {"next_stage": END, "outcome": outcome, "message": message}


def error_types(exc):
    """Class names of an error and its explicit causes. Messages can contain private input."""
    names = []
    while exc is not None and len(names) < 4:
        names.append(type(exc).__name__)
        exc = exc.__cause__
    return names


class Workflow:
    def __init__(self, store, model, *, corrective=True, timeout=15):
        self.store = store
        self.model = model
        self.corrective = corrective
        self.timeout = timeout
        graph = StateGraph(State)
        for name in ("prepare", "retrieve", "grade", "correct", "generate"):
            graph.add_node(name, getattr(self, name))
            graph.add_conditional_edges(name, lambda state: state["next_stage"])
        graph.add_edge(START, "prepare")
        self.graph = graph.compile()

    async def prepare(self, state):
        """Settle the question and confirm that a full answer fits before spending a call."""
        query, scope = state["query"], state["scope"]
        text = query.question
        saved = None
        if not scope.pages:
            return finish("abstained", "No pages are selected. Select at least one source.")
        kind = route(text)
        if kind is Route.AMBIGUOUS:
            return finish("clarification", unclear(text))
        if kind is Route.FOLLOW_UP:
            history = [
                t.question
                for t in query.history
                if t.revision == scope.revision
                and t.document_ids
                and set(t.document_ids) <= set(scope.pages)
            ]
            if (
                history
                and self.model.planned
                and not await self.model.admit(text, scope.encoder, history=history)
            ):
                return finish("clarification", STANDALONE)
            rewrite = await self.model.rewrite(text, history) if history else None
            if not rewrite or any(token not in rewrite for token in IDENTIFIERS.findall(text)):
                return finish(
                    "clarification",
                    "Please restate the question with the relevant topic or identifier.",
                )
            if problem := unclear(rewrite):
                return finish("clarification", problem)
            text = rewrite
        elif self.model.planned:
            saved = self.store.saved_vector(scope, query, text)
            if not await self.model.admit(text, scope.encoder, cached=saved is not None):
                raise Quota
        # The app shows the docs' code by itself. If the model looked for it too, it could only
        # describe the code in a sentence, or decline when no line says "example".
        show = state["show_code"] and (wants_code(query.question) or wants_code(text))
        return {
            "question": without_sample(text) if show else text,
            "show_code": show,
            "search_text": text,
            "saved_vector": saved,
            "next_stage": "retrieve",
        }

    async def retrieve(self, state):
        saved = state.get("saved_vector") if state["attempt"] == 1 else None
        rows, search = await self.store.retrieve(
            state["scope"],
            state["query"],
            state["search_text"],
            state["attempt"],
            self.model,
            **({"vector": saved} if saved is not None else {}),
        )
        check_scope(state["scope"], rows)
        prior = {r.id for r in state["selected"]}
        safe = [r for r in rows[:8] if r.id not in prior and not UNTRUSTED.search(r.text)]
        return {"rows": safe, "search": search, "next_stage": "grade"}

    async def grade(self, state):
        old = state.get("grade")
        gaps = [p.topic for p in old.parts if not p.evidence] if old else []
        rows = state["rows"]
        grade = Grade.model_validate(await self.model.grade(state["question"], rows, gaps))
        # A retry may cite only this attempt's candidates. Preserve earlier support separately.
        if old:
            select(grade, rows, state["scope"])
            grade = merge_grades(old, grade)
        selected, grade = select(grade, state["selected"] + rows, state["scope"])
        missing = [p.topic for p in grade.parts if not p.evidence]
        result = {"grade": grade, "selected": selected}
        if not missing:
            return {**result, "next_stage": "generate"}
        if state["attempt"] == 1 and self.corrective:
            return {**result, "next_stage": "correct", "search_text": " ".join(missing)}
        message = "The selected pages do not establish " + ", ".join(missing) + "."
        return {**result, **finish("abstained", message)}

    async def correct(self, state):
        if state["attempt"] != 1:
            raise RuntimeError("Retry limit")
        return {"attempt": 2, "next_stage": "retrieve"}

    async def generate(self, state):
        provider = "fixture" if self.model.mode == "fixture" else "gemini"
        try:
            answer = await asyncio.wait_for(
                self.model.generate(state["question"], state["grade"]), self.timeout
            )
        except (Retryable, TimeoutError):
            if not self.model.fallback:
                raise
            provider = "groq"
            answer = await asyncio.wait_for(
                self.model.generate(state["question"], state["grade"], fallback=True), self.timeout
            )
        claims = validate_answer(
            Answer.model_validate(answer), state["grade"], state["selected"], state["scope"]
        )
        result = {"provider": provider, "claims": claims}
        if not state["show_code"]:
            return {**result, **finish("answered", "")}
        example = find_example(state["question"], claims, state["selected"])
        return {**result, "example": example, **finish("answered", "" if example else NO_CODE)}

    async def events(
        self, query, scope, request_id, *, tester=None, timeout_evidence=False, examples=False
    ):
        start = perf_counter()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + BETA_WORKFLOW_SECONDS if tester is not None else None
        if self.model.planned:
            self.model.deadline = deadline
        state = State(
            query=query,
            scope=scope,
            attempt=1,
            selected=[],
            rows=[],
            search="none",
            next_stage="prepare",
            show_code=examples,
        )
        seq = 0
        sent_retrieval = False
        emitted = 0
        outcome = "cancelled"
        first_claim_ms = None
        citations = 0
        timings = {}
        failed_stage = None
        grade_failure = None
        errors = []

        async def release():
            try:
                await self.model.release()
            except (DatabaseError, PoolTimeout, TimeoutError):
                LOG.warning("Unused capacity for %s stays held until it expires", request_id)

        async def record():
            if tester is None:
                return
            # The balance is correct as soon as the terminal event arrives.
            if self.model.planned:
                await release()
            # Commit before sending the terminal event so an immediate vote can succeed.
            elapsed = round((perf_counter() - start) * 1000)
            try:
                await self.store.record(
                    tester, request_id, outcome, elapsed, first_claim_ms, citations
                )
            except (DatabaseError, PoolTimeout, TimeoutError):
                LOG.warning("Beta metrics unavailable for %s", request_id)

        def event(kind, **data):
            nonlocal seq
            seq += 1
            return kind(
                seq=seq,
                request_id=request_id,
                revision=scope.revision,
                attempt=state["attempt"],
                **data,
            )

        def retrieval():
            nonlocal sent_retrieval
            passages = (
                (state["selected"] + state["rows"])[:5]
                if state["next_stage"] == "grade"
                else state["selected"]
            )
            check_scope(scope, passages)
            item = event(
                Retrieval, passages=passages, document_ids=list(scope.pages), search=state["search"]
            )
            sent_retrieval = True
            return item

        try:
            previous = None
            step_start = start
            updates = self.graph.astream(
                state, stream_mode="values", config={"recursion_limit": 12}
            )

            async def next_update():
                # Don't carry the cancellation scope across an SSE yield to the consumer.
                if deadline is not None and loop.time() >= deadline:
                    raise TimeoutError
                async with asyncio.timeout_at(deadline):
                    return await anext(updates, None)

            with tracing_context(enabled=False):
                async with aclosing(updates):
                    while (update := await next_update()) is not None:
                        now = perf_counter()
                        if previous:
                            timings[previous] = round((now - step_start) * 1000)
                        state = update
                        stage = state["next_stage"]
                        if stage == "generate" or stage == END and not sent_retrieval:
                            yield retrieval()
                        if stage != END:
                            yield event(Status, stage=stage, mode=self.model.mode)
                            previous = f"{state['attempt']}.{stage}"
                            step_start = perf_counter()
            for text, refs in state.get("claims", []):
                claim = event(Claim, text=text, citations=refs, provider=state["provider"])
                if emitted == 0:
                    first_claim_ms = round((perf_counter() - start) * 1000)
                emitted += 1
                citations += len(refs)
                yield claim
            outcome = state["outcome"]
            await record()
            yield event(
                Done, outcome=outcome, message=state["message"], example=state.get("example")
            )
        except Exception as exc:  # noqa: BLE001 - a connected stream needs a safe terminal event
            # Never expose SDK messages, prompts or the original input on the wire.
            stage = state["next_stage"]
            errors = error_types(exc)
            if previous and previous not in timings:
                failed_stage = previous
                timings[previous] = round((perf_counter() - step_start) * 1000)
            if isinstance(exc, StorageFailure):
                code = "unavailable"
            elif isinstance(exc, Quota):
                code = "quota"
            elif isinstance(exc, (TimeoutError, Retryable)):
                code = "timeout"
            elif stage == "grade":
                code = "grader"
                grade_failure = GradeIssue.OTHER
                if isinstance(exc, GradingError):
                    grade_failure = exc.reason
                elif isinstance(exc, BadEvidence):
                    grade_failure = GradeIssue.EVIDENCE
            elif isinstance(exc, BadEvidence):
                code = "citation"
            elif stage == "generate":
                code = "generation"
            else:
                code = "unavailable"
            if not sent_retrieval and stage == "grade":
                yield retrieval()
            excerpts = []
            if (
                tester is not None
                and timeout_evidence
                and code == "timeout"
                and stage == "generate"
                and sent_retrieval
                and not emitted
            ):
                try:
                    excerpts = timeout_excerpts(state["grade"], state["selected"], scope)
                except BadEvidence:
                    code = "citation"
            outcome = code
            await record()
            yield event(Error, code=code, incomplete=bool(emitted), excerpts=excerpts)
        finally:
            failures = [f.value for f in getattr(self.model, "failures", [])]
            retries = getattr(self.model, "grade_retries", 0)
            repairs = {k.value: n for k, n in getattr(self.model, "repairs", {}).items() if n}
            LOG.info(
                json.dumps(
                    {
                        "request_id": request_id,
                        "revision": scope.revision,
                        "outcome": outcome,
                        "attempts": state["attempt"],
                        "claims": emitted,
                        "first_claim_ms": first_claim_ms,
                        "provider": state.get("provider", self.model.mode),
                        "encoder": scope.encoder,
                        "models": getattr(self.model, "models", [self.model.mode]),
                        "usage": vars(self.model.usage),
                        "timings_ms": timings,
                        "failed_stage": failed_stage,
                        **({"grade_failure": grade_failure.value} if grade_failure else {}),
                        **({"grade_repairs": repairs} if repairs else {}),
                        **({"grade_retries": retries} if retries else {}),
                        **({"provider_failures": failures} if failures else {}),
                        **({"error_types": errors} if errors else {}),
                        "total_ms": round(1000 * (perf_counter() - start)),
                    }
                )
            )
            if self.model.planned and self.model.held:
                # A disconnect cancels this request, so finish the release in its own task.
                task = asyncio.create_task(release())
                CLOSING.add(task)
                task.add_done_callback(CLOSING.discard)
                await asyncio.shield(task)
