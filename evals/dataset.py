"""Versioned labels, human review records and split isolation."""

import json
import re
from collections import Counter
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ingestion.corpus import MANIFEST, ROOT, Page, digest
from retrieval.encoders import FIXTURE
from retrieval.indexes import INDEXES

HERE = ROOT / "evals"
DATA = HERE / "data"
DEVELOPMENT = DATA / "development.json"
KINDS = ("conceptual", "exact", "multi", "insufficient")
COUNTS = {"development": (13, 10, 7, 10), "heldout": (7, 5, 3, 5)}
REVISION = INDEXES[FIXTURE]


def normalized(question):
    return " ".join(re.findall(r"\w+", question.lower()))


class Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Span(Record):
    quote: str = Field(min_length=1)
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class Fact(Record):
    claim: str = Field(min_length=1)
    source: str
    anchor: str
    spans: list[Span] = Field(min_length=1)

    @property
    def section(self):
        return self.source, self.anchor


class Case(Record):
    id: str
    family: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    kind: Literal["conceptual", "exact", "multi", "insufficient"]
    question: str = Field(min_length=8)
    scope: list[str] | None
    expected: Literal["answer", "partial", "unanswerable"]
    facts: list[Fact]
    missing: list[str]

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if self.scope is not None and (not self.scope or len(set(self.scope)) != len(self.scope)):
            raise ValueError("Specify distinct sources or null for the entire corpus")
        if self.scope is not None and any(f.source not in self.scope for f in self.facts):
            raise ValueError("Evidence outside page selection")
        if any(not reason.strip() for reason in self.missing):
            raise ValueError("Missing facts must describe the gap")
        if self.kind == "insufficient":
            if not self.missing or self.expected != ("partial" if self.facts else "unanswerable"):
                raise ValueError("Specify the gap and any available facts")
        elif self.expected != "answer" or not self.facts or self.missing:
            raise ValueError("Answerable cases need evidence for every fact")
        if self.kind == "multi" and len({f.section for f in self.facts}) < 2:
            raise ValueError("A multi-section case needs two distinct sections")
        return self

    @property
    def fingerprint(self):
        return digest(REVISION, self.model_dump())


class Dataset(Record):
    version: Literal[1]
    revision: str
    split: Literal["development", "heldout"]
    cases: list[Case]

    @model_validator(mode="after")
    def validate_split(self) -> Self:
        if self.revision != REVISION:
            raise ValueError("Labels target a different corpus")
        counts = Counter(c.kind for c in self.cases)
        if tuple(counts[k] for k in KINDS) != COUNTS[self.split]:
            raise ValueError("Incorrect split distribution")
        prefix = "D" if self.split == "development" else "H"
        if {c.id for c in self.cases} != {f"{prefix}{i:02}" for i in range(1, len(self.cases) + 1)}:
            raise ValueError("Missing or duplicate case IDs")
        questions = {normalized(c.question) for c in self.cases}
        starters = {normalized(c["question"]) for c in MANIFEST["cases"]}
        if len(questions) != len(self.cases) or questions & starters:
            raise ValueError("Duplicate or reserved starter question")
        return self

    @property
    def fingerprint(self):
        return digest(self.model_dump())

    def verify(self, pages: list[Page]):
        articles = {p.source: p.article for p in pages}
        for case in self.cases:
            if case.scope and set(case.scope) - articles.keys():
                raise ValueError(f"Unknown source in {case.id}")
            for fact in case.facts:
                passages = [
                    p
                    for page in pages
                    if page.source == fact.source
                    for p in page.passages
                    if p.anchor == fact.anchor
                ]
                for span in fact.spans:
                    if not passages or articles[fact.source][span.start : span.end] != span.quote:
                        raise ValueError(f"{case.id} extraction mismatch in {fact.section}")
                    if not any(p.start <= span.start < span.end <= p.end for p in passages):
                        raise ValueError(
                            f"{case.id} chunk boundary splits evidence in {fact.section}"
                        )


def load_development():
    labels = Dataset.model_validate_json(DEVELOPMENT.read_bytes())
    if labels.split != "development":
        raise ValueError("Only the development split is allowed")
    return labels


def split_record(dev: Dataset, held: Dataset):
    if (dev.split, held.split) != ("development", "heldout"):
        raise ValueError("Expected the two distinct splits")
    for key in (lambda c: c.family, lambda c: normalized(c.question)):
        if {key(c) for c in dev.cases} & {key(c) for c in held.cases}:
            raise ValueError("A family or question crosses the split boundary")
    return manifest_for(dev, held.fingerprint)


def manifest_for(dev, heldout_hash):
    if dev.split != "development" or not re.fullmatch("[0-9a-f]{64}", heldout_hash):
        raise ValueError("Invalid split metadata")
    return {
        "version": 1,
        "revision": REVISION,
        "development_hash": dev.fingerprint,
        "heldout_hash": heldout_hash,
        "split_id": digest(dev.fingerprint, heldout_hash),
        "counts": {s: dict(zip(KINDS, v, strict=True)) for s, v in COUNTS.items()},
    }


def verify_manifest(dev):
    record = json.loads((DATA / "split.json").read_text())
    if record != manifest_for(dev, record["heldout_hash"]):
        raise ValueError("Split identifier or development labels changed")
    return record


class Review(Record):
    reviewer: str = Field(min_length=1)
    fingerprint: str
    decision: Literal["approved", "rejected"]


def reviewed_labels(dataset, path: Path) -> dict[str, Review]:
    reviews = json.loads(path.read_text(encoding="utf8"))
    cases = {c.id: c for c in dataset.cases}
    checked = {}
    for key, value in reviews.items():
        review = Review.model_validate(value)
        if (
            key not in cases
            or not review.reviewer.strip()
            or review.fingerprint != cases[key].fingerprint
        ):
            raise ValueError(f"Unrecognized or stale review for {key}")
        checked[key] = review
    return checked


def approved(dataset, path: Path):
    return {k for k, v in reviewed_labels(dataset, path).items() if v.decision == "approved"}
