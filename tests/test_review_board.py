"""Reviewing development labels must never imply human approval or reveal sealed material."""

import hashlib
import json
import shlex
import sys
from base64 import b64encode

import pytest
from bs4 import BeautifulSoup

from evals import review
from evals.dataset import load_development
from evals.frozen import read_pages
from evals.review_board import render_board


def test_board_includes_only_development_sources_and_current_decisions(tmp_path):
    dev = load_development()
    pages = read_pages()
    ledger = tmp_path / "reviews.json"
    reviews = {
        case.id: {"fingerprint": case.fingerprint, "decision": status, "reviewer": "private name"}
        for case, status in zip(dev.cases[:2], ("approved", "rejected"), strict=True)
    }
    original = json.dumps(reviews)
    ledger.write_text(original)
    board = render_board(dev, pages, ledger)
    assert ledger.read_text() == original
    assert "private name" not in board
    doc = BeautifulSoup(board, "html.parser")
    assert not doc.select("script,iframe,form,img,link")
    assert len(doc.select("details.approved")) == len(doc.select("details.rejected")) == 1
    assert len(doc.select("details.pending")) == 38
    assert len(doc.select("article")) == len(pages)
    for link in doc.select("a"):
        assert link["href"].startswith("#") and doc.find(id=link["href"][1:])
    for case, card in zip(dev.cases, doc.select("details"), strict=True):
        assert case.question == card.strong.get_text()
        assert case.fingerprint in card.code.get_text()
        assert [m.get_text() for m in card.select("mark")] == [
            s.quote for fact in case.facts for s in fact.spans
        ]
    reviews[dev.cases[0].id]["fingerprint"] = "wrong"
    ledger.write_text(json.dumps(reviews))
    with pytest.raises(ValueError, match="stale"):
        render_board(dev, pages, ledger)
    with pytest.raises(ValueError, match="development"):
        render_board(dev.model_copy(update={"split": "heldout"}), pages, ledger)


def test_review_command_requires_an_explicit_reviewer_and_refreshes_board(tmp_path, monkeypatch):
    # Exercise a generated command against a throwaway ledger only.
    monkeypatch.setattr(review, "ROOT", tmp_path)
    monkeypatch.setattr(review, "HERE", tmp_path)
    monkeypatch.setattr(sys, "argv", ["evals.review"])
    review.main()
    board = tmp_path / "data" / "development-review.html"
    ledger = tmp_path / "reviews.json"
    first = BeautifulSoup(board.read_text(encoding="utf8"), "html.parser").select_one("details")
    command = shlex.split(first.code.get_text().replace("DECISION", "rejected"))
    monkeypatch.setattr(sys, "argv", command[command.index("evals.review") :])
    with pytest.raises(SystemExit) as error:
        review.main()
    assert error.value.code == 2
    assert json.loads(ledger.read_text()) == {}
    sys.argv[-1] = "synthetic-test"
    review.main()
    updated = BeautifulSoup(board.read_text(encoding="utf8"), "html.parser")
    assert len(updated.select("details.rejected")) == 1
    assert len(updated.select("details.pending")) == 39
    assert list(json.loads(ledger.read_text())) == [load_development().cases[0].id]


def batch(dev):
    return {
        "format": "sourcebound-development-v1",
        "dataset": dev.fingerprint,
        "decisions": [
            {"id": c.id, "fingerprint": c.fingerprint, "decision": decision}
            for c, decision in zip(dev.cases[:2], ("approved", "rejected"), strict=True)
        ],
    }


def test_offline_session_round_trip(tmp_path, monkeypatch):
    dev = load_development()
    monkeypatch.setattr(review, "ROOT", tmp_path)
    monkeypatch.setattr(review, "HERE", tmp_path)
    path = tmp_path / "sourcebound-decisions.json"
    path.write_text(json.dumps(batch(dev)))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "evals.review",
            "--import-decisions",
            str(path),
            "--reviewer",
            "synthetic-person",
        ],
    )
    review.main()
    session = tmp_path / "data/review-session.html"
    doc = BeautifulSoup(session.read_text(encoding="utf8"), "html.parser")
    assert len(doc.select("script")) == 1
    digest = b64encode(hashlib.sha256(doc.script.string.encode()).digest()).decode()
    policy = doc.select_one("meta[http-equiv]")["content"]
    assert "default-src 'none'" in policy and f"script-src 'sha256-{digest}';" in policy
    assert not doc.select("script[src],iframe,form,img,link")
    assert "synthetic-person" not in str(doc)
    assert [bar["value"] for bar in doc.select("progress")] == ["2", "1"]
    assert len(doc.select("details.pending .decision")) == 38
    assert not doc.select("details.approved input,details.rejected input")
    assert doc.main["data-dataset"] == dev.fingerprint
    for case, card in zip(dev.cases, doc.select("details"), strict=True):
        assert card["data-case"] == case.id and card["data-fingerprint"] == case.fingerprint
    assert len(json.loads((tmp_path / "reviews.json").read_text())) == 2


@pytest.mark.parametrize(
    "problem",
    [
        "dataset",
        "unknown",
        "duplicate",
        "stale",
        "extra",
        "empty",
        "choice",
        "reviewer",
        "conflict",
        "corrupt_ledger",
        "oversized",
        "private",
    ],
)
def test_invalid_import_never_changes_ledger(tmp_path, problem):
    dev = load_development()
    data = batch(dev)
    first, second = data["decisions"]
    ledger = tmp_path / "reviews.json"
    path = tmp_path / "batch.json"
    reviewer = "synthetic"
    existing = {}
    if problem == "dataset":
        data["dataset"] = "different"
    elif problem == "unknown":
        second["id"] = "H01"
    elif problem == "duplicate":
        data["decisions"][1] = first
    elif problem == "stale":
        second["fingerprint"] = "old"
    elif problem == "extra":
        second["comment"] = "unexpected"
    elif problem == "empty":
        data["decisions"] = []
    elif problem == "choice":
        second["decision"] = "pending"
    elif problem == "reviewer":
        reviewer = "YOUR_REVIEWER_ID"
    elif problem == "oversized":
        data["dataset"] = "x" * 65536
    elif problem in ("conflict", "corrupt_ledger"):
        existing[second["id"]] = {
            "reviewer": "old",
            "decision": "approved",
            "fingerprint": second["fingerprint"] if problem == "conflict" else "stale",
        }
    elif problem == "private":
        dev = dev.model_copy(update={"split": "heldout"})
    path.write_text(json.dumps(data))
    ledger.write_text(json.dumps(existing))
    before = ledger.read_bytes()
    with pytest.raises(ValueError):
        review.import_decisions(dev, ledger, path, reviewer)
    assert ledger.read_bytes() == before


def test_a_person_replaces_an_ai_check_but_an_ai_never_replaces_a_person(tmp_path):
    dev = load_development()
    data = batch(dev)
    first, second = data["decisions"]
    ledger, path = tmp_path / "reviews.json", tmp_path / "batch.json"
    other = next(c for c in dev.cases if c.id not in (first["id"], second["id"]))
    entries = [(first["id"], first["fingerprint"]), (second["id"], second["fingerprint"])]
    ledger.write_text(
        json.dumps(
            {
                key: {"reviewer": review.AI_REVIEWER, "decision": "approved", "fingerprint": value}
                for key, value in [*entries, (other.id, other.fingerprint)]
            }
        )
    )
    path.write_text(json.dumps(data))
    review.import_decisions(dev, ledger, path, "tester")
    saved = json.loads(ledger.read_text())
    assert {key: saved[key]["reviewer"] for key, _ in entries} == dict.fromkeys(
        (first["id"], second["id"]), "tester"
    )
    assert saved[other.id]["reviewer"] == review.AI_REVIEWER
    before = ledger.read_bytes()
    with pytest.raises(ValueError, match="previously reviewed"):
        review.import_decisions(dev, ledger, path, review.AI_REVIEWER)
    assert ledger.read_bytes() == before
