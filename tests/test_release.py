"""Guard the public demo and serving image inputs."""

import asyncio
import json
import shutil
import tomllib
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from apps.api.contracts import Documents
from apps.api.main import create_app
from apps.api.providers import Settings
from apps.api.starters import STARTERS
from ingestion.corpus import MANIFEST, ROOT
from retrieval.encoders import FIXTURE
from scripts import release

ORIGIN = "https://docs.example.org"
ROUTE = "/api/v1/query/stream"
REQUEST = {"question": STARTERS["dev-06"], "expected_revision": "a" * 64}


def test_public_inputs_and_data_api():
    assert STARTERS == {case["id"]: case["question"] for case in MANIFEST["cases"]}
    config = tomllib.loads((ROOT / "supabase/config.toml").read_text(encoding="utf8"))["api"]
    assert "sourcebound" not in config["schemas"] + config["extra_search_path"]
    assert config["auto_expose_new_tables"] is False
    with pytest.raises(ValueError, match="fixture only"):
        create_app(Settings(public=True, gemini_free_verified=True))


@pytest.mark.parametrize(
    "origin",
    [
        "*",
        "null",
        "https://foo.com/path",
        "http://example.org",
        "https://user@host",
        "https://*.org",
        "https://x.org?a",
    ],
)
def test_reject_ambiguous_origins(origin):
    with pytest.raises(ValidationError):
        Settings(origins=[origin])


def test_public_origin_question_and_visitor_limits():
    async def check():
        db = AsyncMock()
        db.catalog.return_value = Documents(revision="b" * 64, documents=[]), FIXTURE
        app = create_app(Settings(public=True, origins=[ORIGIN], visitor_requests=2), store=db)

        def client(address):
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(address, 123)),
                base_url="https://test",
            )

        async with (
            app.router.lifespan_context(app),
            client("127.0.0.1") as one,
            client("127.0.0.2") as two,
        ):
            assert (await one.post(ROUTE, json=REQUEST)).status_code == 403
            one.headers["origin"] = two.headers["origin"] = ORIGIN
            private = {**REQUEST, "question": "private text"}
            assert (await one.post(ROUTE, json=private)).status_code == 403
            prior = {"question": "private text", "document_ids": [], "revision": "a" * 64}
            assert (await one.post(ROUTE, json={**REQUEST, "history": [prior]})).status_code == 403
            db.catalog.assert_not_called()
            for _ in range(2):
                assert (await one.post(ROUTE, json=REQUEST)).status_code == 409
            blocked = await one.post(ROUTE, json=REQUEST, headers={"x-forwarded-for": "127.0.0.2"})
            assert blocked.status_code == 429
            assert (await two.post(ROUTE, json=REQUEST)).status_code == 409
            assert db.catalog.await_count == 3

    asyncio.run(check())


def test_replay_must_match_reviewed_evidence(tmp_path, monkeypatch):
    folder = tmp_path / "replays"
    folder.mkdir()
    payload = {"run_id": "a" * 32, "case_id": "D14", "variant": "A", "events": []}
    replay = folder / "D14-A.json"
    replay.write_text(json.dumps(payload))
    monkeypatch.setattr(release, "read_run", lambda run_id: (None, None))
    monkeypatch.setattr(release, "approved_replay", lambda *args: payload)
    release.check_replays(tmp_path)
    replay.write_text(json.dumps({**payload, "events": ["edited"]}))
    with pytest.raises(ValueError, match="reviewed evidence"):
        release.check_replays(tmp_path)
    replay.rename(folder / "H01-A.json")
    with pytest.raises(ValueError, match="Unexpected replay"):
        release.check_replays(tmp_path)


def test_release_archive_detects_mixed_builds(tmp_path, monkeypatch):
    web = tmp_path / "web"
    site = web / "out"
    for route in release.ROUTES:
        (site / route).mkdir(parents=True, exist_ok=True)
        (site / route / "index.html").write_text("Open replay")
    shutil.copyfile(ROOT / "fixtures/FASTAPI-LICENSE", site / "FASTAPI-LICENSE.txt")
    public = web / "public/benchmarks"
    public.mkdir(parents=True)
    (public / "development.json").write_text("{}")
    shutil.copytree(public, site / "benchmarks", dirs_exist_ok=True)
    monkeypatch.setattr(release, "WEB", web)
    monkeypatch.setattr(release, "RELEASES", tmp_path / "archives")
    monkeypatch.setattr(release, "validate", lambda: None)
    monkeypatch.setattr(release.subprocess, "run", lambda *a, **kw: None)
    monkeypatch.setattr(
        release, "run", lambda cmd, *a: "sha256:" + "1" * 64 if cmd == "docker" else "a" * 40
    )
    release.assemble()
    (archive,) = release.RELEASES.iterdir()
    record = release.verify(archive)
    assert record["indexed_pages"] == 20 and record["passages"] == 249
    assert list(record["reports"]) == ["development.json"]
    (archive / "site/index.html").write_text("Ask live")
    with pytest.raises(ValueError, match="live-enabled"):
        release.verify(archive)
    (archive / "site/index.html").write_text("Older export")
    with pytest.raises(ValueError, match="changed archive"):
        release.verify(archive)
