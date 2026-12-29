"""Request-local evidence choices for the beta and safe server-side failure categories."""

import re
from collections import Counter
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
    MISSING = "missing_quote"
    AMBIGUOUS = "ambiguous_quote"
    EVIDENCE = "invalid_evidence"
    PROVIDER = "provider_error"
    OTHER = "unexpected"


class GradeRepair(StrEnum):
    """Harmless slips the server corrects. Only counts are logged."""

    TOPIC = "topic_text"
    REPEATED = "repeated_line"
    UNKNOWN = "unknown_line"
    EXTRA = "extra_lines"
    UNSUPPORTED = "no_valid_line"


class GradingError(ValueError):
    def __init__(self, reason: GradeIssue):
        self.reason = GradeIssue(reason)
        super().__init__(self.reason.value)


MAX_LINES = 5
END = ".,;:!?\u2026 "
QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})


def fold(text: str) -> tuple[str, list[int]]:
    """Ignore case, quote style and spacing. Keep the original index of each character."""
    folded, positions = [], []
    for i, char in enumerate(text):
        if char.isspace():
            if folded and folded[-1] == " ":
                continue
            char = " "
        for c in char.translate(QUOTES).casefold():
            folded.append(c)
            positions.append(i)
    return "".join(folded), positions


def find_topic(topic: str, question: str) -> str | None:
    """Return the question's own wording, never the model's. Any other difference is a mismatch."""
    topic = topic.strip().rstrip(END)
    if not topic or topic in question:
        return topic or None
    needle, _ = fold(topic)
    text, positions = fold(question)
    start = text.find(needle)
    if start < 0:
        return None
    return question[positions[start] : positions[start + len(needle) - 1] + 1]


class Selection(Strict):
    topic: str = Field(min_length=1, max_length=220)
    # The schema asks for one to five valid lines. The server trims a longer list itself.
    evidence: list[Annotated[int, Field(json_schema_extra={"minimum": 1})]] = Field(
        json_schema_extra={"maxItems": MAX_LINES}
    )


class LineAssessment(Strict):
    parts: list[Selection] = Field(min_length=1, max_length=8)

    def resolve(self, question: str, choices: dict[int, Span], repairs: Counter) -> Grade:
        parts = []
        seen = set()
        for part in self.parts:
            topic = find_topic(part.topic, question)
            if topic is None:
                raise GradingError(GradeIssue.TOPIC)
            key = fold(topic)[0]
            if key in seen:
                raise GradingError(GradeIssue.DUPLICATE_TOPIC)
            seen.add(key)
            distinct = list(dict.fromkeys(part.evidence))
            known = [line for line in distinct if line in choices]
            repairs.update(
                {
                    GradeRepair.TOPIC: part.topic.strip() not in question,
                    GradeRepair.REPEATED: len(part.evidence) - len(distinct),
                    GradeRepair.UNKNOWN: len(distinct) - len(known),
                    GradeRepair.EXTRA: max(0, len(known) - MAX_LINES),
                    GradeRepair.UNSUPPORTED: bool(distinct) and not known,
                }
            )
            parts.append(Part(topic=topic, evidence=[choices[k] for k in known[:MAX_LINES]]))
        # In explicit compound questions a shared word like "which" cannot stand
        # in for an omitted clause. Unsupported topics still need an empty list.
        clauses = [
            fold(clause)[0]
            for clause in re.split(
                r",\s+and\s+(?=(?:which|what|when|where|who|why|how)\b)",
                question,
                flags=re.IGNORECASE,
            )
        ]
        if len(clauses) > 1:
            specific = [topic for topic in seen if sum(topic in c for c in clauses) == 1]
            if any(not any(topic in clause for topic in specific) for clause in clauses):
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
