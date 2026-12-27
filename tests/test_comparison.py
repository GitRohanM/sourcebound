"""No provider or private questions. Controls for pairing, audit and publication."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from apps.api.contracts import Passage
from apps.api.providers import Settings
from evals.compare import sealed
from evals.compare.__main__ import full_gate, validate
from evals.compare.report import Audit, Limits, Report, changes, decide, distribution, measure
from evals.compare.runs import PUBLIC, checkpoint, choose, inputs, load, review, write
from evals.compare.trial import Extractive, Trial, compare
from evals.dataset import load_development
from evals.frozen import read_pages
from ingestion.corpus import digest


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
