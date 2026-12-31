"""Release safety checks. Never contact Supabase, GitHub, Render or Gemini."""

import hashlib
import ssl
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from evals.semantic import pack
from retrieval.corpus import digest
from retrieval.encoders import PREFERRED, Encoder, fixture
from scripts import db_release as release
from scripts.refresh_embeddings import prepare_bundle

NEW = "20270102000000_extra_title.sql"
SAFE = "ALTER TABLE sourcebound.documents ADD COLUMN extra_title text;"


def test_fingerprint_and_monotonic_history():
    files = release.files()
    old = release.hashes(files)
    assert not release.pending(files, old)
    assert release.pending({**files, NEW: SAFE}, old)[0][2:] == ("documents", "extra_title", "text")
    with pytest.raises(release.Blocked):
        release.enrollment_sql(files, "not reviewed")
    with pytest.raises(release.Blocked):
        release.pending(files, {})
    with pytest.raises(release.Blocked):
        release.pending({**files, release.INSTALL: SAFE}, old)
    with pytest.raises(release.Blocked):
        release.pending({**files, "20261230110000_earlier.sql": SAFE}, old)
    with pytest.raises(release.Blocked):
        release.pending(files, {**old, NEW: "0" * 64})


@pytest.mark.parametrize(
    "statement",
    [
        "drop table sourcebound.documents;",
        "alter table sourcebound.documents add column extra text not null;",
        SAFE + "\ncommit;",
        SAFE + " drop table sourcebound.beta_holds;",
        SAFE.replace("documents", "beta_usage"),
        SAFE.replace("sourcebound.", "public."),
        SAFE.replace(" text", " text default now()"),
        "grant all on schema sourcebound to public;",
    ],
)
def test_unreviewed_ddl_is_never_dispatched(statement):
    with pytest.raises(release.Blocked):
        release.column(statement)


def test_duplicate_versions_are_not_sorted_into_history(tmp_path):
    (tmp_path / release.INSTALL).write_text(SAFE)
    (tmp_path / "20270101000000_second.sql").write_text(SAFE)
    with pytest.raises(release.Blocked, match="duplicate"):
        release.files(tmp_path)


@pytest.mark.parametrize(
    "key,value",
    [
        ("GITHUB_REF", "refs/heads/feat/test"),
        ("GITHUB_EVENT_NAME", "pull_request"),
        ("GITHUB_REPOSITORY", "somebody/sourcebound"),
        ("RELEASE_MODE", "enabled"),
        ("SUPABASE_FREE_VERIFIED", "false"),
    ],
)
def test_disabled_job_cannot_open_a_connection(monkeypatch, key, value):
    for name, data in {
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REPOSITORY": "GitRohanM/sourcebound",
        "RELEASE_MODE": "apply",
        "SUPABASE_FREE_VERIFIED": "true",
    }.items():
        monkeypatch.setenv(name, data)
    monkeypatch.setenv(key, value)
    monkeypatch.setattr(sys, "argv", ["release", "ci"])
    monkeypatch.setattr(release.Snapshot, "load", lambda: None)
    monkeypatch.setattr(release, "connection", lambda: pytest.fail("connected"))
    with pytest.raises(release.Blocked):
        release.main()


def test_production_target_and_old_api_must_be_verified(monkeypatch):
    monkeypatch.setenv("SUPABASE_PROJECT_REF", "a" * 20)
    monkeypatch.setenv("SUPABASE_SESSION_HOST", "aws-0-region.pooler.supabase.com.invalid")
    with pytest.raises(release.Blocked):
        release.connection()
    monkeypatch.setattr(
        httpx,
        "get",
        lambda *a, **kw: httpx.Response(
            200, headers={"X-Sourcebound-Access": "pilot"}, json={"status": "ready"}
        ),
    )
    with pytest.raises(release.Blocked, match="pin"):
        release.check_pinned("https://api.example.org", "old")


def test_connection_trusts_only_the_supabase_root(monkeypatch):
    """Supabase signs its own certificates, so the public roots on a runner reject every one."""
    used = {}
    monkeypatch.setenv("SUPABASE_PROJECT_REF", "a" * 20)
    monkeypatch.setenv("SUPABASE_SESSION_HOST", "aws-0-ap-southeast-1.pooler.supabase.com")
    monkeypatch.setenv("SOURCEBOUND_DEPLOY_PASSWORD", "made-up")
    monkeypatch.setattr(release.psycopg, "connect", lambda **options: used.update(options))
    release.connection()
    assert used["sslmode"] == "verify-full"
    pem = Path(used["sslrootcert"]).read_text(encoding="ascii")
    assert pem.count("BEGIN CERTIFICATE") == 1
    # The same value in the official download, in supabase/cli and on the live pooler.
    assert hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest() == (
        "807025ad50d4ed219d2c9c7d299c004f824eb00cf7f65afef607d07b72e6cafa"
    )


def test_recovery_can_only_restore_a_previously_qualified_serving_pin(monkeypatch):
    ready = httpx.Response(
        200,
        headers={"X-Sourcebound-Access": "pilot", "X-Sourcebound-Pinned-Revision": "served"},
        json={"status": "ready"},
    )
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: ready)
    release.check_pinned("https://api.example.org", "failed", restoring="served")
    for other in (None, "unknown"):
        with pytest.raises(release.Blocked, match="pin"):
            release.check_pinned("https://api.example.org", "failed", restoring=other)


def test_incremental_vectors_need_a_confirmed_bound_and_separate_queries(monkeypatch):
    calls = []

    def fake(self, texts, query):
        calls.append((texts, query))
        return [fixture(t) for t in texts]

    monkeypatch.setattr(Encoder, "_gemini", fake)
    existing = {digest("document", "old"): pack(fixture("old"))}
    bundle = {"encoder": PREFERRED, "vectors": existing, "checksum": digest(existing)}
    docs = {digest("document", t): t for t in ["old", "new"]}
    queries = {digest("query", "new"): "new"}
    for cap, verified in [(0, False), (2, False), (1, True), (13, True)]:
        with pytest.raises(ValueError):
            prepare_bundle(
                bundle, docs, queries, Encoder(PREFERRED, call_limit=cap), free_verified=verified
            )
    assert not calls
    ready = prepare_bundle(
        bundle, docs, queries, Encoder(PREFERRED, call_limit=2), free_verified=True
    )
    assert prepare_bundle(ready, docs, queries, Encoder(PREFERRED)) == ready
    assert calls == [(["new"], False), (["new"], True)]
    corrupted = dict(ready, checksum="bad")
    with pytest.raises(ValueError):
        prepare_bundle(corrupted, docs, queries, Encoder(PREFERRED))


def test_capacity_margin_blocks_before_the_plan_limit():
    db = SimpleNamespace(
        execute=lambda sql: SimpleNamespace(fetchone=lambda: {"bytes": release.MAX_BYTES - 10})
    )
    with pytest.raises(release.Blocked, match="margin"):
        release.check_storage(db, 10)
