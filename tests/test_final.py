"""The final test, rehearsed on twenty stand-in questions. Tests never read the sealed set."""

import asyncio
import json

import pytest
from pydantic import ValidationError
from test_recording import Model, Search, everything

from apps.api.grading import GradeIssue, GradingError
from apps.api.providers import ProviderLimit, Quota, Settings
from evals import attribution, final, recording
from evals.compare.runs import new_run
from evals.dataset import COUNTS, KINDS, Dataset, load_development, split_record
from evals.frozen import read_pages
from evals.recording import PLANTED, RECORDED
from evals.review import AI_REVIEWER
from ingestion.corpus import ROOT, digest

OUTAGE = GradingError(GradeIssue.PROVIDER)


@pytest.fixture(scope="module")
def material():
    return load_development(), read_pages()


def stand_in(dev):
    picked = []
    for kind, count in zip(KINDS, COUNTS["heldout"], strict=True):
        picked += [c for c in dev.cases if c.kind == kind][:count]
    cases = [
        c.model_copy(
            update={
                "id": f"H{i:02}",
                "family": "pretend-" + c.family,
                "question": "In the tutorial, " + c.question,
            }
        )
        for i, c in enumerate(picked, 1)
    ]
    return Dataset(version=1, revision=dev.revision, split="heldout", cases=cases)


@pytest.fixture
def sealed(material, tmp_path, monkeypatch):
    dev, pages = material
    held = stand_in(dev)
    home = tmp_path / "private"
    home.mkdir()
    (home / "heldout.json").write_text(held.model_dump_json(), encoding="utf8")
    manifest = split_record(dev, held)
    recorded = new_run("recording", recording.configuration(dev))
    monkeypatch.setattr(final, "verify_manifest", lambda dev: manifest)
    monkeypatch.setattr(final, "RESULT", tmp_path / "final.json")
    for module in (final, recording):  # The lock belongs in the test's own folder too.
        monkeypatch.setattr(module, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(final, "recorded_run", lambda: recorded)
    monkeypatch.setattr(final, "git", lambda *args: "")
    return final.open_sealed(dev, pages, home / "heldout.json")


def embedded(page):
    text = page.read_text(encoding="utf8")
    return json.loads(text.split('type="application/json">', 1)[1].split("</script>", 1)[0])


def label_file(sealed, material, *, turned_down=(), fooled=()):
    data = embedded(final.label_board(sealed, *material))
    decisions, planted = [], []
    for row in data["rows"]:
        good = row["id"] in fooled if row.get("planted") else row["id"] not in turned_down
        item = {"id": row["id"], "fingerprint": row["fingerprint"], "accepted": good}
        (planted if row.get("planted") else decisions).append(item)
    path = sealed.home / "labels.json"
    path.write_text(json.dumps({**data["head"], "decisions": decisions, "planted": planted}))
    return path


def answer_file(sealed, material, *, turned_down=(), fooled=()):
    data = embedded(final.answer_board(sealed, *material))
    decisions, planted = [], []
    for row in (r for r in data["rows"] if r["outcome"] != "error"):
        good = row["id"] in fooled if row.get("planted") else row["id"] not in turned_down
        answered = row["outcome"] == "answered"
        item = {
            "id": row["id"],
            "fingerprint": row["fingerprint"],
            "supported": [good] * len(row["claims"]),
            "facts": [answered] * len(row["facts"]),
            "correct_refusal": None if answered else good,
        }
        (planted if row.get("planted") else decisions).append(item)
    path = sealed.home / "answers.json"
    path.write_text(json.dumps({**data["head"], "decisions": decisions, "planted": planted}))
    return path


def approve(sealed, material, **options):
    source = label_file(sealed, material, **options)
    return final.import_labels(sealed, *material, source, "tester")


def run(
    sealed,
    material,
    monkeypatch,
    *,
    failing=(),
    asked=None,
    max_calls=60,
    stage="grade",
    **options,
):
    search = Search(sealed.data, material[1])
    monkeypatch.setattr(recording, "Store", lambda url, cache_queries: search)

    class Watched(Model):
        async def search(self, case):
            await super().search(case)
            if asked is not None:
                asked.append(case.id)

    cfg = Settings(database_url="postgresql://unused", timeout=5)
    model = lambda: Watched(search.cases, failing, stage=stage)
    work = final.ask(cfg, sealed, *material, max_calls=max_calls, pause=0, model=model, **options)
    return asyncio.run(work)


def test_planted_items_are_new_to_the_reviewer_and_wrong(material):
    dev, pages = material
    assert not set(final.WRONG_LABELS) & set(final.WRONG_ANSWERS)
    assert not (set(final.WRONG_LABELS) | set(final.WRONG_ANSWERS)) & {*RECORDED, *PLANTED}
    # The one false gap can be found with words from its own question.
    row = next(r for r in final.planted_labels(dev, pages) if r["missing"])
    assert "custom exception" in row["question"]
    assert "custom exception handler with @app.exception_handler()" in row["pages"][0]["text"]


def test_label_page_mixes_planted_rows_in_and_shows_no_verdict(sealed, material):
    page = final.label_board(sealed, *material)
    rows = embedded(page)["rows"]
    ids = [r["id"] for r in rows]
    assert page.parent == sealed.home and "/*DATA*/" not in page.read_text(encoding="utf8")
    assert sorted(ids) == sorted([c.id for c in sealed.data.cases] + list(final.WRONG_LABELS))
    spots = [i for i, r in enumerate(rows) if r.get("planted")]
    assert spots != list(range(4)) and spots != list(range(20, 24))
    real, planted = (
        {frozenset(r) - {"planted"} for r in rows if bool(r.get("planted")) == p}
        for p in (False, True)
    )
    assert real == planted  # Same fields, so nothing on the page gives a planted row away.
    assert all(bool(r["pages"]) == bool(r["missing"]) for r in rows)
    assert not any({"expected", "decision", "reviewer", "family"} & r.keys() for r in rows)


def test_plain_explanations_cover_every_text_or_none(sealed, material):
    before = embedded(final.label_board(sealed, *material))
    assert before["words"] == {}
    quoted = {q["quote"].strip() for r in before["rows"] for f in r["facts"] for q in f["quotes"]}
    words = {
        "questions": {r["id"]: "Asks about " + r["id"] for r in before["rows"]},
        "quotes": dict.fromkeys(quoted, "Says something"),
    }
    path = sealed.home / "plain-words.json"
    path.write_text(json.dumps(words))
    after = embedded(final.label_board(sealed, *material))
    # The rows are the same, so choices saved in the browser still belong to them.
    assert after["rows"] == before["rows"]
    assert after["words"] == words["questions"] | words["quotes"]
    for part, key in (("questions", next(iter(final.WRONG_LABELS))), ("quotes", min(quoted))):
        for value in ("", "  "):
            path.write_text(json.dumps({**words, part: {**words[part], key: value}}))
            with pytest.raises(ValueError, match=f"1 {part} have no explanation"):
                final.label_board(sealed, *material)


@pytest.mark.parametrize("fooled", final.WRONG_LABELS)
def test_labels_are_refused_if_any_planted_one_was_approved(fooled, sealed, material):
    with pytest.raises(ValueError, match="1 planted wrong answers were accepted"):
        approve(sealed, material, fooled=[fooled])
    assert not sealed.reviews()


def test_labels_need_a_person_and_the_right_questions(sealed, material):
    source = label_file(sealed, material)
    for name in ("", "  ", AI_REVIEWER):
        with pytest.raises(ValueError, match="A person has to check"):
            final.import_labels(sealed, *material, source, name)
    data = json.loads(source.read_text())
    first = data["decisions"][0]
    for change, reason in (
        ({"split": "0" * 64}, "different set of questions"),
        ({"decisions": [{**first, "id": "H99"}, *data["decisions"][1:]]}, "different set"),
        ({"decisions": [{**first, "fingerprint": "0" * 64}, *data["decisions"][1:]]}, "Stale"),
        ({"decisions": [{**first, "accepted": None}, *data["decisions"][1:]]}, "valid boolean"),
    ):
        source.write_text(json.dumps({**data, **change}))
        with pytest.raises(ValueError, match=reason):
            final.import_labels(sealed, *material, source, "tester")
    assert not sealed.reviews()


def test_nothing_runs_until_the_labels_the_app_and_the_code_are_settled(
    sealed, material, monkeypatch
):
    with pytest.raises(ValueError, match="all twenty expected answers first"):
        run(sealed, material, monkeypatch)
    turned_down = [f"H{i:02}" for i in range(1, 7)]
    assert approve(sealed, material, turned_down=turned_down) == 14
    with pytest.raises(ValueError, match="Only 14 expected answers were approved"):
        run(sealed, material, monkeypatch)
    assert approve(sealed, material) == 20
    with monkeypatch.context() as patch:
        patch.setattr(final, "git", lambda *args: " M README.md")
        with pytest.raises(ValueError, match="Commit your changes"):
            run(sealed, material, monkeypatch)
    recorded = final.recorded_run()
    other = recorded.model_copy(
        update={"config": recorded.config.model_copy(update={"code": "0" * 64})}
    )
    with monkeypatch.context() as patch:
        patch.setattr(final, "recorded_run", lambda: other)
        with pytest.raises(ValueError, match="app changed since its answers were recorded"):
            run(sealed, material, monkeypatch)
    assert not sealed.started


def test_every_question_is_asked_once_and_an_outage_spares_the_rest(sealed, material, monkeypatch):
    assert approve(sealed, material, turned_down=["H03"]) == 19
    asked = []
    outage = {"H05": OUTAGE, "H06": OUTAGE}
    assert run(sealed, material, monkeypatch, failing=outage, asked=asked) == "failures"
    assert asked == ["H01", "H02", "H04", "H05", "H06"]
    with pytest.raises(ValueError, match="expected answers are fixed"):
        approve(sealed, material)
    with pytest.raises(ValueError, match="14 questions have not been asked yet"):
        final.answer_board(sealed, *material)
    # A denial before the first call is not an attempt, so that question waits.
    denied = {"failing": {"H09": Quota()}, "stage": "denied"}
    assert run(sealed, material, monkeypatch, asked=asked, **denied) == "quota"
    assert "H09" not in asked
    # A rate limit after a call is one, so it is saved as failed and never repeated.
    limited = {"H09": ProviderLimit()}
    assert run(sealed, material, monkeypatch, failing=limited, asked=asked) == "throttled"
    assert final.status(sealed).splitlines()[-1] == "Saved as failed: 3"
    assert run(sealed, material, monkeypatch, stopped=lambda: True, asked=asked) == "stopped"
    steps = []
    tell = lambda *step: steps.append(step)
    assert run(sealed, material, monkeypatch, asked=asked, tell=tell) == "complete"
    assert steps[0] == (8, 19) and steps[-1] == (19, 19)
    assert run(sealed, material, monkeypatch, asked=asked) == "complete"
    assert len(asked) == len(set(asked)) == 19


def test_a_rate_limit_on_the_last_sealed_question_counts_once(
    sealed, material, monkeypatch, capsys
):
    approve(sealed, material)
    assert run(sealed, material, monkeypatch, failing={"H20": ProviderLimit()}) == "complete"
    assert run(sealed, material, monkeypatch) == "complete"
    final.import_answers(sealed, *material, answer_file(sealed, material), "tester")
    result = final.publish(sealed, material[1])
    assert (result.answered + result.declined, result.errors) == (19, 1)
    assert result.reasons == {"quota": 1}
    shown = capsys.readouterr().out
    assert not any(c.question in shown for c in sealed.data.cases)


def test_the_public_result_counts_everything_and_names_nothing(sealed, material, monkeypatch):
    approve(sealed, material, turned_down=["H03"])
    run(sealed, material, monkeypatch, failing={"H05": OUTAGE, "H20": RuntimeError("private")})
    with pytest.raises(ValueError, match="17 answers still need a person's check"):
        final.publish(sealed, material[1])
    with pytest.raises(ValueError, match="A person has to check"):
        final.import_answers(sealed, *material, answer_file(sealed, material), AI_REVIEWER)
    source = answer_file(sealed, material, turned_down=["H01", "H16"])
    final.import_answers(sealed, *material, source, "tester")
    result = final.publish(sealed, material[1])
    assert (result.answerable, result.answered) == (14, 12)
    assert (result.unanswerable, result.declined) == (5, 3)
    assert (result.left_out, result.errors) == (1, 2)
    assert (result.labels_planted, result.labels_pointed_out) == (4, 0)
    assert result.reasons == {"provider_error": 1, "unexpected": 1}
    assert result.labels_checked_by == "person"
    kinds = json.loads((sealed.folder / "labels.json").read_text(encoding="utf8"))["labels"]
    assert len(kinds) == 19 and "H03" not in kinds
    text = final.RESULT.read_text(encoding="utf8")
    assert "tester" not in text and "private" not in text and '"H' not in text
    assert not any(c.question in text or c.family in text for c in sealed.data.cases)
    audits = json.loads((sealed.folder / "audits.json").read_text(encoding="utf8"))
    assert not any(a["release_replay"] for a in audits.values())
    # This run saved its fingerprint before the first question, so the score is today's.
    assert result.schema_version == 2 and final.validate_final() == "current"
    data = json.loads(text)
    for change in ({"answered": 15}, {"errors": 0}, {"left_out": 0}, {"reasons": {}}):
        with pytest.raises(ValidationError, match="do not add up"):
            final.Final.model_validate({**data, **change})
    with pytest.raises(ValidationError):
        final.Final.model_validate({**data, "answers_checked_by": "ai"})


def test_the_docs_the_app_quoted_can_be_explained_too(sealed, material, monkeypatch):
    approve(sealed, material)
    run(sealed, material, monkeypatch)
    before = embedded(final.answer_board(sealed, *material))
    cited = {q["quote"].strip() for r in before["rows"] for c in r["claims"] for q in c["quotes"]}
    assert before["words"] == {} and len(cited) > 1
    path = sealed.home / "plain-words.json"
    path.write_text(json.dumps({"cited": dict.fromkeys(cited, "Says something")}))
    assert embedded(final.answer_board(sealed, *material))["words"].keys() == cited
    path.write_text(json.dumps({"cited": dict.fromkeys(cited - {min(cited)}, "Says something")}))
    with pytest.raises(ValueError, match="1 cited have no explanation"):
        final.answer_board(sealed, *material)


def test_the_result_admits_which_planted_answers_were_pointed_out(sealed, material, monkeypatch):
    approve(sealed, material)
    run(sealed, material, monkeypatch)
    final.import_answers(sealed, *material, answer_file(sealed, material), "tester")
    path = sealed.home / "pointed-out.json"
    path.write_text(json.dumps(["D16", "D28", "D16"]))
    assert final.publish(sealed, material[1]).labels_pointed_out == 2
    assert '"D' not in final.RESULT.read_text(encoding="utf8")
    path.write_text(json.dumps(["D16", "H01"]))
    with pytest.raises(ValueError, match="1 IDs in pointed-out.json are not planted"):
        final.publish(sealed, material[1])


@pytest.mark.parametrize("fooled", final.WRONG_ANSWERS)
def test_the_final_review_is_refused_if_a_planted_answer_was_accepted(
    fooled, sealed, material, monkeypatch
):
    approve(sealed, material)
    run(sealed, material, monkeypatch)
    source = answer_file(sealed, material, fooled=[fooled])
    with pytest.raises(ValueError, match="1 planted wrong answers were accepted"):
        final.import_answers(sealed, *material, source, "tester")
    assert not (sealed.folder / "audits.json").exists()


def test_the_command_reports_counts_only(sealed, material, capsys):
    assert final.status(sealed) == "Expected answers checked: 0 of 20"
    approve(sealed, material, turned_down=["H03"])
    text = final.status(sealed)
    assert text.splitlines()[1:] == ["Approved: 19", "Questions asked: 0 of 19"]
    assert not any(c.id in text or c.question in text for c in sealed.data.cases)


def test_old_checkpoint_only_supports_its_error_code(sealed, material, monkeypatch):
    approve(sealed, material)
    run(sealed, material, monkeypatch, failing={"H05": OUTAGE})
    path = sealed.folder / "H05.json"
    old = json.loads(path.read_text(encoding="utf8"))
    del old["failure_digest"]
    old["checksum"] = digest(old["binding"], old["result"])
    path.write_text(json.dumps(old), encoding="utf8")
    source = answer_file(sealed, material)
    final.import_answers(sealed, *material, source, "tester")
    assert final.publish(sealed, material[1]).reasons == {"grader": 1}


@pytest.mark.parametrize(
    "dispute",
    ["conflict", "wrong reason", "wrong subtype", "missing digest", "left out", "interrupted"],
)
def test_run_integrity_a_disputed_final_test_stops_every_use(
    dispute, sealed, material, monkeypatch, tmp_path
):
    approve(sealed, material, turned_down=["H03"])
    subtype = dispute == "wrong subtype"
    failure = OUTAGE if subtype else ProviderLimit("private")
    run(sealed, material, monkeypatch, failing={"H05": failure})
    assert run(sealed, material, monkeypatch) == "complete"
    source = answer_file(sealed, material)
    final.import_answers(sealed, *material, source, "tester")
    assert final.publish(sealed, material[1]).reasons == {
        "provider_error" if subtype else "quota": 1
    }
    folder = sealed.folder
    if dispute == "conflict":
        (folder / "H01.conflict").touch()
    elif dispute == "missing digest":
        path = folder / "H05.json"
        data = json.loads(path.read_text(encoding="utf8"))
        del data["failure_digest"]
        path.write_text(json.dumps(data), encoding="utf8")
    elif dispute in ("wrong reason", "wrong subtype"):
        notes = json.loads((folder / "failures.json").read_text(encoding="utf8"))
        if subtype:
            notes["H05"]["grade_failure"] = "omitted_topic"
        else:
            notes["H05"]["code"] = "timeout"
        (folder / "failures.json").write_text(json.dumps(notes))
    elif dispute == "left out":  # A result for a question whose expected answer was turned down.
        (folder / "H03.json").write_bytes((folder / "H01.json").read_bytes())
    else:
        (folder / "H01.json").unlink()
        (folder / "H01.started").touch()
    before = everything(tmp_path)
    for attempt in (
        lambda: run(sealed, material, monkeypatch),
        lambda: final.answer_board(sealed, *material),
        lambda: final.import_answers(sealed, *material, source, "tester"),
        lambda: final.publish(sealed, material[1]),
    ):
        with pytest.raises(recording.Uncertain) as refused:
            attempt()
        assert everything(tmp_path) == before
        said = str(refused.value)
        assert "private" not in said and not any(
            c.id in said or c.question in said for c in sealed.data.cases
        )


COUNTS_TABLE = json.loads((ROOT / "tests/fixtures/final-counts.json").read_text(encoding="utf8"))


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("row", COUNTS_TABLE, ids=lambda row: row["name"])
def test_final_minimum_matches_the_shared_table(row, version):
    """The website checks the same rows, so the two validators can't drift apart."""
    first = json.loads((ROOT / "tests/fixtures/first-results.json").read_text(encoding="utf8"))
    report = first["final"]
    if version == 2:
        now = json.loads((ROOT / "evals/data/evaluation.json").read_text(encoding="utf8"))
        report |= {"schema_version": 2, "run_id": "f" * 32, "evaluation": now}
    data = json.dumps({**report, **row["counts"]})
    if row["accept"]:
        result = final.Final.model_validate_json(data)
        attribution.check_result(result)
        assert result.answerable + result.unanswerable >= final.MINIMUM
    else:
        with pytest.raises(ValidationError):
            final.Final.model_validate_json(data)
