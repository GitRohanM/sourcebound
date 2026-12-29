"""Request-local evidence choices for the beta and safe server-side failure categories."""

import re
from enum import StrEnum
from typing import Annotated

from pydantic import Field

from .contracts import Passage, Span, Strict
from .evidence import Grade, Part


class GradeIssue(StrEnum):
    EMPTY = "empty_response"
    TRUNCATED = "output_limit"
    INCOMPLETE = "incomplete_response"
    JSON = "invalid_json"
    SCHEMA = "invalid_schema"
    TOPIC = "invalid_topic"
    OMITTED = "omitted_topic"
    DUPLICATE_TOPIC = "duplicate_topic"
    REFERENCE = "invalid_reference"
    DUPLICATE_REFERENCE = "duplicate_reference"
    MISSING = "missing_quote"
    AMBIGUOUS = "ambiguous_quote"
    EVIDENCE = "invalid_evidence"
    PROVIDER = "provider_error"
    OTHER = "unexpected"


class GradingError(ValueError):
    def __init__(self, reason: GradeIssue):
        self.reason = GradeIssue(reason)
        super().__init__(self.reason.value)


class Selection(Strict):
    topic: str = Field(min_length=1, max_length=220)
    evidence: list[Annotated[int, Field(ge=1)]] = Field(max_length=5)


class LineAssessment(Strict):
    parts: list[Selection] = Field(min_length=1, max_length=8)

    def resolve(self, question: str, choices: dict[int, Span]) -> Grade:
        parts = []
        seen = set()
        for part in self.parts:
            topic = part.topic.strip()
            if not topic or topic not in question:
                raise GradingError(GradeIssue.TOPIC)
            if topic in seen:
                raise GradingError(GradeIssue.DUPLICATE_TOPIC)
            seen.add(topic)
            if len(set(part.evidence)) != len(part.evidence):
                raise GradingError(GradeIssue.DUPLICATE_REFERENCE)
            if any(key not in choices for key in part.evidence):
                raise GradingError(GradeIssue.REFERENCE)
            parts.append(Part(topic=topic, evidence=[choices[key] for key in part.evidence]))
        # In explicit compound questions a shared word like "which" cannot stand
        # in for an omitted clause. Unsupported topics still need an empty list.
        clauses = re.split(
            r",\s+and\s+(?=(?:which|what|when|where|who|why|how)\b)", question, flags=re.IGNORECASE
        )
        if len(clauses) > 1:
            distinct = [topic for topic in seen if sum(topic in c for c in clauses) == 1]
            if any(not any(topic in clause for topic in distinct) for clause in clauses):
                raise GradingError(GradeIssue.OMITTED)
        return Grade(parts=parts)


def numbered_lines(rows: list[Passage]) -> tuple[list[list[tuple[int, str]]], dict[int, Span]]:
    """Group lines by passage. Each ID identifies one position, even for repeated strings."""
    choices = {}
    passages = []
    for row in rows:
        lines = []
        offset = 0
        for raw in row.text.splitlines(keepends=True):
            quote = raw.strip()
            if quote:
                # Never truncate a source line. The frozen corpus fits the wire limit.
                if len(quote) > 600:
                    raise GradingError(GradeIssue.EVIDENCE)
                start = offset + len(raw) - len(raw.lstrip())
                key = len(choices) + 1
                choices[key] = Span(
                    passage_id=row.id, start=start, end=start + len(quote), quote=quote
                )
                lines.append((key, quote))
            offset += len(raw)
        passages.append(lines)
    return passages, choices


LINE_INSTRUCTIONS = (
    "Return one part for EVERY distinct requested fact, including unsupported ones. "
    "For each topic copy a short, distinct, contiguous substring of the question verbatim. "
    "Include words specific to that part of the question. "
    "Preserve case and punctuation. Never paraphrase, insert an answer or combine separate requests. "
    "Each passage contains [line ID, source text] pairs. Evidence is a list of integer line IDs. "
    "Choose only lines that directly establish that fact in the requested context. "
    "Prefer the actual declaration or explanation over imports or mentions of the same name. "
    "Use each ID at most once per part. Never output quotes, offsets or passage numbers. "
    "For a fact without direct support return an empty evidence list. Never omit the fact."
)
