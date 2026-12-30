"""Recorded answers use simulated replies. No key, database or network is needed."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from apps.api.contracts import Passage
from apps.api.evidence import Answer, Draft, Grade, Part
from apps.api.grading import GradeIssue, GradingError
from apps.api.providers import Fixture, Quota, Settings
from apps.api.workflow import LOG
from evals import final, recording, semantic
from evals.compare import runs
from evals.compare.runs import PUBLIC
from evals.dataset import load_development
from evals.frozen import read_pages
from evals.recording import RECORDED
from evals.review import AI_REVIEWER
from evals.scoring import ScopeLeak, trace
from ingestion.corpus import ROOT
from retrieval.encoders import PREFERRED, fixture
from retrieval.indexes import INDEXES
from scripts.key_window import KEY


@pytest.fixture(scope="module")
def material():
    return load_development(), read_pages()


@pytest.fixture
def folders(tmp_path, monkeypatch):
    for module in (runs, recording):
        monkeypatch.setattr(module, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(recording, "SUMMARY", tmp_path / "public/recorded.json")
    # The published final test belongs to the published recording, not to these pretend ones.
    monkeypatch.setattr(final, "RESULT", tmp_path / "final.json")
    monkeypatch.setattr(recording, "REPLAYS", tmp_path / "replays")
    monkeypatch.setattr(recording, "BOARD", tmp_path / "board.html")
    return tmp_path


def passage_row(p, url, rank, scope):
    return Passage(
        id=p.id,
        revision=scope.revision,
        source=p.source,
        heading=p.heading,
        anchor=p.anchor,
        url=url,
        text=p.body,
        rank=rank,
        attempt=1,
        dense_rank=rank,
        lexical_rank=None,
        symbol_rank=None,
        score=0.1,
        matched=[],
    )


class Search:
    """Return each question's own evidence from the saved pages."""

    def __init__(self, dev, pages):
        self.cases = {c.question: c for c in dev.cases}
        self.pages = {p.source: p for p in pages}
        self.pool = SimpleNamespace(open=self.nothing, close=self.nothing)

    async def nothing(self):
        pass

    async def catalog(self):
        return SimpleNamespace(revision=INDEXES[PREFERRED]), PREFERRED

    async def retrieve(self, scope, query, text, attempt, model):
        case = self.cases[query.question]
        wanted = {f.section for f in case.facts} or {None}
        rows = []
        for source in scope.pages:
            for p in self.pages[source].passages:
                if (p.source, p.anchor) in wanted or (wanted == {None} and not rows):
                    rows.append(passage_row(p, self.pages[source].url, len(rows) + 1, scope))
        return rows[:8], "hybrid"


class Model(Fixture):
    mode = "live"

    def __init__(self, cases, failing=()):
        super().__init__()
        self.cases, self.failing = cases, dict(failing)
        self.models = []

    async def grade(self, question, rows, gaps):
        case = self.cases[question]
        self.usage.calls += 2
        if case.id in self.failing:
            raise self.failing[case.id]
        if case.expected != "answer":
            return Grade(parts=[Part(topic=case.missing[0], evidence=[])])
        spans = []
        for fact in case.facts:
            quote = fact.spans[0].quote
            row = next(r for r in rows if quote in r.text)
            start = row.text.index(quote)
            spans.append(
                {
                    "passage_id": row.id,
                    "start": start,
                    "end": start + len(quote),
                    "quote": quote,
                }
            )
        return Grade.model_validate(
            {"parts": [{"topic": f"part {i}", "evidence": [s]} for i, s in enumerate(spans)]}
        )

    async def generate(self, question, grade, *, fallback=False):
        self.usage.calls += 1
        facts = self.cases[question].facts
        return Answer(claims=[Draft(text=f.claim, references=[i]) for i, f in enumerate(facts)])


def session(material, monkeypatch, *, failing=(), max_calls=36):
    dev, pages = material
    search = Search(dev, pages)
    monkeypatch.setattr(recording, "Store", lambda url, cache_queries: search)
    # Publishing reloads the pages for each answer. One parsed copy keeps these tests quick.
    monkeypatch.setattr(runs, "read_pages", lambda: pages)
    run, folder = recording.open_run(dev)
    cfg = Settings(database_url="postgresql://unused", timeout=5)
    outcome = asyncio.run(
        recording.record(
            cfg,
            run,
            folder,
            dev,
            pages,
            max_calls=max_calls,
            pause=0,
            model=lambda: Model(search.cases, failing),
        )
    )
    return outcome, run, folder


def decisions(run, folder, material, *, wrong=(), fooled=()):
    cases, found = recording.results(run, folder, *material)
    rows = []
    for case, result in zip(cases, found, strict=True):
        if result.outcome == "error":
            continue
        good = case.id not in wrong
        rows.append(
            {
                "id": case.id,
                "fingerprint": runs.blank_audit(case, result)["fingerprint"],
                "supported": [good] * len(result.claims),
                "facts": [result.outcome == "answered"] * len(case.facts),
                "correct_refusal": good if result.outcome == "abstained" else None,
            }
        )
    planted = []
    for row in recording.planted_rows(*material):
        missed = row["id"] in fooled
        answered = row["outcome"] == "answered"
        planted.append(
            {
                "id": row["id"],
                "fingerprint": row["fingerprint"],
                "supported": [True] * len(row["claims"]),
                "facts": [answered] * (len(row["facts"]) - 1) + [answered and missed],
                "correct_refusal": None if answered else missed,
            }
        )
    path = folder.parent.parent / "answers.json"
    batch = {"format": "sourcebound-recorded-v2", "run": run.id}
    path.write_text(json.dumps({**batch, "decisions": rows, "planted": planted}))
    return path


def test_the_list_is_fixed_and_balanced(material):
    cases = runs.choose(material[0], "recording")
    assert tuple(c.id for c in cases) == RECORDED and len(set(RECORDED)) == 12
    assert [c.expected == "answer" for c in cases] == [True] * 8 + [False] * 4


def test_limits_and_quota_pause_without_repeating_finished_questions(
    material, folders, monkeypatch
):
    outcome, run, folder = session(material, monkeypatch, max_calls=7)
    assert outcome == "limit" and len(recording.pending(run, folder, material[0])) == 10
    before = {p.name: p.read_bytes() for p in folder.glob("D*.json")}
    outcome, again, _ = session(material, monkeypatch, failing={"D11": Quota()})
    assert outcome == "quota" and again.id == run.id
    assert recording.pending(run, folder, material[0])[0].id == "D11"
    assert session(material, monkeypatch)[0] == "complete"
    assert all((folder / name).read_bytes() == data for name, data in before.items())
    # A finished recording is never run again to look for a better score.
    outcome, same, _ = session(material, monkeypatch, failing={i: Quota() for i in RECORDED})
    assert outcome == "complete" and same.id == run.id


def test_a_failed_question_saves_its_reason_but_no_private_text(material, folders, monkeypatch):
    before = (LOG.level, list(LOG.handlers))
    failing = {"D22": RuntimeError("private"), "D29": GradingError(GradeIssue.PROVIDER)}
    _, _, folder = session(material, monkeypatch, failing=failing)
    text = (folder / "failures.json").read_text(encoding="utf8")
    saved = json.loads(text)
    assert set(saved) == {"D22", "D29"}
    assert [saved[i]["grade_failure"] for i in ("D22", "D29")] == ["unexpected", "provider_error"]
    assert saved["D22"]["error_types"] == ["RuntimeError"]
    assert all(s["code"] == "grader" and "1.grade" in s["timings_ms"] for s in saved.values())
    assert "private" not in text and not any(c.question in text for c in material[0].cases)
    assert (LOG.level, list(LOG.handlers)) == before


def test_a_clean_recording_has_no_failures_file(material, folders, monkeypatch):
    _, _, folder = session(material, monkeypatch)
    assert not (folder / "failures.json").exists()


def test_failures_and_rejected_answers_count_against_the_public_score(
    material, folders, monkeypatch
):
    _, run, folder = session(material, monkeypatch, failing={"D22": RuntimeError("private")})
    with pytest.raises(ValueError, match="Review every recorded answer first"):
        recording.publish(run, folder, *material)
    source = decisions(run, folder, material, wrong=("D05", "D36"))
    recording.import_reviews(run, folder, *material, source, "tester")
    summary = recording.publish(run, folder, *material)
    assert (summary.answered, summary.declined, summary.errors) == (6, 3, 1)
    assert not {"D05", "D22", "D36"} & set(summary.correct)
    names = {p.name for p in recording.REPLAYS.iterdir()}
    assert names == {i + "-B.json" for i in summary.correct}
    assert summary.commit == run.commit
    assert recording.validate_public() == {"recording": "current", "final test": "missing"}
    (recording.REPLAYS / "D01-B.json").unlink()
    with pytest.raises(ValueError, match="disagree"):
        recording.validate_public()


def test_reviews_for_another_run_or_changed_answer_are_rejected(material, folders, monkeypatch):
    _, run, folder = session(material, monkeypatch)
    source = decisions(run, folder, material)
    data = json.loads(source.read_text())
    for change in (
        {"run": "f" * 32},
        {"decisions": data["decisions"] + data["decisions"][:1]},
        {"decisions": [{**data["decisions"][0], "fingerprint": "0" * 64}]},
    ):
        source.write_text(json.dumps({**data, **change}))
        with pytest.raises(ValueError):
            recording.import_reviews(run, folder, *material, source, "tester")
    source.write_text(json.dumps({**data, "score": 12}))
    with pytest.raises(ValidationError):
        recording.import_reviews(run, folder, *material, source, "tester")


def test_review_page_embeds_answers_without_preselected_judgments(material, folders, monkeypatch):
    _, run, folder = session(material, monkeypatch)
    page = recording.board(run, folder, *material).read_text(encoding="utf8")
    data = page.split('type="application/json">', 1)[1].split("</script>", 1)[0]
    rows = json.loads(data)["rows"]
    planted = [r["id"] for r in rows if r.get("planted")]
    assert sorted(r["id"] for r in rows) == sorted([*RECORDED, *recording.PLANTED])
    assert set(planted) == set(recording.PLANTED) and "/*DATA*/" not in page
    # Mixed in, not grouped at one end where they would stand out.
    assert [r["id"] for r in rows if not r.get("planted")] != list(RECORDED)
    assert not any({"supported", "correct_refusal", "reviewer"} & r.keys() for r in rows)
    assert all(q["quote"] for r in rows for c in r["claims"] for q in c["quotes"])


def test_lines_quoted_one_after_another_are_shown_as_one_text():
    code = "raise Error(\n    code=404,\n)\n\nOther text"
    passages = {name: SimpleNamespace(text=code) for name in "ab"}
    spots = [("a", 0, 12), ("a", 17, 26), ("a", 27, 28), ("a", 36, 40), ("a", 0, 5), ("b", 6, 12)]
    refs = [SimpleNamespace(passage_id=p, start=start, end=end) for p, start, end in spots]
    shown = [p.text[start:end] for p, start, end in recording.quoted(passages, refs)]
    assert shown == ["raise Error(\n    code=404,\n)", "text", "raise", "Error("]


@pytest.mark.parametrize("fooled", recording.PLANTED)
def test_a_review_that_accepts_any_planted_wrong_answer_is_refused(
    fooled, material, folders, monkeypatch
):
    _, run, folder = session(material, monkeypatch)
    source = decisions(run, folder, material, fooled=[fooled])
    with pytest.raises(ValueError, match="1 planted wrong answers were accepted"):
        recording.import_reviews(run, folder, *material, source, "tester")
    assert not (folder / "audits.json").exists()
    data = json.loads(source.read_text())
    source.write_text(json.dumps({**data, "planted": data["planted"][:3] + data["planted"][:1]}))
    with pytest.raises(ValueError, match="does not cover the planted answers"):
        recording.import_reviews(run, folder, *material, source, "tester")


def test_planted_answers_never_reach_the_public_files(material, folders, monkeypatch):
    assert not set(recording.PLANTED) & set(RECORDED)
    _, run, folder = session(material, monkeypatch)
    recording.import_reviews(run, folder, *material, decisions(run, folder, material), "tester")
    assert recording.publish(run, folder, *material).correct == list(RECORDED)
    names = {p.name for p in recording.REPLAYS.iterdir()}
    assert not names & {i + "-B.json" for i in recording.PLANTED}


def test_the_published_record_says_who_did_the_checking(material, folders, monkeypatch):
    dev = material[0]
    _, run, folder = session(material, monkeypatch)
    source = decisions(run, folder, material)
    for reviewer, expected in ((AI_REVIEWER, "ai"), ("tester", "person")):
        recording.import_reviews(run, folder, *material, source, reviewer)
        assert recording.publish(run, folder, *material).answers_checked_by == expected
    ledger = {
        c.id: {"reviewer": "tester", "decision": "approved", "fingerprint": c.fingerprint}
        for c in dev.cases
    }
    monkeypatch.setattr(recording, "DATA", folders)
    # One label left to the AI keeps the whole set marked as AI-checked.
    for reviewer, expected in (("tester", "person"), (AI_REVIEWER, "ai")):
        ledger["D40"]["reviewer"] = reviewer
        (folders / "reviews.json").write_text(json.dumps(ledger))
        assert recording.publish(run, folder, *material).labels_checked_by == expected
        recording.validate_public()
    ledger["D40"]["reviewer"] = "tester"
    (folders / "reviews.json").write_text(json.dumps(ledger))
    with pytest.raises(ValueError, match="names the wrong reviewer"):
        recording.validate_public()


def test_readme_claims_a_human_check_only_when_the_record_does():
    record = json.loads((PUBLIC / "recorded.json").read_text(encoding="utf8"))
    readme = (ROOT / "README.md").read_text(encoding="utf8")
    person = record["answers_checked_by"] == "person"
    assert ("by hand" in readme) == person
    assert ("No person has checked them yet" in readme) != person


def test_vectors_can_be_rebuilt_from_the_saved_pages_alone(material, tmp_path, monkeypatch):
    calls = []

    def simulated(self, texts, *, query=False):
        calls.append((len(texts), query))
        return [fixture(text) for text in texts]

    monkeypatch.setattr(semantic, "BUNDLE", tmp_path / "vectors.json.gz")
    monkeypatch.setattr(semantic.Encoder, "embed", simulated)
    assert semantic.embed(*material) == len(calls) == 19
    assert [sum(n for n, query in calls if query == q) for q in (False, True)] == [249, 40]
    assert len(semantic.load_saved(*material).vectors) == 289


def test_saved_vectors_keep_database_precision_and_match_their_questions(material, monkeypatch):
    values = fixture("streaming response class")
    restored = semantic.unpack(semantic.pack(values))
    assert semantic.pack(restored) == semantic.pack(values)
    assert max(abs(a - b) for a, b in zip(values, restored, strict=True)) < 1e-7
    documents, queries = semantic.inputs(*material)
    assert (len(documents), len(queries)) == (249, 40)
    vectors = {key: semantic.pack(values) for key in documents.keys() | queries.keys()}
    bundle = {
        "encoder": PREFERRED,
        "revision": INDEXES[PREFERRED],
        "vectors": vectors,
        "checksum": semantic.digest(vectors),
    }
    expected = documents.keys() | queries.keys()
    assert (
        len(semantic.SavedEncoder(bundle, expected).embed(list(queries.values())[:2], query=True))
        == 2
    )
    for broken in ({"revision": "0" * 64}, {"checksum": "0" * 64}, {"vectors": {}}):
        with pytest.raises(ValueError, match="do not match"):
            semantic.SavedEncoder({**bundle, **broken}, expected)


def test_scores_reject_rows_from_the_other_index(material):
    case = material[0].cases[0]
    row = {"revision": INDEXES["fixture-words-v3"], "source": "path-params"}
    with pytest.raises(ScopeLeak):
        trace(case, "hybrid", [row], [], INDEXES[PREFERRED])


@pytest.mark.parametrize("value", ["", "short", "has a space " * 4, "x" * 200, 'quote"' * 8])
def test_key_window_rejects_text_that_is_not_a_key(value):
    assert not KEY.fullmatch(value)
