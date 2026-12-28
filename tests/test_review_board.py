"""Reviewing development labels must never imply human approval or reveal sealed material."""

import json
import shlex
import sys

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
