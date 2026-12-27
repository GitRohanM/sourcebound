"""Exercise the HTTP application against a disposable database with an empty active table."""

import asyncio
import json
import os
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import psycopg
import pytest
from pydantic import TypeAdapter

from apps.api.contracts import Event
from apps.api.main import create_app
from apps.api.providers import Fixture, Settings
from evals.frozen import read_pages
from ingestion.corpus import MANIFEST
from ingestion.encoders import Encoder
from ingestion.store import active, connect, publish, stage

ROUTE = "/api/v1/query/stream"
SCENARIO = MANIFEST["cases"][5]
TRACE = Path(__file__).parents[1] / "fixtures/phase-3-traces.json"
DEMO = TRACE.with_name("walkthrough.json")


class BrokenGrader(Fixture):
    async def grade(self, question, rows, gaps):
        raise RuntimeError("private provider detail")


def parse(response):
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    request_id = response.headers["x-request-id"]
    events = [
        json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")
    ]
    adapter = TypeAdapter(Event)
    for seq, data in enumerate(events, 1):
        assert data["seq"] == seq and data["request_id"] == request_id
        adapter.validate_python(data)
    assert sum(e["type"] in ("done", "error") for e in events) == 1
    assert events[-1]["type"] in ("done", "error")
    return events


def summary(events):
    return [
        {
            k: v
            for k, v in event.items()
            if k in ("type", "seq", "stage", "code", "outcome", "attempt", "provider")
        }
        | (
            {"sources": [p["source"] for p in event["passages"]]}
            if event["type"] == "retrieval"
            else {}
        )
        for event in events
    ]


async def walkthrough(url):
    settings = Settings(database_url=url, gemini_free_verified=False, corrective=True)
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        store = app.state.store
        assert (await client.get("/ready")).status_code == 200
        docs = (await client.get("/api/v1/documents")).json()
        assert len(docs["documents"]) == 20
        assert sum(d["chunks"] for d in docs["documents"]) == 249
        rev = docs["revision"]
        query = {
            "question": SCENARIO["question"],
            "document_ids": SCENARIO["scope"],
            "expected_revision": rev,
        }
        both = parse(await client.post(ROUTE, json=query))
        assert both[-1].get("outcome") == "answered", summary(both)
        passages = {p["id"]: p for e in both if e["type"] == "retrieval" for p in e["passages"]}
        claims = [e for e in both if e["type"] == "claim"]
        assert len(claims) == 2
        for claim, term, source in zip(
            claims,
            ["EventSourceResponse", "RequestValidationError"],
            SCENARIO["scope"],
            strict=True,
        ):
            ref = claim["citations"][0]
            p = passages[ref["passage_id"]]
            assert term in claim["text"] and term in ref["quote"]
            assert p["source"] == source and p["revision"] == rev
            assert p["text"][ref["start"] : ref["end"]] == ref["quote"]
        assert len(store.cache) == 1
        narrowed = {
            **query,
            "document_ids": ["server-sent-events"],
            "history": [
                {
                    "question": query["question"],
                    "document_ids": query["document_ids"],
                    "revision": rev,
                }
            ],
        }
        response = await client.post(ROUTE, json=narrowed)
        assert "RequestValidationError" not in response.text
        partial = parse(response)
        assert partial[-1]["outcome"] == "abstained" and partial[-1]["attempt"] == 2
        assert "invalid request bodies" in partial[-1]["message"]
        assert all(e["type"] != "claim" for e in partial)
        assert len(store.cache) == 1
        # Only the two public starter scopes. Never record arbitrary API traffic.
        demo = {"question": query["question"], "revision": rev}
        for name, events in (("both", both), ("streaming", partial)):
            assert events[0]["mode"] == "fixture"
            anonymous_id = ("a" if name == "both" else "b") * 32
            demo[name] = [{**event, "request_id": anonymous_id} for event in events]
        check_snapshot(DEMO, demo)
        for case in MANIFEST["cases"]:
            body = {"question": case["question"], "expected_revision": rev}
            if case["scope"] is not None:
                body["document_ids"] = case["scope"]
            result = parse(await client.post(ROUTE, json=body))
            expected = "answered" if case["expected"] == "answer" else "abstained"
            assert result[-1].get("outcome") == expected, (case["id"], summary(result))
        with patch.object(store, "vector", AsyncMock(side_effect=TimeoutError)):
            lexical = parse(await client.post(ROUTE, json=query))
            assert any(e["type"] == "retrieval" and e["search"] == "lexical" for e in lexical)
            assert lexical[-1].get("outcome") in ("answered", "abstained")
            assert all(
                p["dense_rank"] is None
                for e in lexical
                if e["type"] == "retrieval"
                for p in e["passages"]
            )
        unknown = parse(
            await client.post(
                ROUTE, json={**query, "question": "A novel question outside the demo?"}
            )
        )
        assert unknown[-1]["code"] == "grader" and not any(e["type"] == "claim" for e in unknown)
        assert (
            parse(await client.post(ROUTE, json={**query, "document_ids": []}))[-1]["outcome"]
            == "abstained"
        )
        assert (
            await client.post(ROUTE, json={**query, "document_ids": ["missing"]})
        ).status_code == 422
        assert (
            await client.post(ROUTE, json={**query, "expected_revision": "0" * 64})
        ).status_code == 409
        async with store.pool.connection() as conn:
            assert (await (await conn.execute("select current_user as name")).fetchone())[
                "name"
            ] == "sourcebound_api"
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                await conn.execute("delete from sourcebound.documents where false")
        assert await store.reserve(1, 100, 90)
        assert not await store.reserve(1, 100, 1)
        assert not await store.reserve(2, 100, 11)
        assert store.pool.max_size == 3
    assert store.pool.closed
    app = create_app(settings, model_factory=BrokenGrader)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        failed = parse(await client.post(ROUTE, json=query))
        assert failed[-1]["code"] == "grader" and "private provider detail" not in str(failed)
        assert any(e["type"] == "retrieval" and e["passages"] for e in failed)
        assert not any(e["type"] == "claim" for e in failed)
    return {
        "success": summary(both),
        "abstention": summary(partial),
        "service_error": summary(failed),
    }


@pytest.mark.postgres
def test_disposable_walkthrough(monkeypatch):
    url = os.getenv("SOURCEBOUND_EMPTY_DATABASE_URL")
    if not url:
        pytest.skip("Requires a disposable migrated database")
    monkeypatch.setenv("SOURCEBOUND_DATABASE_URL", url)
    with connect() as db:
        if active(db):
            pytest.fail("Use a fresh disposable database for the HTTP walkthrough")
        rev = stage(db, read_pages(), Encoder())
        publish(db, rev, expected=None)
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        traces = runner.run(walkthrough(url))
    if os.getenv("SOURCEBOUND_RECORD_TRACES") == "1":
        TRACE.write_text(json.dumps(traces, indent=2) + "\n", encoding="utf8")
    assert traces == json.loads(TRACE.read_text(encoding="utf8"))


def check_snapshot(path, content):
    if os.getenv("SOURCEBOUND_RECORD_WALKTHROUGH") == "1":
        path.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
    assert json.loads(path.read_text(encoding="utf8")) == content


def test_web_manifest():
    from ingestion.store import prepare

    pages = read_pages()
    snapshot = {
        "revision": prepare(pages, Encoder()).revision,
        "documents": [
            {
                "id": page.source,
                "title": page.title,
                "url": page.url,
                "chunks": len(page.passages),
                "headings": [
                    {"title": title, "anchor": anchor}
                    for title, anchor in dict.fromkeys((p.heading, p.anchor) for p in page.passages)
                ],
            }
            for page in pages
        ],
    }
    check_snapshot(TRACE.with_name("manifest.json"), snapshot)
