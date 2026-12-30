"""Run against a migrated local database. All test mutations roll back."""

import os
from dataclasses import replace

import psycopg
import pytest

from evals.dataset import load_development
from evals.frozen import load_encoder, read_pages
from ingestion.corpus import MANIFEST, check_evidence, extract
from ingestion.pilot import check_literals, run_pilot
from ingestion.store import (
    active,
    cache_get,
    cache_put,
    candidates,
    connect,
    publish,
    search,
    select_hits,
    stage,
)
from retrieval.encoders import COMPARATOR, Encoder

pytestmark = pytest.mark.postgres


@pytest.fixture
def db(monkeypatch):
    url = os.getenv("SOURCEBOUND_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set SOURCEBOUND_TEST_DATABASE_URL to run PostgreSQL tests")
    monkeypatch.setenv("SOURCEBOUND_DATABASE_URL", url)
    with connect() as conn, conn.transaction(force_rollback=True):
        yield conn


def page(key, body):
    return extract(
        {"key": key, "url": f"https://fastapi.tiangolo.com/tutorial/{key}/"},
        f'<article><h1 id="main">Example</h1><p>{body}</p></article>',
    )


def activate(db, pages, encoder):
    rev = stage(db, pages, encoder)
    publish(db, rev, expected=active(db))
    return rev


def test_literal_parity_and_filter_before_every_limit(db):
    assert check_literals(db) == 16
    enc = Encoder()
    pages = [page(f"neighbor-{i}", "A server --reload-dir --reload") for i in range(24)]
    pages.extend([page("only", "This server uses --reload"), page("other", "--reload-dir")])
    rev = activate(db, pages, enc)
    hits = search(db, "server --reload", enc, scope=["only"], expected=rev)
    assert len(hits) == 1 and hits[0]["matched"] == ["--reload"]
    assert hits[0]["score"] == pytest.approx(3 / 61)
    assert (hits[0]["dense_rank"], hits[0]["lexical_rank"], hits[0]["symbol_rank"]) == (1, 1, 1)
    hits = search(db, "--reload", enc, scope=["only", "other"], lexical_only=True)
    assert hits[0]["source"] == "only"
    assert all(h["symbol_rank"] is None for h in hits if h["source"] == "other")
    calls = enc.calls
    assert search(db, "test", enc, scope=[]) == []
    with pytest.raises(ValueError, match="Unknown page"):
        search(db, "test", enc, scope=["missing"])
    with pytest.raises(ValueError, match="stale"):
        search(db, "test", enc, expected="unknown")
    with pytest.raises(ValueError, match="incompatible"):
        search(db, "test", Encoder(COMPARATOR))
    assert enc.calls == calls


def test_repeat_rollback_and_immutable_snapshot(db):
    enc = Encoder()
    original = page("first", "Original contents")
    rev = activate(db, [original], enc)
    calls = enc.calls
    assert stage(db, [original], enc) == rev and enc.calls == calls
    # A duplicate canonical URL fails at the database boundary during staging.
    invalid = replace(page("duplicate", "Broken update"), url=original.url)
    with pytest.raises(psycopg.errors.UniqueViolation):
        stage(db, [original, invalid], enc)
    assert active(db) == rev
    assert "Original contents" in search(db, "contents", enc)[0]["body"]
    new = stage(db, [page("first", "Replacement")], enc)
    assert active(db) == rev
    publish(db, new, expected=rev)
    with pytest.raises(ValueError, match="stale"):
        search(db, "contents", enc, expected=rev)
    with pytest.raises(ValueError, match="changed"):
        publish(db, rev, expected=rev)
    assert active(db) == new
    assert "Original contents" in search(db, "contents", enc, candidate=rev)[0]["body"]
    publish(db, rev, expected=new)
    assert active(db) == rev


def test_cache_changes_with_page_set_revision_and_expiry(db):
    enc = Encoder()
    pages = [page("first", "a test"), page("second", "more evidence")]
    rev = activate(db, pages, enc)
    calls = enc.calls
    for scope in (["first", "second"], ["second", "first"], ["first"]):
        search(db, "public test", enc, scope=scope, approved=True)
    assert enc.calls == calls + 2
    search(db, "public test", enc)
    assert enc.calls == calls + 3
    db.execute("update result_cache set expires_at=now() where revision=%s", (rev,))
    search(db, "public test", enc, approved=True)
    assert enc.calls == calls + 4
    new = activate(db, pages + [page("third", "other")], enc)
    calls = enc.calls
    search(db, "public test", enc, scope=["first", "second"], approved=True)
    assert enc.calls == calls + 1
    with pytest.raises(ValueError, match="approved"):
        cache_put(db, "demo", rev, "key", {"example": 1})
    cache_put(db, "demo", rev, "key", {"example": 1}, approved=True)
    assert cache_get(db, "demo", rev, "key") == {"example": 1}
    assert cache_get(db, "demo", new, "key") is None
    assert cache_get(db, "evaluation", rev, "key") is None


def test_original_starters(db):
    corpus = read_pages()
    for full in (False, True):
        pages = [p for p in corpus if full or p.source in MANIFEST["smoke_sources"]]
        spans = [s for s in check_evidence(pages) if s["case"] == "dev-05"]
        article = next(p.article for p in pages if p.source == spans[0]["source"])
        assert article[spans[0]["start"] : spans[1]["end"]] == "X-Accel-Buffering: no"
        result = run_pilot(db, pages, Encoder())
        assert result["passed"] and result["complete_at_8"] == 6
        assert result["repeat_import_calls"] == 0
        assert len(result["cases"]) == len(MANIFEST["cases"])
        assert all(h["source"] == "server-sent-events" for h in result["cases"][6]["top8"])


def test_retrieval_methods_isolate_branches_and_share_scope(db):
    dev = load_development()
    pages = read_pages()
    encoder = load_encoder(dev, pages)
    rev = stage(db, pages, encoder)
    case = next(c for c in dev.cases if c.expected == "partial")
    kwargs = {"scope": case.scope, "candidate": rev}
    calls = encoder.calls
    lex = candidates(db, case.question, encoder, method="lexical", **kwargs)
    assert encoder.calls == calls
    assert lex and all(r["dense_rank"] is None for r in lex)
    vec = candidates(db, case.question, encoder, method="vector", **kwargs)
    assert vec and all(r["lexical_rank"] is None and r["symbol_rank"] is None for r in vec)
    hybrid = candidates(db, case.question, encoder, method="hybrid", **kwargs)
    assert {r["id"] for r in hybrid} == {r["id"] for r in vec + lex}
    assert all(r["source"] in case.scope and r["revision"] == rev for r in hybrid)
    assert select_hits(hybrid) == search(db, case.question, encoder, **kwargs)
    assert select_hits(lex) == search(db, case.question, encoder, lexical_only=True, **kwargs)
    with pytest.raises(ValueError, match="Unknown search method"):
        candidates(db, case.question, encoder, method="unknown", **kwargs)
