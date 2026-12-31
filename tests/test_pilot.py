"""Exercise invite-only live questions with no provider or private benchmark traffic."""

import asyncio
import hashlib
import json
import logging
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest
from google.genai import types
from google.genai.errors import APIError
from psycopg.errors import UndefinedFunction
from pydantic import ValidationError

from apps.api.contracts import Documents, Passage, Query
from apps.api.database import Scope, Store
from apps.api.main import create_app
from apps.api.providers import Assessment, Live, Quota, Settings
from evals.compare.runs import configuration, inputs
from evals.dataset import load_development
from evals.frozen import read_pages
from ingestion.corpus import ROOT
from ingestion.store import prepare
from retrieval.encoders import COMPARATOR, FIXTURE, MODELS, PREFERRED, Encoder, fixture
from retrieval.indexes import INDEXES
from scripts import pilot
from scripts.pilot import configuration as pilot_configuration
from scripts.pilot import probe
from scripts.stage_report import summarize

ORIGIN = "https://pilot.example.org"
TOKEN = "test-invitation-only-" * 2
BETA_CODE = "b" * 43
ROUTE = "/api/v1/query/stream"
QUESTION = "How can I disable per-request dependency caching?"
QUOTE = "use_cache=False"


def settings(**changes):
    return Settings(
        **{
            "database_url": None,
            "public": False,
            "origins": [ORIGIN],
            "pilot_token": TOKEN,
            "gemini_free_verified": True,
            "gemini_key": "test-provider-key",
            "groq_free_verified": False,
            "daily_calls": 12,
            "daily_tokens": 60000,
            "live_encoder": PREFERRED,
            **changes,
        }
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"pilot_token": None},
        {"beta": True},
        {"beta": True, "pilot_token": None, "daily_calls": 13},
        {"beta": True, "pilot_token": None, "daily_tokens": 150001},
        {"beta": True, "pilot_token": None, "corrective": True},
        {"grade_retry": True},
        {"beta": True, "pilot_token": None, "groq_free_verified": True, "groq_key": "test"},
        {"pilot_token": "short"},
        {"pilot_token": " " * 40},
        {"public": True},
        {"gemini_key": None},
        {"gemini_key": TOKEN},
        {"daily_calls": 0},
        {"daily_tokens": 0},
        {"gemini_free_verified": False},
        {"origins": []},
        {"groq_free_verified": True, "groq_key": None},
    ],
)
def test_pilot_requires_explicit_configuration(changes):
    with pytest.raises(ValueError):
        create_app(settings(**changes))


@pytest.mark.parametrize("provider_limit", [False, True])
def test_embedding_quota_stops_before_lexical_fallback_or_grading(provider_limit):
    async def check():
        store = MagicMock()
        store.cache_queries = False
        store.vector = Store.vector.__get__(store)
        store.charge = AsyncMock(return_value=provider_limit)
        sdk = MagicMock()
        sdk.__aenter__.return_value = sdk
        sdk.models.embed_content = AsyncMock(side_effect=APIError(429, {"message": "quota"}))
        model = Live(settings(beta=True, pilot_token=None), store, tester=uuid4())
        model.held = True
        model.google = MagicMock(return_value=sdk)
        scope = Scope(INDEXES[PREFERRED], ("dependencies",), PREFERRED)
        query = Query(question=QUESTION, expected_revision=scope.revision)
        with pytest.raises(Quota):
            await Store.retrieve(store, scope, query, QUESTION, 1, model)
        store.charge.assert_awaited_once()
        store.pool.connection.assert_not_called()
        assert sdk.models.embed_content.await_count == int(provider_limit)
        sdk.models.generate_content.assert_not_called()

    asyncio.run(check())


def test_allowance_is_private_read_only_and_never_calls_the_model():
    async def check():
        store = AsyncMock()
        owner = uuid4()
        digest = hashlib.sha256(BETA_CODE.encode()).hexdigest()
        store.tester.side_effect = lambda value: owner if value == digest else None
        expected = {
            "calls_remaining": 2,
            "tokens_remaining": 24900,
            "shared_exhausted": False,
            "resets_at": "2027-01-02T00:00:00Z",
        }
        store.allowance.return_value = expected
        model = MagicMock()
        app = create_app(settings(beta=True, pilot_token=None), store=store, model_factory=model)
        path = "/api/v1/allowance"
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="https://api.example.org"
            ) as client,
        ):
            good = {"Origin": ORIGIN, "Authorization": "Bearer " + BETA_CODE}
            for headers, status in [
                ({"Origin": ORIGIN}, 401),
                ({**good, "Authorization": "Bearer " + "z" * 43}, 401),
                ({**good, "Origin": "https://unknown.example.org"}, 403),
            ]:
                assert (await client.get(path, headers=headers)).status_code == status
            store.allowance.assert_not_awaited()
            response = await client.get(path, headers=good)
            assert response.status_code == 200 and response.json() == expected
            assert "no-store" in response.headers["cache-control"]
            store.allowance.assert_awaited_once_with(owner, 12, 60000)
            store.allowance.return_value = None
            assert (await client.get(path, headers=good)).status_code == 401
            store.allowance.side_effect = TimeoutError
            assert (await client.get(path, headers=good)).status_code == 503
            store.admit.assert_not_awaited()
            store.charge.assert_not_awaited()
            store.record.assert_not_awaited()
            model.assert_not_called()

    asyncio.run(check())


def test_only_main_deploys_the_replay_site_automatically():
    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf8"))
    assert config["git"]["deploymentEnabled"] == {"**": False, "main": True}
    assert config["buildCommand"].startswith("NEXT_PUBLIC_API_ORIGIN='' ")
    assert config["outputDirectory"] == "apps/web/out"
    headers = config["headers"][0]["headers"]
    policy = next(h["value"] for h in headers if h["key"] == "Content-Security-Policy")
    assert policy.split(";")[0] == "connect-src 'self'"


def test_git_pilot_requires_a_live_main_preview():
    config = json.loads((ROOT / "apps/web/vercel.json").read_text(encoding="utf8"))
    assert config["git"]["deploymentEnabled"] == {"**": False, "main": True}
    assert config["installCommand"].startswith("npm ci ")
    assert config["outputDirectory"] == "out"
    assert config["trailingSlash"] is True
    assert config["buildCommand"].split(" && ") == [
        'test "$VERCEL_ENV:$VERCEL_GIT_COMMIT_REF" = preview:main',
        'test -n "$NEXT_PUBLIC_API_ORIGIN"',
        "npm run build",
        "grep -Fq 'Ask live' out/index.html",
    ]


def test_pilot_build_limits_connections_to_one_extra_host():
    target = "https://api.example.org"
    config = pilot_configuration(target)
    assert config["git"]["deploymentEnabled"] is False
    headers = config["headers"][0]["headers"]
    csp = next(h["value"] for h in headers if h["key"] == "Content-Security-Policy")
    assert csp.split(";")[0] == f"connect-src 'self' {target}"
    assert "frame-ancestors 'none'" in csp
    for bad in [
        "http://api.example.org",
        "https://*.test",
        target + "/path",
        target + "; connect-src *",
        "https://user@host",
        target + ":99999",
    ]:
        with pytest.raises(ValueError):
            pilot_configuration(bad)


def test_preflight_rejects_an_unprotected_fixture_without_posting():
    def respond(request):
        assert request.method == "GET" and request.url.path == "/ready"
        return httpx.Response(
            200,
            json={"status": "ready"},
            headers={"Access-Control-Allow-Origin": ORIGIN, "X-Sourcebound-Access": "fixture"},
        )

    with (
        httpx.Client(
            transport=httpx.MockTransport(respond), base_url="https://api.example.org"
        ) as client,
        pytest.raises(ValueError, match="No ready private pilot"),
    ):
        probe(client, ORIGIN)


def test_index_pins_match_the_frozen_inputs_and_evaluation():
    pages = read_pages()
    dev = load_development()
    assert set(INDEXES) == set(MODELS)
    for model in MODELS:
        assert prepare(pages, Encoder(model)).revision == INDEXES[model]
        live = model != FIXTURE
        cfg = settings(live_encoder=model if live else PREFERRED)
        config = configuration(dev, cfg, live, False, None)
        query, scope = inputs(dev.cases[0], pages, config.encoder)
        assert config.encoder == scope.encoder == model
        assert config.corpus == scope.revision == query.expected_revision == INDEXES[model]
        other = FIXTURE if live else COMPARATOR
        with pytest.raises(ValidationError, match="Mismatched retrieval index"):
            type(config).model_validate({**config.model_dump(), "corpus": INDEXES[other]})


def grade(passage=0, quote=QUOTE):
    return {
        "parts": [
            {"topic": "dependency caching", "evidence": [{"passage": passage, "quote": quote}]}
        ]
    }


@pytest.mark.parametrize("text,number", [("elsewhere", 0), (QUOTE + QUOTE, 0), (QUOTE, 1)])
def test_model_cannot_invent_or_ambiguously_locate_a_span(text, number):
    with pytest.raises(ValueError):
        Assessment.model_validate(grade(number)).resolve(
            QUESTION, [SimpleNamespace(id="a" * 64, text=text)]
        )


def test_pilot_authorization_precedes_catalog_and_billing():
    async def check():
        db = AsyncMock()
        app = create_app(settings(), store=db)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="https://api.example.org"
            ) as client,
        ):
            body = {"question": QUESTION, "expected_revision": INDEXES[PREFERRED]}
            headers = {"Authorization": "Bearer " + TOKEN}
            for origin in [None, "https://other.example.org"]:
                extra = {"origin": origin} if origin else {}
                assert (
                    await client.post(ROUTE, headers={**headers, **extra}, json=body)
                ).status_code == 403
            client.headers["Origin"] = ORIGIN
            cors = await client.options(
                ROUTE,
                headers={
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "Authorization,Content-Type",
                },
            )
            assert cors.status_code == 200
            for auth in ["", "Basic credential", "Bearer wrong"]:
                res = await client.post(ROUTE, headers={"Authorization": auth}, json=body)
                assert res.status_code == 401 and res.headers["www-authenticate"] == "Bearer"
            db.catalog.assert_not_called()
            db.reserve.assert_not_called()
            for rev, encoder in [(INDEXES[FIXTURE], FIXTURE), (INDEXES[COMPARATOR], PREFERRED)]:
                db.catalog.return_value = Documents(revision=rev, documents=[]), encoder
                assert (await client.get("/ready")).status_code == 503
                assert (await client.post(ROUTE, headers=headers, json=body)).status_code == 503
            db.reserve.assert_not_called()

    asyncio.run(check())


@pytest.mark.parametrize("beta", [False, True])
def test_pilot_stream_uses_semantic_query_and_verified_unicode_citations(monkeypatch, caplog, beta):
    caplog.set_level(logging.INFO, logger="uvicorn.error.sourcebound")
    revision = INDEXES[PREFERRED]
    source = "dependencies"
    text = "A 🚀 example → Depends(factory, use_cache=False)"
    url = "https://fastapi.tiangolo.com/tutorial/dependencies/"
    sdk = MagicMock()
    sdk.__aenter__.return_value = sdk
    sdk.models.embed_content = AsyncMock(
        return_value=types.EmbedContentResponse(
            embeddings=[
                types.ContentEmbedding(
                    values=fixture(QUESTION),
                    statistics=types.ContentEmbeddingStatistics(token_count=8),
                )
            ]
        )
    )
    sdk.models.generate_content = AsyncMock(
        side_effect=[
            SimpleNamespace(
                usage_metadata=SimpleNamespace(total_token_count=91),
                text=json.dumps(
                    {"parts": [{"topic": "dependency caching", "evidence": [1]}]}
                    if beta
                    else grade()
                ),
            ),
            SimpleNamespace(
                usage_metadata=SimpleNamespace(total_token_count=11),
                text=json.dumps({"claims": [{"text": "Set use_cache=False.", "references": [0]}]}),
            ),
        ]
    )
    monkeypatch.setattr(Live, "google", lambda self: sdk)

    class Search:
        def __init__(self):
            self.cache = {}
            self.reserve = AsyncMock(return_value=True)

        async def catalog(self):
            return Documents(
                revision=revision,
                documents=[{"id": source, "title": "Dependencies", "chunks": 1, "url": url}],
            ), PREFERRED

        async def retrieve(self, scope, query, question, attempt, model):
            assert scope.pages == (source,)
            await Store.vector(self, scope, question, False, model)
            return [
                Passage(
                    id="a" * 64,
                    revision=revision,
                    source=source,
                    heading="Using Depends",
                    anchor="depends",
                    url=url,
                    text=text,
                    rank=1,
                    attempt=attempt,
                    dense_rank=1,
                    lexical_rank=1,
                    symbol_rank=1,
                    score=1.0,
                    matched=[],
                )
            ], "hybrid"

    async def check():
        db = Search()
        tester_id = uuid4()
        code = BETA_CODE if beta else TOKEN
        fingerprint = hashlib.sha256(BETA_CODE.encode()).hexdigest()
        db.tester = AsyncMock(side_effect=lambda value: tester_id if value == fingerprint else None)
        db.record = AsyncMock()
        db.feedback = AsyncMock(return_value=True)
        db.charge = AsyncMock(return_value=True)
        db.release = AsyncMock()
        db.admit = AsyncMock(return_value={"held_calls": 3, "held_tokens": 37500})
        db.saved_vector = MagicMock(return_value=None)
        db.check_holds = AsyncMock()
        app = create_app(settings(beta=beta, pilot_token=None if beta else TOKEN), store=db)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="https://api.example.org",
                headers={"Origin": ORIGIN},
            ) as client,
        ):
            if beta:
                # The API went live before the holds migration, so no question could work.
                db.check_holds.side_effect = UndefinedFunction
                missing = await client.get("/ready")
                assert missing.status_code == 503
                assert "x-sourcebound-feedback" not in missing.headers
                db.check_holds.side_effect = None
            ready = await client.get("/ready")
            assert ready.headers["x-sourcebound-access"] == "pilot"
            assert "X-Sourcebound-Access" in ready.headers["access-control-expose-headers"]
            body = {"document_ids": [source], "question": QUESTION, "expected_revision": revision}
            headers = {"Authorization": "Bearer " + code}
            if beta:
                assert ready.headers["x-sourcebound-feedback"] == "enabled"
                for invalid in [TOKEN, "c" * 43, ""]:
                    denied = await client.post(
                        ROUTE, json=body, headers={"Authorization": "Bearer " + invalid}
                    )
                    assert denied.status_code == 401
                db.charge.assert_not_awaited()
            else:
                assert "x-sourcebound-feedback" not in ready.headers
            response = await client.post(ROUTE, json=body, headers=headers)
            assert response.status_code == 200
            events = [
                json.loads(line[5:])
                for line in response.text.splitlines()
                if line.startswith("data:")
            ]
            assert events[-1]["outcome"] == "answered"
            assert events[0]["mode"] == "live"
            claim = events[-2]
            assert claim["provider"] == "gemini"
            ref = claim["citations"][0]
            assert text[ref["start"] : ref["end"]] == ref["quote"] == (text if beta else QUOTE)
            reserve = db.charge if beta else db.reserve
            assert reserve.await_count == 3 and not db.cache
            rid = response.headers["x-request-id"]
            vote = {"request_id": rid, "helpful": True, "supported": False}
            path = "/api/v1/feedback"
            if beta:
                db.reserve.assert_not_awaited()
                assert [c.args[:4] for c in reserve.await_args_list] == [
                    (tester_id, rid, attempt, (12, 60000)) for attempt in (1, 2, 3)
                ]
                db.admit.assert_awaited_once()
                db.release.assert_awaited_once_with(tester_id, rid)
                recorded = db.record.await_args.args
                assert recorded[:3] == (tester_id, rid, "answered")
                assert recorded[3] >= recorded[4] >= 0 and recorded[5] == 1
                assert QUESTION not in str(recorded) and code not in str(recorded)
                assert (await client.post(path, json=vote)).status_code == 401
                wrong = {**headers, "Origin": "https://wrong.example.org"}
                assert (await client.post(path, json=vote, headers=wrong)).status_code == 403
                for bad in [{"question": QUESTION}, {"helpful": "yes"}, {"request_id": "fake"}]:
                    assert (
                        await client.post(path, json={**vote, **bad}, headers=headers)
                    ).status_code == 422
                db.feedback.assert_not_awaited()
                assert (await client.post(path, json=vote, headers=headers)).status_code == 204
                assert db.feedback.await_args.args[0] == tester_id
                db.feedback.return_value = False
                assert (await client.post(path, json=vote, headers=headers)).status_code == 404
                assert reserve.await_count == 3
            else:
                db.record.assert_not_awaited()
                assert (await client.post(path, json=vote, headers=headers)).status_code == 404
            assert sdk.models.embed_content.await_args.kwargs["contents"] == Encoder(
                PREFERRED
            ).query(QUESTION)
            assert TOKEN not in response.text and "test-provider-key" not in response.text
            reserve.return_value = False
            stopped = await client.post(ROUTE, json=body, headers=headers)
            assert '"quota"' in stopped.text
            if beta:
                assert db.record.await_args.args[2] == "quota"
                db.tester.side_effect = lambda _: None
                assert (await client.post(ROUTE, json=body, headers=headers)).status_code == 401
                assert (await client.post(path, json=vote, headers=headers)).status_code == 401
                assert reserve.await_count == 4
            assert (
                sdk.models.embed_content.await_count == 1
                and sdk.models.generate_content.await_count == 2
            )
            grading, generation = sdk.models.generate_content.await_args_list
            if beta:
                assert json.loads(grading.kwargs["contents"])["passages"] == [[[1, text]]]
                assert json.loads(generation.kwargs["contents"])["references"][0]["quote"] == text
            assert grading.kwargs["config"].thinking_config is None
            config = generation.kwargs["config"]
            if beta:
                assert config.thinking_config.thinking_level == types.ThinkingLevel.MINIMAL
            else:
                assert config.thinking_config is None
            assert config.max_output_tokens == 3072 and config.automatic_function_calling.disable
            assert config.response_mime_type == "application/json"

    asyncio.run(check())
    assert QUESTION not in caplog.text and TOKEN not in caplog.text and BETA_CODE not in caplog.text
    logged = [
        json.loads(item.message)
        for item in caplog.records
        if item.name == "uvicorn.error.sourcebound"
    ]
    # The beta writes answers with the fast model. Shared-code pilots keep the original one.
    writer = "gemini-3.5-flash-lite" if beta else "gemini-helium"
    assert logged[0]["models"] == [PREFERRED, "gemini-3.5-flash-lite", writer]
    assert logged[0]["usage"]["tokens"] == 110
    summary = summarize([json.dumps(logged[0])])
    assert "1.generate" in summary and logged[0]["request_id"] not in summary


def test_release_note_lists_what_to_apply_and_stays_out_of_git(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pilot, "NOTES", tmp_path)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    origins = "https://api.example.org", "https://preview.example.org"
    record = pilot.note(head, *origins)
    assert record["index"] == INDEXES[PREFERRED] and "previous" not in record
    path = next(tmp_path.iterdir())
    old = json.loads(path.read_text(encoding="utf8"))
    newest = max(old["migrations"])
    del old["migrations"][newest]
    path.write_text(json.dumps(old), encoding="utf8")
    assert pilot.note(head, *origins, previous=path)["apply_first"] == [newest]
    assert newest in capsys.readouterr().out
    for commit, api in ((head[:7], origins[0]), (head, "https://api.example.org/path")):
        with pytest.raises(ValueError):
            pilot.note(commit, api, origins[1])


@pytest.mark.parametrize("new", [{}, {"2.sql": "edited"}, {"2.sql": "b", "1.sql": "a"}])
def test_an_applied_migration_can_never_change(new):
    with pytest.raises(ValueError, match="migration"):
        pilot.to_apply({"2.sql": "b"}, new)
    assert pilot.to_apply({"2.sql": "b"}, {"2.sql": "b", "3.sql": "c"}) == ["3.sql"]
