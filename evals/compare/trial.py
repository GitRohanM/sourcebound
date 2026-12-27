"""Drive the serving workflow with no labels, fallback or response cache."""

import re
from time import perf_counter
from typing import Literal
from uuid import uuid4

from pydantic import Field

from apps.api.contracts import Done, Event, Passage, Query, Retrieval, Span, Strict
from apps.api.database import Scope, Store
from apps.api.evidence import Answer, Draft, Grade, Part, validate_span
from apps.api.providers import Fixture, Live, Settings
from apps.api.workflow import Workflow, finish
from ingestion.corpus import digest

Variant = Literal["A", "B", "C"]
VARIANTS = ("A", "B", "C")


def chunks(row):
    """Pass all the text as consecutive citable ranges, even when a passage exceeds 600 characters."""
    for start in range(0, len(row.text), 600):
        quote = row.text[start : start + 600]
        if quote.strip():
            yield Span(passage_id=row.id, start=start, end=start + len(quote), quote=quote)


def words(text):
    return set(re.findall(r"\w{4,}", text.casefold())) - {
        "what",
        "which",
        "does",
        "when",
        "from",
        "with",
        "that",
        "fastapi",
    }


class Extractive(Fixture):
    """Label-blind plumbing check. No starter lookup or imitation of a live model."""

    async def grade(self, question, rows, gaps):
        topics = gaps or [
            s.strip() for s in re.split(r"(?i)\s+and\s+(?=wh|how|can|is|do)", question)
        ]
        parts = []
        for topic in topics:
            terms = words(topic)
            candidates = [s for p in rows for s in chunks(p)]
            best = max(candidates, key=lambda s: len(terms & words(s.quote)), default=None)
            sufficient = best and len(terms & words(best.quote)) >= max(1, len(terms) * 0.5)
            parts.append(Part(topic=topic, evidence=[best] if sufficient else []))
        return Grade(parts=parts)

    async def generate(self, question, grade, *, fallback=False):
        refs = [(p.topic, s) for p in grade.parts for s in p.evidence]
        claims = []
        for topic in dict.fromkeys(p.topic for p in grade.parts):
            i = max(
                (i for i, (t, _) in enumerate(refs) if t == topic),
                key=lambda i: len(words(question) & words(refs[i][1].quote)),
            )
            claims.append(Draft(text=refs[i][1].quote, references=[i]))
        return Answer(claims=claims)


class Costs(Strict):
    searches: int = Field(ge=0, le=2)
    grades: int = Field(ge=0, le=2)
    generations: int = Field(ge=0, le=1)
    calls: int = Field(ge=0)
    tokens: int | None = Field(ge=0)
    reserved: int = Field(ge=0)


class Result(Strict):
    events: list[Event]
    costs: Costs
    top8: list[Passage] = Field(max_length=8)
    first_claim_ms: float | None = Field(ge=0)
    terminal_ms: float = Field(ge=0)

    @property
    def outcome(self):
        last = self.events[-1]
        return last.outcome if isinstance(last, Done) else "error"

    @property
    def claims(self):
        return [e for e in self.events if e.type == "claim"]

    @property
    def fingerprint(self):
        return digest([e.model_dump(exclude={"request_id"}) for e in self.events])

    def check(self, scope):
        if not self.events or self.events[-1].type not in ("done", "error"):
            raise ValueError("Interrupted comparison")
        rows = []
        for seq, e in enumerate(self.events, 1):
            if (
                e.seq != seq
                or e.request_id != self.events[0].request_id
                or e.revision != scope.revision
            ):
                raise ValueError("Mismatched stream")
            if e.type in ("done", "error") and seq != len(self.events):
                raise ValueError("Duplicate terminal")
            if e.type == "retrieval":
                if tuple(e.document_ids) != scope.pages:
                    raise ValueError("Changed page set")
                rows = e.passages
            if e.type == "claim":
                for citation in e.citations:
                    validate_span(citation, rows, scope)
        if any(
            p.revision != scope.revision or p.source not in scope.pages for p in rows + self.top8
        ):
            raise ValueError("Unexpected evidence")
        if bool(self.claims) != (self.outcome == "answered"):
            raise ValueError("Inconsistent terminal")


class Trial(Workflow):
    """C exposes the exact first-pass stopping point needed for B. No second grader draw."""

    def __init__(self, store, model, variant: Variant, timeout):
        model.fallback = False
        self.variant = variant
        self.searches = self.grades = self.generations = 0
        self.first_rows = []
        self.stop = None
        super().__init__(store, model, corrective=variant == "C", timeout=timeout)

    def costs(self):
        u = self.model.usage
        return Costs(
            searches=self.searches,
            grades=self.grades,
            generations=self.generations,
            calls=u.calls,
            reserved=u.reserved,
            tokens=u.tokens if u.calls and u.token_reports == u.calls else None,
        )

    async def retrieve(self, state):
        self.searches += 1
        result = await super().retrieve(state)
        if result["search"] != "hybrid":
            raise RuntimeError("Comparison requires hybrid retrieval")
        if state["attempt"] == 1:
            self.first_rows = result["rows"]
        if self.variant == "A":
            # Keep the replay accurate. There is no grading stage in A.
            return {**result, **self.ungraded(result["rows"])}
        return result

    @staticmethod
    def ungraded(rows):
        # Feed the same generator all the text of the first five fused hits.
        rows = rows[:5]
        spans = [s for p in rows for s in chunks(p)]
        if not spans:
            return finish("abstained", "No passages available.")
        parts = [
            Part(topic="the question", evidence=spans[i : i + 5]) for i in range(0, len(spans), 5)
        ]
        return {"grade": Grade(parts=parts), "selected": rows, "next_stage": "generate"}

    async def grade(self, state):
        self.grades += 1
        result = await super().grade(state)
        if result["next_stage"] == "correct":
            gap = ", ".join(p.topic for p in result["grade"].parts if not p.evidence)
            self.stop = (result["selected"], state["search"], gap, self.costs())
        return result

    async def generate(self, state):
        self.generations += 1
        return await super().generate(state)

    async def run(self, query: Query, scope: Scope):
        events = []
        request_id = uuid4().hex
        started = perf_counter()
        first = stopped = None
        async for event in self.events(query, scope, request_id):
            elapsed = round((perf_counter() - started) * 1000, 3)
            if event.type == "claim" and first is None:
                first = elapsed
            if event.type == "status" and event.stage == "correct":
                rows, search, gap, costs = self.stop
                common = {"request_id": request_id, "revision": scope.revision, "attempt": 1}
                snapshot = [
                    *events,
                    Retrieval(
                        **common,
                        seq=event.seq,
                        passages=rows,
                        document_ids=list(scope.pages),
                        search=search,
                    ),
                    Done(
                        **common,
                        seq=event.seq + 1,
                        outcome="abstained",
                        message=f"The selected pages do not establish {gap}.",
                    ),
                ]
                stopped = Result(
                    events=snapshot,
                    costs=costs,
                    top8=self.first_rows,
                    first_claim_ms=None,
                    terminal_ms=elapsed,
                )
                stopped.check(scope)
            events.append(event)
        result = Result(
            events=events,
            costs=self.costs(),
            top8=self.first_rows,
            first_claim_ms=first,
            terminal_ms=elapsed,
        )
        result.check(scope)
        return result, stopped


class Pair(Strict):
    a: Result
    b: Result
    c: Result
    timing: dict[Variant, Result]

    def outcomes(self):
        return {"A": self.a, "B": self.b, "C": self.c}

    def check(self, scope):
        if set(self.timing) != set(VARIANTS):
            raise ValueError("Missing timing run")
        for result in [*self.outcomes().values(), *self.timing.values()]:
            result.check(scope)
        if self.a.outcome != "error" and self.b.outcome != "error" and self.a.top8 != self.b.top8:
            raise ValueError("Different first-pass candidates")
        if self.b.top8 != self.c.top8 or self.b.events[0].request_id != self.c.events[0].request_id:
            raise ValueError("Unpaired first pass")
        if self.c.costs.searches < 2 and self.c != self.b:
            raise ValueError("Unchanged decisions must share one outcome")
        if self.c.costs.searches == 2 and (
            self.b.outcome != "abstained" or self.b.costs.searches != 1
        ):
            raise ValueError("Invalid retry")
        ids = [r.events[0].request_id for r in [self.a, self.c, *self.timing.values()]]
        if len(set(ids)) != len(ids):
            raise ValueError("Timing must use independent uncached requests")


async def run_one(store, cfg: Settings, live, query, scope, variant, *, cold=False):
    if cold:
        # Start a fresh lazy pool so connection setup is part of the measured first search.
        store = Store(cfg.database_url.get_secret_value(), cache_queries=False)
        await store.pool.open()
    try:
        model = Live(cfg, store) if live else Extractive()
        return await Trial(store, model, variant, cfg.timeout).run(query, scope)
    finally:
        if cold:
            await store.pool.close()


async def compare(store, cfg, live, query, scope, index, *, cold=False):
    a, _ = await run_one(store, cfg, live, query, scope, "A")
    c, stopped = await run_one(store, cfg, live, query, scope, "C")
    # Rotate timing order to avoid always giving one variant the warmest database.
    offset = index % len(VARIANTS)
    timing = {}
    for key in VARIANTS[offset:] + VARIANTS[:offset]:
        timing[key], _ = await run_one(store, cfg, live, query, scope, key, cold=cold)
    pair = Pair(a=a, b=stopped or c, c=c, timing=timing)
    pair.check(scope)
    return pair
