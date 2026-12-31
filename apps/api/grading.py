"""Request-local evidence choices for the beta and safe server-side failure categories."""

from collections import Counter
from enum import StrEnum
from typing import Annotated

from pydantic import Field

from .contracts import Passage, Span, Strict
from .evidence import Grade, Part
from .requests import Request, split_requests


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
    # Only in older records. A list without any valid line is now a grading error.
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


def covered_requests(topic: str, question: str, requests: list[Request]) -> list[int]:
    """List the requests this wording can stand for.

    A match has to touch exactly one of them. It may include shared words outside every request,
    as in "the URLs for Swagger UI". Shared words alone stand for nothing.
    """
    needle, _ = fold(topic)
    text, positions = fold(question)
    found = set()
    start = text.find(needle)
    while start >= 0:
        first, last = positions[start], positions[start + len(needle) - 1]
        touched = [r.id for r in requests if first < r.end and last >= r.start]
        if len(touched) == 1:
            found.update(touched)
        start = text.find(needle, start + 1)
    return sorted(found)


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
        requests = split_requests(question)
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
            # A word that several requests share, like "which", can't stand in for one of them.
            matches = covered_requests(topic, question, requests)
            claimed = getattr(part, "request", None)
            if claimed is not None and claimed not in matches:
                raise GradingError(GradeIssue.TOPIC)
            request = matches[0] if len(matches) == 1 else None
            distinct = list(dict.fromkeys(part.evidence))
            known = [line for line in distinct if line in choices]
            repairs.update(
                {
                    GradeRepair.TOPIC: part.topic.strip() not in question,
                    GradeRepair.REPEATED: len(part.evidence) - len(distinct),
                    GradeRepair.UNKNOWN: len(distinct) - len(known),
                    GradeRepair.EXTRA: max(0, len(known) - MAX_LINES),
                }
            )
            # An empty list says the pages lack support. Only invalid IDs say nothing at all.
            if distinct and not known:
                raise GradingError(GradeIssue.REFERENCE)
            evidence = [choices[k] for k in known[:MAX_LINES]]
            parts.append(Part(topic=topic, evidence=evidence, request=request))
        if len(requests) < 2:
            return Grade(parts=parts)
        required = [request.id for request in requests]
        if {part.request for part in parts} - {None} != set(required):
            raise GradingError(GradeIssue.OMITTED)
        return Grade(parts=parts, required=required)


class RequestSelection(Selection):
    request: Annotated[int, Field(json_schema_extra={"minimum": 1})]


class RequestAssessment(LineAssessment):
    """Used only when the server found several requests, so each reply names the one it covers."""

    parts: list[RequestSelection] = Field(min_length=1, max_length=8)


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
REQUEST_INSTRUCTIONS = LINE_INSTRUCTIONS + (
    " The question contains the numbered requests listed as [request number, text]. "
    "A later request can continue wording from an earlier one, so read each in the full question. "
    "Set request to the number each part belongs to and copy its topic from that request. "
    "Cover EVERY request number with at least one part. "
    "A request without direct support still needs a part with an empty evidence list."
)


def grading_task(question: str, passages: list) -> tuple[str, dict, type[LineAssessment]]:
    """Number the requests only when there are several. One request keeps the original prompt."""
    requests = split_requests(question)
    if len(requests) < 2:
        return LINE_INSTRUCTIONS, {"question": question, "passages": passages}, LineAssessment
    numbered = [(request.id, request.text) for request in requests]
    data = {"question": question, "requests": numbered, "passages": passages}
    return REQUEST_INSTRUCTIONS, data, RequestAssessment
