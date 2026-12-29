"""Exercise the operator checks without an invitation, network or provider billing."""

import json
import sys
from copy import deepcopy
from datetime import UTC, datetime, timedelta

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


@pytest.mark.parametrize(
    "problem",
    [
        "ok",
        "shared",
        "calls",
        "tokens",
        "expired",
        "future",
        "excess",
        "401",
        "cache",
        "origin",
        "broken",
        "transport",
    ],
)
def test_live_cli_requires_a_private_full_balance_before_one_attempt(problem, monkeypatch, capsys):
    requests = []
    attempts = []
    real_client = httpx.Client

    def handle(request):
        requests.append(request.method)
        assert request.url.path == "/api/v1/allowance"
        assert request.headers["authorization"] == f"Bearer {CODE}"
        assert request.headers["origin"] == WEB
        if problem == "transport":
            raise httpx.ReadTimeout("sensitive " + CODE)
        return httpx.Response(
            401 if problem == "401" else 200,
            headers={
                "Access-Control-Allow-Origin": API if problem == "origin" else WEB,
                "Cache-Control": "public" if problem == "cache" else "private, no-store",
            },
            json={}
            if problem == "broken"
            else {
                "calls_remaining": {"calls": 2, "excess": 4}.get(problem, 3),
                "tokens_remaining": 37499 if problem == "tokens" else 37500,
                "shared_exhausted": problem == "shared",
                "resets_at": (
                    datetime.now(UTC) + timedelta(days={"expired": 0, "future": 2}.get(problem, 1))
                ).strftime("%Y-%m-%dT00:00:00Z"),
            },
        )

    monkeypatch.setattr(
        beta.httpx, "Client", lambda **kw: real_client(**kw, transport=httpx.MockTransport(handle))
    )
    monkeypatch.setattr(beta, "preflight", lambda *args, **kw: REV)
    monkeypatch.setattr(beta.getpass, "getpass", lambda _: CODE)
    monkeypatch.setattr(beta, "_ask_once", lambda *args: attempts.append(args[3]))
    monkeypatch.setattr(beta, "save_report", lambda *args, **kw: "test report")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "validate_beta",
            "--api-origin",
            API,
            "--web-origin",
            WEB,
            "--release-commit",
            "a" * 40,
            "--live",
            "both",
        ],
    )
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    if problem == "ok":
        beta.main()
        assert attempts == ["both"]
    else:
        with pytest.raises(SystemExit):
            beta.main()
        assert not attempts
    assert requests == ["GET"]
    out = capsys.readouterr()
    assert CODE not in out.err + out.out


def test_pair_summary_is_offline_and_only_counts_the_latest_matching_checks(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(beta, "REPORTS", tmp_path)
    monkeypatch.setattr(beta.httpx, "Client", lambda **kw: pytest.fail("Unexpected HTTP client"))
    commit = "a" * 40
    key = beta.deployment_key(commit, API, WEB)
    both = {
        "case": "both",
        "revision": REV,
        "outcome": "answered",
        "claims": 2,
        "citations": 2,
        "elapsed_ms": 40,
    }
    narrow = {**both, "case": "streaming", "outcome": "abstained", "claims": 0, "citations": 0}
    beta.save_report(both, deployment=key)
    beta.save_report(narrow)
    for args in [
        (commit, API, "https://other.example.org"),
        ("b" * 40, API, WEB),
        (commit, WEB, API),
    ]:
        beta.save_report(narrow, deployment=beta.deployment_key(*args))
    with pytest.raises(beta.CheckFailed, match="streaming"):
        beta.check_pair(key)
    saved = beta.save_report(narrow, deployment=key).read_text()
    assert not any(value in saved for value in (API, WEB, CODE, SAMPLE["question"]))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "validate_beta",
            "--summary",
            "--release-commit",
            commit,
            "--api-origin",
            API,
            "--web-origin",
            WEB,
        ],
    )
    beta.main()
    output = capsys.readouterr().out
    assert "2 citations" in output and "abstained" in output and "manually" in output
    for bad in [
        {
            **narrow,
            "revision": INDEXES["gemini-embedding-001"]
            if PREFERRED != "gemini-embedding-001"
            else INDEXES["gemini-embedding-2"],
        },
        {**narrow, "claims": 1},
        {**narrow, "citations": True},
        {
            "case": "streaming",
            "revision": REV,
            "outcome": "timeout",
            "stage": "grade",
            "elapsed_ms": 33,
        },
    ]:
        beta.save_report(bad, deployment=key)
        with pytest.raises(beta.CheckFailed):
            beta.check_pair(key)
    beta.save_report(narrow, deployment=key)
    beta.save_report({**both, "citations": 1}, deployment=key)
    with pytest.raises(beta.CheckFailed, match="cited answer"):
        beta.check_pair(key)
    (tmp_path / key / "broken.json").write_text("private input")
    with pytest.raises(beta.CheckFailed, match="Invalid local record"):
        beta.check_pair(key)
    with pytest.raises(ValueError):
        beta.deployment_key("main", API, WEB)


@pytest.mark.parametrize("problem", ["timeout", "transport", "malformed"])
def test_failures_record_only_safe_diagnostics(problem, pinned, monkeypatch, tmp_path):
    monkeypatch.setattr(beta, "require_allowance", lambda *_: None)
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


def test_release_checks_save_success_and_failure_in_the_same_group(monkeypatch, tmp_path):
    monkeypatch.setattr(beta, "REPORTS", tmp_path)
    fixed = datetime.now(UTC)

    class FrozenClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed

    monkeypatch.setattr(beta, "datetime", FrozenClock)
    key = beta.deployment_key("f" * 40, API, WEB)
    results = [
        {
            "case": "both",
            "revision": REV,
            "outcome": "answered",
            "claims": 2,
            "citations": 2,
            "elapsed_ms": 23,
        },
        {
            "case": "streaming",
            "revision": REV,
            "outcome": "abstained",
            "claims": 0,
            "citations": 0,
            "elapsed_ms": 10,
        },
    ]

    def simulated(*_args):
        if results:
            return results.pop(0)
        raise httpx.ReadTimeout("private error")

    monkeypatch.setattr(beta, "require_allowance", lambda *_: None)
    monkeypatch.setattr(beta, "_ask_once", simulated)
    for case in ("both", "streaming"):
        path = beta.live_check(None, WEB, REV, case, CODE, deployment=key)
        assert path.parent == tmp_path / key
    assert "Both automated checks passed" in beta.check_pair(key)
    with pytest.raises(beta.CheckFailed):
        beta.live_check(None, WEB, REV, "both", CODE, deployment=key)
    with pytest.raises(beta.CheckFailed, match="failed"):
        beta.check_pair(key)
    assert [p.stem[-5:] for p in sorted((tmp_path / key).glob("*.json"))][1:] == ["_0001", "_0002"]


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
        if req.url.path == "/api/v1/allowance":
            assert req.method == "GET"
            return httpx.Response(
                200,
                headers={"Access-Control-Allow-Origin": WEB, "Cache-Control": "private, no-store"},
                json={
                    "calls_remaining": 3,
                    "tokens_remaining": 37500,
                    "shared_exhausted": False,
                    "resets_at": (datetime.now(UTC) + timedelta(days=1)).strftime(
                        "%Y-%m-%dT00:00:00Z"
                    ),
                },
            )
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

    evidence = []
    with httpx.Client(base_url=API, transport=httpx.MockTransport(respond)) as client:
        path = beta.live_check(client, WEB, REV, case, CODE, evidence=evidence)
    assert evidence and CODE not in str(evidence)
    if case == "both":
        assert "EventSourceResponse" in str(evidence) and "RequestValidationError" in str(evidence)
        assert any("handling-errors#" in item for item in evidence)
    else:
        assert len(evidence) == 1 and evidence[0].startswith("Refusal")
    assert calls == ["/api/v1/allowance", beta.STREAM]
    raw = path.read_text(encoding="utf8")
    result = json.loads(raw)
    assert result["outcome"] == expected
    assert result["citations"] == (2 if case == "both" else 0)
    assert set(result) == {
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
    captured = []
    with pytest.raises((beta.CheckFailed, ValueError)):
        beta.audit(
            beta.frames(httpx.Response(200, text=stream(events))),
            events[0]["request_id"],
            scope,
            pinned,
            case,
            captured,
        )
    assert not captured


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
