"""A score belongs to one version of the app. These tests change one input at a time."""

import json
import shutil

import pytest
from pydantic import ValidationError

from apps.api import grading, providers
from evals import attribution, final, provenance, recording
from evals.dataset import load_development
from evals.provenance import APP, SEARCH, describe, differences, standing
from evals.review import AI_REVIEWER
from ingestion.corpus import ROOT


@pytest.fixture(scope="module")
def dev():
    return load_development()


@pytest.fixture
def tree(tmp_path):
    for pattern in (*APP, *SEARCH):
        for path in ROOT.glob(pattern):
            copy = tmp_path / path.relative_to(ROOT)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, copy)
    return tmp_path


def test_the_saved_fingerprint_describes_this_app(dev):
    assert provenance.check(dev) == provenance.current() == describe(dev)


@pytest.mark.parametrize(
    "path, part",
    [
        ("apps/api/workflow.py", "app"),
        ("apps/api/starters.json", "app"),
        ("retrieval/ranking.py", "search"),
        ("supabase/migrations/20261227000000_sourcebound.sql", "search"),
    ],
)
def test_changed_code_makes_a_score_historical(path, part, dev, tree):
    before = describe(dev, tree)
    assert before == describe(dev)
    with (tree / path).open("a", encoding="utf-8") as file:
        file.write("\n")
    after = describe(dev, tree)
    assert differences(before, after) == [part]
    assert (standing(before, before), standing(before, after)) == ("current", "historical")


def test_styles_docs_and_line_endings_leave_a_score_current(dev, tree):
    before = describe(dev, tree)
    for name in ("apps/web/src/app/style.css", "README.md", "evals/final.py"):
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_text("changed", encoding="utf-8")
    path = tree / "apps/api/workflow.py"
    text = path.read_text(encoding="utf-8")
    for ending in ("\n", "\r\n"):
        path.write_text(text, encoding="utf-8", newline=ending)
        assert describe(dev, tree) == before


@pytest.mark.parametrize(
    "module, name, value, part",
    [
        (providers, "WRITE_INSTRUCTIONS", "Write something else.", "prompts"),
        (grading, "REQUEST_INSTRUCTIONS", "Judge something else.", "prompts"),
        (providers, "FAST", "another-model", "models"),
        (provenance, "BETA_WORKFLOW_SECONDS", 1, "policy"),
        (provenance, "INDEXES", {provenance.PREFERRED: "0" * 64}, "corpus"),
        (provenance, "verify_manifest", lambda dev: {"split_id": "0" * 64}, "questions"),
    ],
)
def test_changed_settings_are_named(module, name, value, part, dev, monkeypatch):
    before = describe(dev)
    monkeypatch.setattr(module, name, value)
    assert differences(before, describe(dev)) == [part]
    with pytest.raises(ValueError, match="out of date .changed: " + part):
        provenance.check(dev)


def first_results():
    """The two results from before fingerprints, kept here so that a new one can replace them."""
    return json.loads((ROOT / "tests/fixtures/first-results.json").read_text(encoding="utf8"))


def test_older_results_stay_readable_and_never_gain_a_fingerprint(dev, tmp_path):
    saved = first_results()["final"]
    old = final.Final.model_validate(saved)
    assert old.schema_version == 1 and old.commit.startswith("e219e8d")
    assert old.model_dump(mode="json", exclude_none=True) == saved
    assert standing(old.evaluation, describe(dev)) == "historical"
    # A run without a saved fingerprint can only be published as an older record.
    assert provenance.remembered(tmp_path) == {"schema_version": 1}
    now = describe(dev).model_dump()
    summary = first_results()["recorded"]
    for model, data in ((final.Final, saved), (recording.Summary, summary)):
        for change in (
            {"evaluation": now},
            {"schema_version": 2},
            {"schema_version": 3, "evaluation": now},
        ):
            with pytest.raises(ValidationError):
                model.model_validate({**data, **change})


def test_missing_incompatible_and_older_results_are_told_apart(dev, tmp_path, monkeypatch):
    saved = first_results()["final"]
    monkeypatch.setattr(final, "RESULT", tmp_path / "final.json")

    def state(data):
        final.RESULT.write_text(json.dumps(data), encoding="utf8")
        return final.validate_final()

    assert final.validate_final() == "missing"
    assert state(saved) == "historical"
    # New sealed questions don't erase what the old ones showed.
    assert state({**saved, "split_id": "0" * 64}) == "historical"
    fresh = {**saved, "schema_version": 2, "evaluation": describe(dev).model_dump()}
    assert state(fresh) == "current"
    with pytest.raises(ValueError, match="different questions"):
        state({**fresh, "split_id": "0" * 64})
    broken = {**fresh, "evaluation": {**fresh["evaluation"], "digest": "0" * 64}}
    with pytest.raises(ValidationError, match="doesn't match its parts"):
        state(broken)


@pytest.mark.parametrize("module, model", [(final, "Final"), (recording, "Summary")])
def test_published_results_keep_the_reviewers_they_were_published_with(module, model):
    saved = first_results()["final" if module is final else "recorded"]
    record = getattr(module, model).model_validate(saved)
    attribution.check_result(record)
    # Later reviews can't upgrade an old result, and nobody can relabel it by hand.
    other = {"ai": "person", "person": "ai"}
    for field in ("answers_checked_by", "labels_checked_by"):
        changed = record.model_copy(update={field: other[saved[field]]})
        with pytest.raises(ValueError, match="names the wrong reviewer"):
            attribution.check_result(changed)
    with pytest.raises(ValueError, match="needs a pinned record"):
        attribution.check_result(record.model_copy(update={"run_id": "0" * 32}))


def test_the_search_test_follows_todays_reviews(dev, tmp_path, monkeypatch):
    attribution.check_search(dev)
    rows = {
        c.id: {"reviewer": "tester", "decision": "approved", "fingerprint": c.fingerprint}
        for c in dev.cases
    }
    monkeypatch.setattr(attribution, "DATA", tmp_path)

    def check(claim):
        (tmp_path / "reviews.json").write_text(json.dumps(rows))
        public = json.loads((ROOT / "evals/data/attribution.json").read_text())
        (tmp_path / "attribution.json").write_text(json.dumps({**public, "search_labels": claim}))
        monkeypatch.setattr(attribution, "PUBLIC", tmp_path / "attribution.json")
        attribution.check_search(dev)

    check("person")
    with pytest.raises(ValueError, match='Set search_labels to "person"'):
        check("ai")
    rows["D01"]["reviewer"] = AI_REVIEWER
    check("mixed")
    # D40 can't be answered from the pages, so the search test never uses it.
    rows["D01"]["reviewer"], rows["D40"]["reviewer"] = "tester", AI_REVIEWER
    check("person")
