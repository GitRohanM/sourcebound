"""Exercise the operator checks without an invitation, network or provider billing."""

import json
from copy import deepcopy

import httpx
import pytest

from apps.api.database import Scope
from ingestion.corpus import ROOT
from retrieval.encoders import PREFERRED
from retrieval.indexes import INDEXES
from scripts import validate_beta as beta

WEB = "https://preview.example.org"
API = "https://api.example.org"
CODE = "t" * 43
REV = INDEXES[PREFERRED]
SAMPLE = json.loads((ROOT / "fixtures/walkthrough.json").read_text(encoding="utf8"))
PAGES = ("server-sent-events", "handling-errors")


@pytest.fixture(scope="module")
def pinned():
    return beta.pinned_passages(Scope(REV, PAGES, PREFERRED))


def reply(case):
    events = deepcopy(SAMPLE[case])
    # The private beta does not enable the fixture's corrective retry.
    if case == "streaming":
        events = events[:3] + events[-2:]
    for seq, event in enumerate(events, 1):
        event.update(revision=REV, attempt=1, seq=seq)
        if event["type"] == "status":
            event["mode"] = "live"
        if event["type"] == "claim":
            event["provider"] = "gemini"
        for row in event.get("passages", []):
            row.update(revision=REV, attempt=1)
    return events


def stream(events):
    return ": ping\r\n\r\n" + "".join(f"data: {json.dumps(e)}\r\n\r\n" for e in events)


@pytest.mark.parametrize("problem", ["timeout", "transport", "malformed"])
def test_failures_record_only_safe_diagnostics(problem, pinned, monkeypatch, tmp_path):
    monkeypatch.setattr(beta, "REPORTS", tmp_path)
    monkeypatch.setattr(beta, "pinned_passages", lambda scope: pinned)
    calls = []

    def respond(req):
        calls.append(req.url.path)
        if problem == "transport":
            raise httpx.ReadTimeout(f"private detail {CODE}")
        events = reply("both")[:5]
        first = events[0]
        events.append(
            {
                "version": 1,
                "request_id": first["request_id"],
                "revision": REV,
                "seq": 6,
                "attempt": 1,
                "type": "error",
                "code": "timeout" if problem == "timeout" else CODE,
                "incomplete": False,
            }
        )
        return httpx.Response(
            200,
            headers={
                "Access-Control-Allow-Origin": WEB,
                "X-Request-ID": first["request_id"],
                "Content-Type": "text/event-stream",
            },
            text=stream(events),
        )

    with (
        httpx.Client(base_url=API, transport=httpx.MockTransport(respond)) as client,
        pytest.raises(beta.CheckFailed) as failure,
    ):
        beta.live_check(client, WEB, REV, "both", CODE)
    assert calls == [beta.STREAM]
    [report] = tmp_path.glob("*.json")
    raw = report.read_text(encoding="utf8")
    assert CODE not in raw + str(failure.value) and SAMPLE["question"] not in raw
    result = json.loads(raw)
    assert (
        result["outcome"]
        == {"timeout": "timeout", "transport": "transport_error", "malformed": "validation_failed"}[
            problem
        ]
    )
    assert result["stage"] == ("generate" if problem == "timeout" else None)


@pytest.mark.parametrize("case,expected", [("both", "answered"), ("streaming", "abstained")])
def test_one_bounded_request_and_private_report(case, expected, pinned, monkeypatch, tmp_path):
    events = reply(case)
    monkeypatch.setattr(beta, "pinned_passages", lambda scope: pinned)
    monkeypatch.setattr(beta, "REPORTS", tmp_path)
    calls = []

    def respond(req):
        calls.append(req.url.path)
        assert req.headers["authorization"] == f"Bearer {CODE}"
        assert req.headers["origin"] == WEB
        assert json.loads(req.content) == {
            "question": SAMPLE["question"],
            "expected_revision": REV,
            "document_ids": list(PAGES if case == "both" else PAGES[:1]),
        }
        return httpx.Response(
            200,
            headers={
                "X-Request-ID": events[0]["request_id"],
                "Content-Type": "text/event-stream",
                "Access-Control-Allow-Origin": WEB,
            },
            text=stream(events),
        )

    with httpx.Client(base_url=API, transport=httpx.MockTransport(respond)) as client:
        result = beta.ask_once(client, WEB, REV, case, CODE)
    assert calls == [beta.STREAM]
    assert result["outcome"] == expected
    assert result["citations"] == (2 if case == "both" else 0)
    raw = beta.save_report(result).read_text(encoding="utf8")
    assert set(json.loads(raw)) == {
        "checked_at",
        "revision",
        "case",
        "outcome",
        "claims",
        "citations",
        "elapsed_ms",
    }
    assert all(
        value not in raw for value in (CODE, WEB, events[0]["request_id"], SAMPLE["question"])
    )


@pytest.mark.parametrize(
    "problem",
    [
        "scope",
        "forged",
        "quote",
        "missing",
        "provider",
        "sequence",
        "truncated",
        "duplicate",
        "redirect",
        "leak",
        "quota",
    ],
)
def test_check_rejects_untrusted_streams(problem, pinned):
    case = "streaming" if problem == "leak" else "both"
    events = reply(case)
    rows = events[3]["passages"]
    match problem:
        case "scope":
            rows[0]["source"] = "other"
        case "forged":
            # The cited span is still exact but the surrounding passage is fabricated.
            rows[0]["text"] += "fabricated"
        case "quote":
            events[5]["citations"][0]["start"] += 1
        case "missing":
            events[6]["text"] = "Missing identifier."
        case "provider":
            events[5]["provider"] = "groq"
        case "sequence":
            events[1]["seq"] += 1
        case "truncated":
            events.pop()
        case "duplicate":
            events.append(events[-1])
        case "redirect":
            rows[0]["url"] = "https://fastapi.tiangolo.com/tutorial/other/"
        case "leak":
            events[-1]["message"] = "Handle RequestValidationError"
        case "quota":
            events[-1].pop("outcome")
            events[-1].pop("message")
            events[-1].update(type="error", code="quota", incomplete=True)
    scope = Scope(REV, PAGES if case == "both" else PAGES[:1], PREFERRED)
    with pytest.raises((beta.CheckFailed, ValueError)):
        beta.audit(
            beta.frames(httpx.Response(200, text=stream(events))),
            events[0]["request_id"],
            scope,
            pinned,
            case,
        )


@pytest.mark.parametrize(
    "problem", [None, "feedback", "cors", "open", "origin", "catalog", "allowance", "get_cors"]
)
def test_preflight_never_asks_or_votes(problem):
    manifest = json.loads((ROOT / "fixtures/manifest.json").read_text(encoding="utf8"))
    docs = [
        {key: doc[key] for key in ("id", "url", "title", "chunks")} for doc in manifest["documents"]
    ]
    if problem == "catalog":
        docs[0]["url"] = "https://example.org/"
    posts = []

    def respond(req):
        assert "authorization" not in req.headers
        headers = {"Access-Control-Allow-Origin": WEB}
        if req.url.path == "/ready":
            headers.update(
                {
                    "X-Sourcebound-Access": "pilot",
                    "X-Sourcebound-Feedback": "disabled" if problem == "feedback" else "enabled",
                    "Access-Control-Expose-Headers": "X-Sourcebound-Access,X-Request-ID,X-Sourcebound-Feedback",
                }
            )
            return httpx.Response(200, headers=headers, json={"status": "ready"})
        if req.url.path == "/api/v1/documents":
            return httpx.Response(200, headers=headers, json={"revision": REV, "documents": docs})
        if req.method == "OPTIONS":
            headers.update(
                {
                    "Access-Control-Allow-Methods": "GET,POST",
                    "Access-Control-Allow-Headers": "authorization,content-type",
                }
            )
            if problem == "cors" and req.url.path.endswith("feedback"):
                headers.pop("Access-Control-Allow-Headers")
            if req.url.path.endswith("allowance"):
                assert req.headers["access-control-request-method"] == "GET"
                assert req.headers["access-control-request-headers"] == "authorization"
                if problem == "get_cors":
                    headers["Access-Control-Allow-Methods"] = "POST"
            return httpx.Response(200, headers=headers)
        if req.url.path == "/api/v1/allowance":
            assert req.method == "GET" and not req.content
            if req.headers["origin"] != WEB:
                return httpx.Response(403)
            return httpx.Response(200 if problem == "allowance" else 401, headers=headers)
        assert req.url.path == "/api/v1/feedback" and json.loads(req.content) == {}
        posts.append(req.headers["origin"])
        if req.headers["origin"] != WEB:
            return httpx.Response(403, headers=headers if problem == "origin" else {})
        return httpx.Response(422 if problem == "open" else 401, headers=headers)

    with httpx.Client(base_url=API, transport=httpx.MockTransport(respond)) as client:
        if problem:
            with pytest.raises((ValueError, beta.CheckFailed)):
                beta.preflight(client, WEB, check_allowance=True)
        else:
            assert beta.preflight(client, WEB, check_allowance=True) == REV
            assert posts == [WEB, "https://untrusted.invalid"]
