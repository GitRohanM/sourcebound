"""Aggregate allowlisted measurements. A valid span cannot certify factual support."""

import math
from collections import Counter
from statistics import mean
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from apps.api.contracts import Digest, Strict
from evals.dataset import Case
from ingestion.corpus import digest
from retrieval.encoders import FIXTURE
from retrieval.indexes import INDEXES

from .trial import VARIANTS, Pair, Result, Variant

Count = Annotated[int, Field(ge=0)]
Millis = Annotated[float, Field(ge=0)]
RunID = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


class Limits(Strict):
    extra_calls: Count
    extra_tokens: Count
    p95_added_ms: Millis


class Config(Strict):
    corpus: Digest
    split_id: Digest
    dataset: Digest
    code: Digest
    encoder: Literal["fixture-words-v3", "gemini-embedding-2", "gemini-embedding-001"]
    generator: Literal["extractive-v1", "gemini-helium", "gemini-3.5-flash-lite"]
    grader: Literal["overlap-v1", "gemini-3.5-flash-lite"]
    retrieval_k: Literal[8] = 8
    selected_k: Literal[5] = 5
    max_output_tokens: Literal[3072] | None
    prompt: Digest
    fallback: Literal[False] = False
    cache: Literal[False] = False
    timing: Literal["cold", "warm"]
    timeout_seconds: Millis
    limits: Limits | None

    @property
    def live(self):
        return self.generator != "extractive-v1"

    @model_validator(mode="after")
    def matching_models(self) -> Self:
        if self.corpus != INDEXES[self.encoder] or self.live != (self.encoder != FIXTURE):
            raise ValueError("Mismatched retrieval index")
        if self.live != (self.grader == "gemini-3.5-flash-lite") or self.live != (
            self.max_output_tokens is not None
        ):
            raise ValueError("Mismatched model settings")
        return self


class Run(Strict):
    id: RunID
    commit: str = Field(pattern=r"^[a-f0-9]{40}$")
    dirty: bool
    stage: Literal["pilot", "development", "heldout", "recording"]
    config: Config


class Audit(Strict):
    fingerprint: Digest
    reviewer: str = Field(min_length=1)
    supported: list[bool]
    facts: list[bool]
    correct_refusal: bool | None
    release_replay: bool = False

    def check(self, case: Case, result: Result):
        if (
            self.fingerprint != digest(case.fingerprint, result.fingerprint)
            or not self.reviewer.strip()
        ):
            raise ValueError("Stale or unsigned audit")
        if len(self.supported) != len(result.claims) or len(self.facts) != len(case.facts):
            raise ValueError("Audit all claims and required facts")
        if (self.correct_refusal is not None) != (result.outcome == "abstained"):
            raise ValueError("Audit the reason for each refusal")
        if self.correct_refusal and case.expected == "answer":
            raise ValueError("An answerable question cannot be a correct refusal")
        if not result.claims and any(self.facts):
            raise ValueError("No facts can be credited without an answer")

    @property
    def complete(self):
        return bool(self.supported) and all(self.supported) and all(self.facts)


class Distribution(Strict):
    n: Count
    p50: float | None
    p95: float | None

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.n == 0:
            if self.p50 is not None or self.p95 is not None:
                raise ValueError("Missing percentiles must be null")
        elif self.p50 is None or self.p95 is None or self.p50 > self.p95:
            raise ValueError("Invalid percentiles")
        return self


def distribution(values):
    ordered = sorted(v for v in values if v is not None)

    def percentile(p):
        return round(ordered[math.ceil(len(ordered) * p) - 1], 3) if ordered else None

    return Distribution(n=len(ordered), p50=percentile(0.5), p95=percentile(0.95))


class Fraction(Strict):
    count: Count
    total: Count

    @model_validator(mode="after")
    def valid(self) -> Self:
        if self.count > self.total:
            raise ValueError("Invalid numerator")
        return self


class Scores(Strict):
    retrieval_n: Count
    section_recall_at_8: float | None = Field(ge=0, le=1)
    complete_coverage_at_8: Fraction
    valid_citations: Fraction
    supported_claims: Fraction | None
    required_facts: Fraction | None
    correct_refusals: Fraction | None
    false_refusals: Fraction | None


class Measures(Strict):
    answered: Count
    abstained: Count
    clarification: Count
    service_errors: Count
    timed_errors: Count
    retries: Count
    searches: Count
    grades: Count
    generations: Count
    provider_calls: Count
    tokens: Count | None
    first_claim_ms: Distribution
    terminal_ms: Distribution
    audited: Count
    scores: Scores | None


class Changes(Strict):
    changed: Count
    audited_changes: Count
    recovered: Count | None
    lost: Count | None
    overturned_refusals: Count | None
    newly_unsupported_answers: Count | None
    newly_unsupported_claims: Count | None
    prevented_unsupported_answers: Count | None
    extra_calls: int
    extra_tokens: int | None
    added_terminal_ms: Distribution


class Projection(Strict):
    sample: Count
    target_cases: Literal[40]
    calls: Count
    tokens: Count | None
    reserved_tokens: Count | None


Reason = Literal[
    "pilot_only",
    "fixture_only",
    "labels_pending",
    "audits_pending",
    "missing_usage",
    "no_net_recovery",
    "new_unsupported",
    "over_budget",
    "no_budget",
    "service_failure",
]


class Decision(Strict):
    retry: bool
    reasons: list[Reason]


class Report(Strict):
    schema_version: Literal[1] = 1
    run: Run
    split: Literal["development", "heldout"]
    cases: Count
    approved_labels: Count
    variants: dict[Variant, Measures]
    comparisons: dict[Literal["A_to_B", "B_to_C"], Changes]
    projection: Projection | None
    decision: Decision

    @model_validator(mode="after")
    def consistent(self) -> Self:
        expected = {"pilot": 5, "development": 40, "heldout": 20}[self.run.stage]
        if self.cases != expected or self.approved_labels > self.cases:
            raise ValueError("Incorrect sample sizes")
        if self.decision.retry == bool(self.decision.reasons):
            raise ValueError("Inconsistent retry decision")
        if self.split == "development":
            if (
                self.run.stage == "heldout"
                or not self.projection
                or self.projection.sample != self.cases
                or set(self.variants) != set(VARIANTS)
                or set(self.comparisons) != {"A_to_B", "B_to_C"}
            ):
                raise ValueError("Incomplete development comparison")
            for name, delta in self.comparisons.items():
                before, after = [self.variants[k] for k in name.split("_to_")]
                if not 0 <= delta.audited_changes <= delta.changed <= self.cases:
                    raise ValueError("Invalid changed answer counts")
                if (
                    delta.added_terminal_ms.n != self.cases
                    or delta.extra_calls != after.provider_calls - before.provider_calls
                ):
                    raise ValueError("Unpaired resource counts")
                tokens = (
                    None if None in (before.tokens, after.tokens) else after.tokens - before.tokens
                )
                if tokens != delta.extra_tokens:
                    raise ValueError("Invalid usage difference")
                counts = (
                    delta.recovered,
                    delta.lost,
                    delta.newly_unsupported_answers,
                    delta.newly_unsupported_claims,
                    delta.overturned_refusals,
                    delta.prevented_unsupported_answers,
                )
                available = (
                    self.approved_labels == self.cases and delta.audited_changes == delta.changed
                )
                if any((value is not None) != available for value in counts):
                    raise ValueError("Missing or unreviewed comparison counts")
                if available and (
                    delta.recovered + delta.lost > delta.changed
                    or delta.newly_unsupported_answers > delta.changed
                ):
                    raise ValueError("Inconsistent comparison")
            if self.decision != decide(
                self.run, self.approved_labels, self.variants, self.comparisons["B_to_C"]
            ):
                raise ValueError("Decision does not follow the evidence")
        elif (
            self.run.stage != "heldout"
            or self.approved_labels != 20
            or not self.run.config.live
            or self.comparisons
            or self.projection
            or set(self.variants) != {"C" if self.decision.retry else "B"}
        ):
            raise ValueError("Sealed report must use one frozen policy")
        for key, m in self.variants.items():
            if not self.run.config.live and (m.provider_calls or m.tokens is not None):
                raise ValueError("Fixture run cannot have provider usage")
            if (key != "C" and m.retries) or (key == "A" and m.grades) or m.retries > self.cases:
                raise ValueError("Unexpected workflow steps")
            if self.split == "heldout" and (
                m.audited != 20
                or not m.scores
                or not m.scores.correct_refusals
                or m.scores.correct_refusals.total != 5
                or not m.scores.false_refusals
                or m.scores.false_refusals.total != 15
            ):
                raise ValueError("Invalid final refusal denominators")
            if m.answered + m.abstained + m.clarification + m.service_errors != self.cases:
                raise ValueError("Outcome count mismatch")
            if m.audited > self.approved_labels or bool(m.scores) != bool(self.approved_labels):
                raise ValueError("Unapproved scores")
            if m.scores and (
                m.scores.retrieval_n > self.approved_labels
                or m.scores.complete_coverage_at_8.total != m.scores.retrieval_n
                or (m.scores.section_recall_at_8 is None) != (m.scores.retrieval_n == 0)
                or (
                    m.audited == 0
                    and any(
                        (
                            m.scores.supported_claims,
                            m.scores.required_facts,
                            m.scores.correct_refusals,
                        )
                    )
                )
            ):
                raise ValueError("Inconsistent review denominators")
            if (
                m.terminal_ms.n != self.cases
                or m.first_claim_ms.n > self.cases
                or any(item.n and item.p50 < 0 for item in (m.terminal_ms, m.first_claim_ms))
            ):
                raise ValueError("Incorrect timing denominator")
        return self


def total_tokens(rows):
    if any(r.costs.calls and r.costs.tokens is None for r in rows) or not any(
        r.costs.calls for r in rows
    ):
        return None
    return sum(r.costs.tokens or 0 for r in rows)


def scores(rows):
    if not rows:
        return None
    recalls = []
    citations = 0
    support = []
    facts = []
    correct = []
    false = []
    for case, result, audit in rows:
        if case.expected == "answer":
            target = {f.section for f in case.facts}
            found = {(p.source, p.anchor) for p in result.top8}
            recalls.append(len(target & found) / len(target))
            false.append(result.outcome == "abstained")
        # Every emitted citation was revalidated. Invalid attempts are separate service errors.
        citations += sum(len(c.citations) for c in result.claims)
        if audit is not None:
            support.extend(audit.supported)
            facts.extend(audit.facts)
            if case.expected != "answer":
                correct.append(bool(audit.correct_refusal))

    def fraction(values):
        return Fraction(count=sum(values), total=len(values)) if values else None

    return Scores(
        retrieval_n=len(recalls),
        section_recall_at_8=round(mean(recalls), 6) if recalls else None,
        complete_coverage_at_8=Fraction(count=recalls.count(1), total=len(recalls)),
        valid_citations=Fraction(count=citations, total=citations),
        supported_claims=fraction(support),
        required_facts=fraction(facts),
        correct_refusals=fraction(correct),
        false_refusals=fraction(false),
    )


def measure(cases, quality, timing, approved, audits):
    reviewed = [
        (c, r, audits.get(c.id)) for c, r in zip(cases, quality, strict=True) if c.id in approved
    ]
    for c, r, a in reviewed:
        if a is not None:
            a.check(c, r)

    def count(outcome):
        return sum(r.outcome == outcome for r in quality)

    return Measures(
        answered=count("answered"),
        abstained=count("abstained"),
        clarification=count("clarification"),
        service_errors=count("error"),
        timed_errors=sum(r.outcome == "error" for r in timing),
        retries=sum(r.costs.searches == 2 for r in quality),
        searches=sum(r.costs.searches for r in quality),
        grades=sum(r.costs.grades for r in quality),
        generations=sum(r.costs.generations for r in quality),
        provider_calls=sum(r.costs.calls for r in quality),
        tokens=total_tokens(quality),
        first_claim_ms=distribution(r.first_claim_ms for r in timing),
        terminal_ms=distribution(r.terminal_ms for r in timing),
        audited=sum(a is not None for _, _, a in reviewed),
        scores=scores(reviewed),
    )


def changes(cases, pairs, before, after, approved, audits, variants):
    changed = 0
    audited = []
    delta = []
    for case, pair in zip(cases, pairs, strict=True):
        left, right = pair.outcomes()[before], pair.outcomes()[after]
        delta.append(pair.timing[after].terminal_ms - pair.timing[before].terminal_ms)
        if decision_key(left) == decision_key(right):
            continue
        changed += 1
        a, b = audits[before].get(case.id), audits[after].get(case.id)
        if case.id in approved and a and b:
            audited.append((case, a, b, left, right))
    ready = len(audited) == changed and all(c.id in approved for c in cases)

    def number(predicate):
        return sum(predicate(c, a, b, l, r) for c, a, b, l, r in audited) if ready else None

    def unsupported(a):
        return a.supported.count(False)

    def unsupported_texts(a, result):
        return Counter(
            claim.text for claim, ok in zip(result.claims, a.supported, strict=True) if not ok
        )

    prev, post = variants[before], variants[after]
    return Changes(
        changed=changed,
        audited_changes=len(audited),
        recovered=number(
            lambda c, a, b, l, r: c.expected == "answer" and l.outcome == "abstained" and b.complete
        ),
        lost=number(lambda c, a, b, l, r: c.expected == "answer" and a.complete and not b.complete),
        overturned_refusals=number(
            lambda c, a, b, l, r: bool(a.correct_refusal) and r.outcome == "answered"
        ),
        newly_unsupported_answers=number(
            lambda c, a, b, l, r: unsupported(a) == 0 and unsupported(b) > 0
        ),
        newly_unsupported_claims=number(
            lambda c, a, b, l, r: (unsupported_texts(b, r) - unsupported_texts(a, l)).total()
        ),
        prevented_unsupported_answers=number(
            lambda c, a, b, l, r: unsupported(a) > 0 and r.outcome != "error" and not unsupported(b)
        ),
        extra_calls=post.provider_calls - prev.provider_calls,
        extra_tokens=None if None in (prev.tokens, post.tokens) else post.tokens - prev.tokens,
        added_terminal_ms=distribution(delta),
    )


def decision_key(result):
    last = result.events[-1]
    return (
        result.outcome,
        getattr(last, "message", None),
        getattr(last, "code", None),
        [(c.text, c.citations) for c in result.claims],
    )


def decide(run, approved, variants, delta):
    reasons = []
    if run.stage == "pilot":
        reasons.append("pilot_only")
    if not run.config.live:
        reasons.append("fixture_only")
    if approved != 40:
        reasons.append("labels_pending")
    if any(m.audited != 40 for m in variants.values()):
        reasons.append("audits_pending")
    if any(m.service_errors or m.timed_errors for m in variants.values()):
        reasons.append("service_failure")
    if delta.recovered is not None and delta.recovered <= delta.lost:
        reasons.append("no_net_recovery")
    if (
        delta.newly_unsupported_answers
        or delta.newly_unsupported_claims
        or delta.overturned_refusals
    ):
        reasons.append("new_unsupported")
    budget = run.config.limits
    if not budget:
        reasons.append("no_budget")
    if delta.extra_tokens is None or delta.recovered is None:
        reasons.append("missing_usage" if delta.extra_tokens is None else "audits_pending")
    elif budget and (
        delta.extra_calls > budget.extra_calls
        or delta.extra_tokens > budget.extra_tokens
        or delta.added_terminal_ms.p95 > budget.p95_added_ms
    ):
        reasons.append("over_budget")
    return Decision(retry=not reasons, reasons=list(dict.fromkeys(reasons)))


def summarize(run: Run, cases, pairs: list[Pair], approved, audits):
    approved = {c.id for c in cases} & approved
    variants = {
        v: measure(
            cases,
            [p.outcomes()[v] for p in pairs],
            [p.timing[v] for p in pairs],
            approved,
            audits[v],
        )
        for v in VARIANTS
    }
    comparisons = {
        a + "_to_" + b: changes(cases, pairs, a, b, approved, audits, variants)
        for a, b in [("A", "B"), ("B", "C")]
    }
    # B is a snapshot of C. Count the actual two quality and three timing passes only.
    physical = [r for p in pairs for r in (p.a, p.c, *p.timing.values())]
    scale = 40 / len(cases)
    tokens = total_tokens(physical)
    projection = Projection(
        sample=len(cases),
        target_cases=40,
        calls=math.ceil(scale * sum(r.costs.calls for r in physical)),
        tokens=math.ceil(tokens * scale) if tokens is not None else None,
        reserved_tokens=math.ceil(scale * sum(r.costs.reserved for r in physical))
        if run.config.live
        else None,
    )
    return Report(
        run=run,
        split="development",
        cases=len(cases),
        approved_labels=len(approved),
        variants=variants,
        comparisons=comparisons,
        projection=projection,
        decision=decide(run, len(approved), variants, comparisons["B_to_C"]),
    )
