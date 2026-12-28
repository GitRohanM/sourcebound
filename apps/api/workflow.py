"""One request, one immutable scope, at most one corrective retrieval."""

import asyncio
import json
import logging
import re
from time import perf_counter
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from .contracts import Claim, Done, Error, Passage, Query, Retrieval, Status
from .database import Scope
from .evidence import (
    UNTRUSTED,
    Answer,
    BadEvidence,
    Grade,
    check_scope,
    merge_grades,
    select,
    validate_answer,
)
from .providers import Quota, Retryable

LOG = logging.getLogger("uvicorn.error.sourcebound")
FOLLOW_UP = re.compile(
    r"(?i)^(and\b|what about\b|how about\b|why\??$|(?:can|does|is|will|would) (?:it|that|this)\b)"
    r"|\b(?:use|apply|configure|call|change|disable) (it|that|those|them|this)\??$"
)
IDENTIFIERS = re.compile(r"--[\w-]+|\x60[^\x60]+\x60|\b\w+_\w+\b|\b[A-Z]\w*[A-Z]\w*\b")


class State(TypedDict, total=False):
    query: Query
    scope: Scope
    question: str
    search_text: str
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


def finish(outcome, message):
    return {"next_stage": END, "outcome": outcome, "message": message}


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
        query, scope = state["query"], state["scope"]
        text = query.question
        if not scope.pages:
            return finish("abstained", "No pages are selected. Select at least one source.")
        if FOLLOW_UP.search(text):
            history = [
                t.question
                for t in query.history
                if t.revision == scope.revision
                and t.document_ids
                and set(t.document_ids) <= set(scope.pages)
            ]
            rewrite = await self.model.rewrite(text, history) if history else None
            if not rewrite or any(token not in rewrite for token in IDENTIFIERS.findall(text)):
                return finish(
                    "clarification",
                    "Please restate the question with the relevant topic or identifier.",
                )
            text = rewrite
        return {"question": text, "search_text": text, "next_stage": "retrieve"}

    async def retrieve(self, state):
        rows, search = await self.store.retrieve(
            state["scope"], state["query"], state["search_text"], state["attempt"], self.model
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
        return {"provider": provider, "claims": claims, **finish("answered", "")}

    async def events(self, query, scope, request_id, *, tester=None):
        start = perf_counter()
        state = State(
            query=query,
            scope=scope,
            attempt=1,
            selected=[],
            rows=[],
            search="none",
            next_stage="prepare",
        )
        seq = 0
        sent_retrieval = False
        emitted = 0
        outcome = "cancelled"
        first_claim_ms = None
        citations = 0
        timings = {}

        async def record():
            if tester is None:
                return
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
            with tracing_context(enabled=False):
                async for update in self.graph.astream(
                    state, stream_mode="values", config={"recursion_limit": 12}
                ):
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
            yield event(Done, outcome=outcome, message=state["message"])
        except Exception as exc:  # noqa: BLE001 - a connected stream needs a safe terminal event
            # Never expose SDK messages, prompts or the original input on the wire.
            stage = state["next_stage"]
            if isinstance(exc, Quota):
                code = "quota"
            elif stage == "grade":
                code = "grader"
            elif isinstance(exc, BadEvidence):
                code = "citation"
            elif isinstance(exc, (TimeoutError, Retryable)):
                code = "timeout"
            elif stage == "generate":
                code = "generation"
            else:
                code = "unavailable"
            if not sent_retrieval and stage == "grade":
                yield retrieval()
            outcome = code
            await record()
            yield event(Error, code=code, incomplete=bool(emitted))
        finally:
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
                        "total_ms": round(1000 * (perf_counter() - start)),
                    }
                )
            )
