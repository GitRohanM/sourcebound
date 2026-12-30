"""Public development labels, synthetic controls and frozen inputs only."""

import json
from collections import Counter
from copy import deepcopy

import pytest
from pydantic import ValidationError

from evals.dataset import (
    REVISION,
    Case,
    Dataset,
    approved,
    load_development,
    split_record,
    verify_manifest,
)
from evals.frozen import FIXTURES, FrozenEncoder, inputs, read_gzip, read_pages
from evals.review import private_set
from evals.scoring import METHODS, ScopeLeak, enforce, summarize, trace
from ingestion.corpus import MANIFEST
from retrieval.encoders import Encoder


@pytest.fixture(scope="module")
def pages():
    return read_pages()


@pytest.fixture
def dev():
    return load_development()


def test_frozen_split(dev, pages):
    manifest = verify_manifest(dev)
    assert sum(manifest["counts"]["heldout"].values()) == 20
    assert len(pages) == 20 and sum(len(p.passages) for p in pages) == 249
    dev.verify(pages)
    assert Counter(c.expected for c in dev.cases) == {"answer": 30, "partial": 5, "unanswerable": 5}


def test_reject_stale_split_and_evidence(dev, pages):
    dev.cases[0].facts[0].spans[0].quote = "Altered"
    with pytest.raises(ValueError, match="Split identifier"):
        verify_manifest(dev)
    with pytest.raises(ValueError, match="extraction mismatch"):
        dev.verify(pages)


def test_reject_starter_duplicates_and_invalid_scope(dev):
    data = dev.model_dump()
    data["cases"][0]["question"] = MANIFEST["cases"][0]["question"].upper()
    with pytest.raises(ValidationError, match="starter"):
        Dataset.model_validate(data)
    with pytest.raises(ValidationError, match="outside page selection"):
        Case.model_validate({**dev.cases[0].model_dump(), "scope": ["unrelated"]})
    partial = next(c for c in dev.cases if c.expected == "partial")
    with pytest.raises(ValidationError, match="gap"):
        Case.model_validate({**partial.model_dump(), "missing": []})


def test_protect_private_split(dev):
    with pytest.raises(ValueError, match="outside"):
        private_set(FIXTURES / "heldout.json")
    # Substitute synthetic variants without opening any private file.
    other = dev.model_copy(update={"split": "heldout", "cases": [dev.cases[0]]})
    with pytest.raises(ValueError, match="split boundary"):
        split_record(dev, other)


def test_reviews_bind_to_label_and_revision(dev, tmp_path):
    ledger = tmp_path / "reviews.json"
    first, second = dev.cases[:2]
    records = {
        c.id: {"reviewer": "Test", "decision": decision, "fingerprint": c.fingerprint}
        for c, decision in [(first, "approved"), (second, "rejected")]
    }
    ledger.write_text(json.dumps(records))
    assert approved(dev, ledger) == {first.id}
    first.question += " Changed"
    with pytest.raises(ValueError, match="stale review"):
        approved(dev, ledger)


def test_reject_stale_vectors(dev, pages):
    expected = inputs(dev, pages, Encoder())
    assert len(expected) == 289
    bundle = read_gzip(FIXTURES / "vectors.json.gz")
    frozen = FrozenEncoder(bundle, expected)
    assert len(frozen.embed([dev.cases[0].question], query=True)[0]) == 768
    with pytest.raises(KeyError):
        frozen.embed(["unknown query"], query=True)
    with pytest.raises(ValueError, match="Stale"):
        FrozenEncoder(bundle, set(expected) - {next(iter(expected))})
    bundle["metadata"]["encoder"] = "old"
    with pytest.raises(ValueError, match="Stale"):
        FrozenEncoder(bundle, expected)
    bundle["metadata"]["encoder"] = frozen.name
    next(iter(bundle["vectors"].values()))[0] += 1
    with pytest.raises(ValueError, match="Stale"):
        FrozenEncoder(bundle, expected)


def passage(fact):
    span = fact.spans[0]
    return {
        "id": "hit",
        "revision": REVISION,
        "source": fact.source,
        "anchor": fact.anchor,
        "start_offset": span.start,
        "end_offset": span.end,
        "body": span.quote,
    }


def test_section_macro_average_scope_and_review_gate(dev):
    single = dev.cases[0]
    multi = next(c for c in dev.cases if c.kind == "multi")
    negative = next(c for c in dev.cases if c.expected == "unanswerable")
    one, two = passage(single.facts[0]), passage(multi.facts[0])
    traces = [
        trace(single, "vector", [one], [one]),
        trace(multi, "vector", [two, two], [two, two]),
        trace(negative, "vector", [], []),
    ]
    assert summarize(traces, set())["vector"]["overall"]["section_recall_at_8"] is None
    result = summarize(traces, {single.id, multi.id, negative.id})["vector"]
    assert result["overall"] == {
        "n": 2,
        "section_recall_at_8": 0.75,
        "complete_coverage_at_8": 0.5,
        "complete_count": 1,
        "all_facts_found": 1,
        "missing_section_count": 1,
        "missing_fact_count": 1,
    }
    assert result["by_kind"]["multi"]["section_recall_at_8"] == 0.5
    assert result["missing_sections"] == {multi.id: [multi.facts[1].section]}
    with pytest.raises(ScopeLeak):
        trace(negative, "vector", [{**one, "source": "excluded"}], [])
    with pytest.raises(ScopeLeak):
        trace(single, "lexical", [], [{**one, "revision": "stale"}])


def test_section_hit_can_still_miss_a_fact(dev):
    case = dev.cases[0]
    right = passage(case.facts[0])
    wrong = {**right, "body": "Different evidence in same section"}
    for rows, reason in [
        ([wrong], "branch_cutoff"),
        ([wrong] * 8 + [right], "fusion_or_top8"),
        ([right], "selection_or_overlap"),
    ]:
        result = trace(case, "hybrid", rows, [wrong])
        assert result["found_sections"] == 1
        assert result["missed_facts"][0]["stage"] == reason


def test_enforce_frozen_sample_and_each_method():
    overall = {"n": 30, "section_recall_at_8": 0.8, "complete_coverage_at_8": 0.7}
    reference = {
        "schema": 1,
        "revision": REVISION,
        "split_id": "test",
        "encoder": "fixture",
        "encoder_code": "test",
        "tokenizer": "test",
        "approved_answerable": 30,
        "scored_ids": list(range(30)),
        "methods": {m: {"overall": overall.copy()} for m in METHODS},
    }
    enforce(reference, deepcopy(reference))
    with pytest.raises(ValueError, match="Incomplete"):
        enforce({}, reference)
    with pytest.raises(ValueError, match="encoder_code"):
        enforce(reference, {**reference, "encoder_code": "changed"})
    for method in METHODS:
        for metric in ("section_recall_at_8", "complete_coverage_at_8"):
            current = deepcopy(reference)
            current["methods"][method]["overall"][metric] -= 0.01
            with pytest.raises(ValueError, match=f"Regression in {method} {metric}"):
                enforce(reference, current)
