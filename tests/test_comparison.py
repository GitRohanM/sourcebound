"""No provider or private questions. Controls for pairing, audit and publication."""

import asyncio
import hashlib
from base64 import b64encode
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from bs4 import BeautifulSoup
from pydantic import ValidationError

from apps.api.contracts import Passage
from apps.api.providers import Settings
from evals import quality
from evals.audit_board import render
from evals.compare import sealed
from evals.compare.__main__ import full_gate, validate
from evals.compare.report import Audit, Limits, Report, changes, decide, distribution, measure
from evals.compare.runs import PUBLIC, checkpoint, choose, inputs, load, review, write
from evals.compare.trial import Extractive, Trial, compare
from evals.dataset import load_development
from evals.frozen import read_pages
from ingestion.corpus import digest


@pytest.fixture(scope="module")
def shared(dev, pages):
    class Identical:
        async def retrieve(self, scope, query, text, attempt, model):
            return [passage(query.question + " </script><img src=x>")], "hybrid"

    query, scope = inputs(dev.cases[0], pages)
    pair = asyncio.run(compare(Identical(), Settings(), False, query, scope, 0))
    assert pair.b.outcome == "answered" and pair.b.fingerprint == pair.c.fingerprint
    return pair


def decisions(run, case, pair):
    return {
        "format": "sourcebound-audits-v1",
        "run": run.id,
        "dataset": run.config.dataset,
        "decisions": [
            {
                "key": f"{case.id}-{key}",
                "fingerprint": digest(case.fingerprint, r.fingerprint),
                "supported": [False] * len(r.claims),
                "facts": [False] * len(case.facts),
                "correct_refusal": False if r.outcome == "abstained" else None,
            }
            for key, r in (("A", pair.a), ("B", pair.b))
        ],
    }


def test_shared_answer_import_binds_worksheet_and_keeps_replays_private(
    dev, report, shared, tmp_path
):
    case = dev.cases[0]
    labels = {case.id}

    def refresh():
        return review(tmp_path, [case], [shared], "ABC", labels)

    audits = refresh()
    before = render(report, [case], [shared], labels, audits, False, [])
    doc = BeautifulSoup(before, "html.parser")
    assert len(doc.select("article")) == 2
    assert doc.select_one("article[data-method=BC] fieldset")
    assert not doc.select("img, iframe, script[src], form, input[checked]")
    assert "</script><img" in doc.mark.get_text()
    checksum = b64encode(hashlib.sha256(doc.script.string.encode()).digest()).decode()
    assert f"script-src 'sha256-{checksum}'" in doc.select_one("meta[http-equiv]")["content"]
    source = tmp_path / "batch.json"
    write(source, decisions(report.run, case, shared))
    quality.import_batch(
        tmp_path / "audits.json", source, "synthetic-test", report.run, [case], [shared], labels
    )
    saved = refresh()
    assert saved["B"] == saved["C"]
    for method in "ABC":
        assert not saved[method][case.id].release_replay
    board = render(report, [case], [shared], labels, saved, False, [])
    assert "synthetic-test" not in board
    assert not BeautifulSoup(board, "html.parser").select("fieldset")
    assert not BeautifulSoup(
        render(report, [case], [shared], set(), audits, False, []), "html.parser"
    ).select("fieldset")


@pytest.mark.parametrize(
    "error",
    [
        "unknown",
        "duplicate",
        "unapproved",
        "fabricated",
        "extra",
        "run",
        "label",
        "empty",
        "wrong_count",
        "public",
        "draft",
        "reviewed",
        "missing",
        "type",
        "signature",
        "pilot",
    ],
)
def test_reject_audit_batch_without_partial_writes(error, tmp_path, shared, dev, report):
    case = dev.cases[0]
    run = report.run
    labels = {case.id}
    reviewer = "synthetic"
    review(tmp_path, [case], [shared], "ABC", labels)
    path = tmp_path / "audits.json"
    source = tmp_path / "batch.json"
    batch = decisions(run, case, shared)
    first, last = batch["decisions"]
    match error:
        case "unknown":
            last["key"] = "H01-C"
        case "duplicate":
            batch["decisions"][1] = first
        case "unapproved":
            labels.clear()
        case "fabricated":
            last["fingerprint"] = "1" * 64
        case "extra":
            last["text"] = "Unexpected raw answer"
        case "run":
            batch["run"] = "1" * 32
        case "label":
            batch["dataset"] = "different"
        case "empty":
            batch["decisions"] = []
        case "wrong_count":
            last["supported"] = []
        case "public":
            last["release_replay"] = True
        case "draft" | "reviewed":
            records = load(path)
            records[case.id + "-C"]["supported"][0] = True
            if error == "reviewed":
                records[case.id + "-C"]["reviewer"] = "someone"
            write(path, records)
        case "missing":
            last.pop("correct_refusal")
        case "type":
            last["facts"][0] = "false"
        case "signature":
            reviewer = "YOUR_REVIEWER_ID"
        case "pilot":
            run = run.model_copy(update={"stage": "pilot"})
    write(source, batch)
    before = path.read_bytes()
    with pytest.raises(ValueError):
        quality.import_batch(path, source, reviewer, run, [case], [shared], labels)
    assert path.read_bytes() == before


def test_refusal_audit_requires_a_verdict_and_never_credits_missing_facts(
    tmp_path, dev, pages, report
):
    case = dev.cases[0]
    query, scope = inputs(case, pages)
    pair = asyncio.run(compare(Search(), Settings(), False, query, scope, 0))
    labels = {case.id}
    review(tmp_path, [case], [pair], "ABC", labels)
    batch = decisions(report.run, case, pair)
    assert pair.b.outcome == "abstained"
    for field, invalid in (
        ("correct_refusal", None),
        ("correct_refusal", True),
        ("facts", [True] * len(case.facts)),
    ):
        trial = deepcopy(batch)
        trial["decisions"][1][field] = invalid
        write(tmp_path / "batch.json", trial)
        with pytest.raises(ValueError):
            quality.import_batch(
                tmp_path / "audits.json",
                tmp_path / "batch.json",
                "reviewer",
                report.run,
                [case],
                [pair],
                labels,
            )


def test_quality_gate_checks_the_reviewed_retrieval_population(tmp_path, dev, report, monkeypatch):
    labels = {c.id for c in dev.cases}
    eligible = sorted(c.id for c in dev.cases if c.expected == "answer")
    path = tmp_path / "baseline.json"
    assert not quality.baseline_ready(dev, labels, path)
    m = {"n": 30, "section_recall_at_8": 0.9, "complete_count": 24, "complete_coverage_at_8": 0.8}
    frozen = quality.metadata()
    baseline = {
        "schema": 1,
        "encoder": "fixture-words-v3",
        "encoder_code": frozen["encoder_code"],
        "source_commit": frozen["commit"],
        "tokenizer": frozen["settings"]["tokenizer"],
        "revision": dev.revision,
        "split_id": report.run.config.split_id,
        "approved_count": 40,
        "approved_ids": sorted(labels),
        "approved_answerable": 30,
        "scored_ids": eligible,
        "development_count": 40,
        "methods": {k: {"overall": m} for k in ("vector", "lexical", "hybrid")},
    }
    write(path, baseline)
    assert quality.baseline_ready(dev, labels, path)
    for change in [
        {"scored_ids": sorted(labels)[-30:]},
        {"split_id": "wrong"},
        {"encoder_code": "obsolete"},
        {"tokenizer": "wrong"},
        {"approved_ids": eligible},
    ]:
        write(path, baseline | change)
        with pytest.raises(ValueError):
            quality.baseline_ready(dev, labels, path)
    m["complete_count"] = 25
    write(path, baseline)
    with pytest.raises(ValueError):
        quality.baseline_ready(dev, labels, path)
    monkeypatch.setattr(quality, "code_hash", lambda: report.run.config.code)
    variants = {k: m.model_copy(update={"audited": 40}) for k, m in report.variants.items()}
    complete = report.model_copy(update={"approved_labels": 40, "variants": variants})
    assert not quality.blockers(complete, True)
    assert quality.blockers(complete, False)
    partial = variants | {"A": variants["A"].model_copy(update={"audited": 39})}
    assert quality.blockers(complete.model_copy(update={"variants": partial}), True)


@pytest.fixture(scope="module")
def dev():
    return load_development()


@pytest.fixture(scope="module")
def pages():
    return read_pages()


@pytest.fixture
def report():
    return Report.model_validate(load(PUBLIC / "development.json"))


def passage(text, attempt=1):
    return Passage(
        id=digest(text),
        revision=load_development().revision,
        source="path-params",
        heading="Example",
        anchor="example",
        url="https://fastapi.tiangolo.com/tutorial/path-params/",
        text=text,
        attempt=attempt,
        rank=1,
        dense_rank=1,
        lexical_rank=1,
        symbol_rank=None,
        score=0.1,
        matched=[],
    )


class Search:
    def __init__(self):
        self.requests = []

    async def retrieve(self, scope, query, text, attempt, model):
        self.requests.append((scope, attempt, text))
        assert not model.fallback
        return [passage("irrelevant" if attempt == 1 else query.question, attempt)], "hybrid"


def test_shared_first_pass_independent_timing_and_checkpoint(dev, pages, report, tmp_path):
    case = dev.cases[0]
    query, scope = inputs(case, pages)
    store = Search()
    pair = asyncio.run(compare(store, Settings(), False, query, scope, 0))
    assert pair.b.outcome == "abstained" and pair.c.outcome == "answered"
    assert pair.b.events[0].request_id == pair.c.events[0].request_id
    assert [r[1] for r in store.requests] == [1, 1, 2, 1, 1, 1, 2]
    assert all(s == scope for s, _, _ in store.requests)
    assert pair.a.costs.grades == 0 and pair.c.costs.grades == 2
    assert pair.b.first_claim_ms is None
    invalid = pair.model_copy(update={"timing": {**pair.timing, "A": pair.a}})
    with pytest.raises(ValueError, match="independent"):
        invalid.check(scope)
    path = tmp_path / "checkpoint.json"
    checkpoint(path, report.run, case, scope, pair.model_dump(mode="json"))
    assert checkpoint(path, report.run, case, scope) == pair
    damaged = load(path)
    damaged["result"]["c"]["terminal_ms"] = 0
    write(path, damaged)
    with pytest.raises(ValueError, match="damaged"):
        checkpoint(path, report.run, case, scope)
    review(tmp_path, [case], [pair], ["A", "B", "C"], set())
    decisions = load(tmp_path / "audits.json")
    assert decisions[case.id + "-C"]["supported"] == [None]
    decisions[case.id + "-C"]["fingerprint"] = "0" * 64
    write(tmp_path / "audits.json", decisions)
    with pytest.raises(ValueError, match="Stale"):
        review(tmp_path, [case], [pair], ["A", "B", "C"], set())


def test_valid_quote_does_not_make_a_false_claim_supported(dev, pages):
    case = dev.cases[0]
    fact = case.facts[0]
    quote = fact.spans[0]
    page = next(p for p in pages if p.source == fact.source)
    assert page.article[quote.start : quote.end] == quote.quote
    query, scope = inputs(case, pages)
    p = passage(quote.quote).model_copy(update={"source": fact.source, "anchor": fact.anchor})
    result, _ = asyncio.run(
        Trial(
            AsyncMock(retrieve=AsyncMock(return_value=([p], "hybrid"))), Extractive(), "A", 5
        ).run(query, scope)
    )
    original = result.fingerprint
    wrong = result.claims[0].model_copy(
        update={"text": "Always register /users/{user_id} before /users/me."}
    )
    result.events[-2] = wrong
    result.check(scope)
    audit = Audit(
        fingerprint=digest(case.fingerprint, result.fingerprint),
        reviewer="synthetic control",
        supported=[False],
        facts=[False],
        correct_refusal=None,
    )
    metrics = measure([case], [result], [result], {case.id}, {case.id: audit})
    assert metrics.scores.valid_citations.count == 1
    assert metrics.scores.supported_claims.count == metrics.scores.required_facts.count == 0
    with pytest.raises(ValueError, match="Stale"):
        audit.model_copy(update={"fingerprint": digest(case.fingerprint, original)}).check(
            case, result
        )
    assert measure([case], [result], [result], set(), {}).scores is None


def test_delta_requires_review_and_counts_each_supported_recovery(dev, pages):
    case = dev.cases[0]
    query, scope = inputs(case, pages)
    pair = asyncio.run(compare(Search(), Settings(), False, query, scope, 0))
    variants = {
        key: measure([case], [r], [pair.timing[key]], set(), {})
        for key, r in pair.outcomes().items()
    }

    def compare_changes(audits):
        return changes([case], [pair], "B", "C", {case.id}, audits, variants)

    assert compare_changes({"B": {}, "C": {}}).recovered is None
    audits = {
        v: {
            case.id: Audit(
                reviewer="synthetic control",
                fingerprint=digest(case.fingerprint, r.fingerprint),
                supported=[True] * len(r.claims),
                facts=[bool(r.claims)],
                correct_refusal=False if r.outcome == "abstained" else None,
            )
        }
        for v, r in pair.outcomes().items()
    }
    delta = compare_changes(audits)
    assert delta.changed == delta.audited_changes == delta.recovered == 1
    assert delta.lost == delta.newly_unsupported_answers == 0
    audits["C"][case.id].supported[0] = False
    delta = compare_changes(audits)
    assert (
        delta.recovered == 0
        and delta.newly_unsupported_claims == delta.newly_unsupported_answers == 1
    )


def test_decision_needs_net_recovery_safety_and_budget(report):
    limits = Limits(extra_calls=12, extra_tokens=2400, p95_added_ms=350)
    config = report.run.config.model_copy(
        update={
            "generator": "gemini-helium",
            "grader": "gemini-3.5-flash-lite",
            "max_output_tokens": 3072,
            "limits": limits,
        }
    )
    run = report.run.model_copy(update={"stage": "development", "config": config})
    variants = {
        k: m.model_copy(update={"audited": 40, "service_errors": 0, "timed_errors": 0})
        for k, m in report.variants.items()
    }
    delta = report.comparisons["B_to_C"].model_copy(
        update={
            "changed": 2,
            "audited_changes": 2,
            "recovered": 2,
            "lost": 0,
            "newly_unsupported_answers": 0,
            "newly_unsupported_claims": 0,
            "overturned_refusals": 0,
            "extra_calls": 12,
            "extra_tokens": 2400,
            "added_terminal_ms": distribution([20, 350]),
        }
    )
    assert decide(run, 40, variants, delta).retry
    for update in (
        {"newly_unsupported_answers": 1},
        {"overturned_refusals": 1},
        {"lost": 2},
        {"extra_calls": 13},
        {"extra_tokens": 2401},
        {"extra_tokens": None},
        {"added_terminal_ms": distribution([351])},
    ):
        assert not decide(run, 40, variants, delta.model_copy(update=update)).retry
    assert not decide(run, 39, variants, delta).retry
    assert Settings.model_fields["corrective"].default is False


def test_public_schema_and_percentile_controls(report, dev):
    validate()
    assert distribution([]).p95 is None
    assert distribution([4, 1, 5, 2, 3]).p95 == 5
    assert distribution([4, 1, 5, 2, 3]).p50 == 3
    assert [c.kind for c in choose(dev, "pilot")] == [
        "conceptual",
        "exact",
        "multi",
        "insufficient",
        "insufficient",
    ]
    for mutation in (
        {"question": "private"},
        {"cases": 21},
        {"schema_version": 2},
        {"decision": {"retry": True, "reasons": ["fixture_only"]}},
    ):
        with pytest.raises(ValidationError):
            Report.model_validate({**report.model_dump(), **mutation})
    raw = report.model_dump()
    raw["variants"]["C"]["text"] = "private"
    with pytest.raises(ValidationError):
        Report.model_validate(raw)


def test_refuses_early_freeze_and_never_opens_private_data(report, tmp_path):
    with pytest.raises(ValueError, match="Freeze requires"):
        sealed.eligible(
            report.model_copy(update={"run": report.run.model_copy(update={"stage": "pilot"})})
        )
    with (
        patch.object(sealed, "FROZEN", tmp_path / "missing.json"),
        patch.object(sealed, "private_set") as access,
    ):
        with pytest.raises(ValueError, match="Freeze the development"):
            asyncio.run(sealed.process(SimpleNamespace(command="heldout")))
        access.assert_not_called()
    with pytest.raises(ValueError, match="five-case"):
        full_gate(
            report.model_copy(
                update={"run": report.run.model_copy(update={"stage": "development"})}
            ),
            Settings(),
        )
