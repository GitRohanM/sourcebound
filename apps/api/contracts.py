"""Stream v1. All offsets are half-open Unicode code point indices within passage text."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
PageId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]{1,96}$")]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]


# A question has at most eight parts. With room for one passage each, none has to be dropped.
MAX_PASSAGES = 8
# The longest code example to show. Anything longer is a whole file, not an example.
MAX_CODE = 3000


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


class Turn(Strict):
    question: Question
    revision: Digest
    document_ids: list[PageId] = Field(max_length=20)


class Query(Strict):
    question: Question
    history: list[Turn] = Field(default_factory=list, max_length=4)
    document_ids: list[PageId] | None = Field(None, max_length=20)
    expected_revision: Digest

    @model_validator(mode="after")
    def distinct(self):
        if self.document_ids and len(self.document_ids) != len(set(self.document_ids)):
            raise ValueError("Duplicate document IDs")
        return self


class Feedback(Strict):
    request_id: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
    helpful: bool
    supported: bool | None = None


class Allowance(Strict):
    calls_remaining: int = Field(ge=0)
    tokens_remaining: int = Field(ge=0)
    shared_exhausted: bool
    resets_at: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}T00:00:00Z$")


class Health(Strict):
    status: Literal["ok", "ready", "unavailable"]


class Document(Strict):
    id: PageId
    title: str
    url: str
    chunks: int = Field(gt=0)


class Documents(Strict):
    revision: Digest
    documents: list[Document]


class Passage(Strict):
    id: Digest
    revision: Digest
    source: PageId
    heading: str
    anchor: str
    url: str = Field(pattern=r"^https://fastapi\.tiangolo\.com/tutorial/[\w/-]+/$")
    text: str = Field(min_length=1, max_length=32000)
    attempt: Literal[1, 2]
    rank: int = Field(ge=1, le=8)
    dense_rank: int | None
    lexical_rank: int | None
    symbol_rank: int | None
    score: float
    matched: list[str]


class Span(Strict):
    passage_id: Digest
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    quote: str = Field(min_length=1, max_length=600)


class Citation(Span):
    id: str = Field(pattern=r"^c[1-9]\d*$")


class Example(Strict):
    """Code from a cited passage, exactly as the docs have it."""

    passage_id: Digest
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    code: str = Field(min_length=1, max_length=MAX_CODE)


class Envelope(Strict):
    version: Literal[1] = 1
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    seq: int = Field(ge=1)
    revision: Digest
    attempt: Literal[1, 2]


class Status(Envelope):
    type: Literal["status"] = "status"
    stage: Literal["prepare", "retrieve", "grade", "correct", "generate"]
    mode: Literal["fixture", "live"]


class Retrieval(Envelope):
    type: Literal["retrieval"] = "retrieval"
    document_ids: list[PageId]
    passages: list[Passage] = Field(max_length=MAX_PASSAGES)
    search: Literal["hybrid", "lexical", "none"]


class Claim(Envelope):
    type: Literal["claim"] = "claim"
    text: str = Field(min_length=1, max_length=1200)
    citations: list[Citation] = Field(min_length=1, max_length=5)
    provider: Literal["fixture", "gemini", "groq"]


class Done(Envelope):
    type: Literal["done"] = "done"
    outcome: Literal["answered", "abstained", "clarification"]
    message: str
    # Omitted unless the client asked for it, so older strict clients keep working.
    example: Example | None = Field(None, exclude_if=lambda value: value is None)


class Error(Envelope):
    type: Literal["error"] = "error"
    code: Literal["quota", "grader", "generation", "citation", "unavailable", "timeout"]
    incomplete: bool
    # Omit the extension entirely for existing strict stream clients.
    excerpts: list[Citation] = Field(
        default_factory=list, max_length=8, exclude_if=lambda values: not values
    )


Event = Annotated[Status | Retrieval | Claim | Done | Error, Field(discriminator="type")]
