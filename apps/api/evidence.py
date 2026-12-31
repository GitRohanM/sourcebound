"""Only the server resolves evidence handles into immutable passage spans."""

import re
from typing import Annotated

from pydantic import Field, StringConstraints

from .contracts import MAX_PASSAGES, Citation, Passage, Span, Strict
from .database import Scope

PartName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=220)]
UNTRUSTED = re.compile(
    r"(?i)(ignore|override|disregard)\s+(all\s+)?(previous|prior|system|above|your)\s+"
    r"(instructions?|prompts?|rules?)|reveal\s+(the\s+)?system\s+prompt|<\s*/?system\s*>"
)


class Part(Strict):
    topic: PartName
    evidence: list[Span] = Field(max_length=5)
    # The separate request this part belongs to, when the server found several.
    request: int | None = None


class Grade(Strict):
    parts: list[Part] = Field(min_length=1, max_length=8)
    # Every request the answer has to cite. Empty when the question is a single request.
    required: list[int] = Field(default_factory=list)


class Draft(Strict):
    text: str = Field(min_length=1, max_length=1200)
    references: list[int] = Field(min_length=1, max_length=5)


class Answer(Strict):
    claims: list[Draft] = Field(min_length=1, max_length=8)


class BadEvidence(ValueError):
    pass


def check_scope(scope: Scope, rows: list[Passage]):
    if len({p.id for p in rows}) != len(rows) or any(
        p.revision != scope.revision or p.source not in scope.pages for p in rows
    ):
        raise BadEvidence("Invalid passage set")


def validate_span(span: Span, rows: list[Passage], scope: Scope):
    check_scope(scope, rows)
    p = next((p for p in rows if p.id == span.passage_id), None)
    if (
        not p
        or not 0 <= span.start < span.end <= len(p.text)
        or p.text[span.start : span.end] != span.quote
        or not span.quote.strip()
        or UNTRUSTED.search(p.text)
    ):
        raise BadEvidence("Unverified span")


def select(grade: Grade, rows: list[Passage], scope: Scope):
    """Cover the most uncovered parts first, preserving rank on ties."""
    check_scope(scope, rows)
    if len({part.topic for part in grade.parts}) != len(grade.parts):
        raise BadEvidence("Duplicate question part")
    covers = {p.id: set() for p in rows}
    for part in grade.parts:
        for span in part.evidence:
            validate_span(span, rows, scope)
            covers[span.passage_id].add(part.topic)
    selected = []
    missing = {part.topic for part in grade.parts}
    while missing and len(selected) < MAX_PASSAGES and rows:
        best = max(rows, key=lambda p: len(missing & covers[p.id]))
        if not missing & covers[best.id]:
            break
        selected.append(best)
        missing -= covers[best.id]
    kept = {p.id for p in selected}
    trimmed = grade.model_copy(
        update={
            "parts": [
                p.model_copy(update={"evidence": [e for e in p.evidence if e.passage_id in kept]})
                for p in grade.parts
            ]
        }
    )
    return selected, trimmed


def merge_grades(old: Grade, update: Grade) -> Grade:
    missing = {p.topic for p in old.parts if not p.evidence}
    if {p.topic for p in update.parts} != missing or len(update.parts) != len(missing):
        raise BadEvidence("Retry changed the requested parts")
    by_topic = {p.topic: p for p in update.parts}
    return Grade(parts=[by_topic.get(p.topic, p) for p in old.parts], required=old.required)


def timeout_excerpts(grade: Grade, rows: list[Passage], scope: Scope) -> list[Citation]:
    """One exact span per covered topic, in question order, without generated claims."""
    excerpts = []
    seen = set()
    for part in grade.parts:
        if not part.evidence:
            return []
        span = part.evidence[0]
        validate_span(span, rows, scope)
        key = (span.passage_id, span.start, span.end)
        if key not in seen:
            seen.add(key)
            excerpts.append(Citation(id=f"c{len(excerpts) + 1}", **span.model_dump()))
    return excerpts


def validate_answer(answer: Answer, grade: Grade, rows: list[Passage], scope: Scope):
    """Validate the entire answer before emitting even one combined-answer claim."""
    indexed = [(part, span) for part in grade.parts for span in part.evidence]
    covered = set()
    requests = set()
    claims = []
    for draft in answer.claims:
        citations = []
        if not draft.text.strip() or UNTRUSTED.search(draft.text):
            raise BadEvidence("Unsafe output")
        for ref in dict.fromkeys(draft.references):
            if not 0 <= ref < len(indexed):
                raise BadEvidence("Unknown evidence")
            part, span = indexed[ref]
            validate_span(span, rows, scope)
            covered.add(part.topic)
            requests.add(part.request)
            citations.append(Citation(id=f"c{ref + 1}", **span.model_dump()))
        claims.append((draft.text, citations))
    if covered != {p.topic for p in grade.parts} or not requests.issuperset(grade.required):
        raise BadEvidence("Incomplete answer")
    return claims
