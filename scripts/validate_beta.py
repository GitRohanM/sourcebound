"""Check a private beta deployment. Only --live sends one question, never a rating."""

import argparse
import getpass
import json
import re
import sys
from datetime import UTC, datetime, timedelta
from time import monotonic

import httpx
from pydantic import TypeAdapter

from apps.api.contracts import Allowance, Claim, Done, Error, Event, Retrieval, Status
from apps.api.database import Scope
from apps.api.evidence import check_scope, validate_span
from evals.frozen import read_pages
from ingestion.corpus import MANIFEST, ROOT
from ingestion.store import prepare
from retrieval.encoders import FIXTURE, Encoder
from retrieval.indexes import INDEXES
from scripts.pilot import origin, probe
from scripts.release import fingerprint

CASES = {"both": "dev-06", "streaming": "dev-07"}
STREAM = "/api/v1/query/stream"
EVENT = TypeAdapter(Event)
REPORTS = ROOT / "data/beta/checks"


class CheckFailed(Exception):
    """Only fixed, non-sensitive messages may be shown to an operator."""

    def __init__(self, message, *, outcome="validation_failed", stage=None):
        super().__init__(message)
        self.outcome = outcome
        self.stage = stage


def preflight(client, web, *, check_allowance=False):
    revision = probe(client, web, beta=True, check_allowance=check_allowance)
    # Authorization runs before body validation. Never send a vote or a question here.
    for site, expected in ((web, 401), ("https://untrusted.invalid", 403)):
        response = client.post(
            "/api/v1/feedback",
            headers={"Origin": site},
            json={},
        )
        allowed = response.headers.get("access-control-allow-origin")
        if response.status_code != expected or allowed != (web if site == web else None):
            raise CheckFailed("Unexpected invitation or origin policy")
        if not check_allowance:
            continue
        balance = client.get("/api/v1/allowance", headers={"Origin": site})
        if balance.status_code != expected or balance.headers.get(
            "access-control-allow-origin"
        ) != (web if site == web else None):
            raise CheckFailed("Unexpected allowance access policy")
    return revision


def pinned_passages(scope):
    pages = read_pages()
    if prepare(pages, Encoder(scope.encoder)).revision != scope.revision:
        raise CheckFailed("The deployed index differs from the local snapshot")
    return {
        p.id: (p.source, p.heading, p.anchor, page.url, p.body)
        for page in pages
        if page.source in scope.pages
        for p in page.passages
    }


def frames(response):
    # This API emits one JSON data line per frame, plus optional SSE keepalive comments.
    data = None
    for line in response.iter_lines():
        if line.startswith(":"):
            continue
        if line == "":
            if data is not None:
                yield EVENT.validate_json(data)
                data = None
        elif line.startswith("data:") and data is None and len(line) <= 1_000_000:
            data = line[5:]
        else:
            raise CheckFailed("Unexpected event stream frame")
    if data is not None:
        raise CheckFailed("Truncated event stream")


def audit(events, request_id, scope, pinned, case, evidence=None):
    stages = []
    rows = None
    claims = []
    citations = {}
    terminal = None
    for seq, event in enumerate(events, 1):
        if (
            terminal is not None
            or event.seq != seq
            or event.request_id != request_id
            or event.revision != scope.revision
            or event.attempt != 1
            or seq > 16
        ):
            raise CheckFailed("Unrelated, repeated or out-of-order event")
        if isinstance(event, Status):
            stages.append(event.stage)
            if (
                event.mode != "live"
                or (event.stage == "generate") != (rows is not None)
                or stages != ["prepare", "retrieve", "grade", "generate"][: len(stages)]
            ):
                raise CheckFailed("Unexpected model stage")
        elif isinstance(event, Retrieval):
            if (
                rows is not None
                or stages != ["prepare", "retrieve", "grade"]
                or sorted(event.document_ids) != sorted(scope.pages)
                or event.search != "hybrid"
            ):
                raise CheckFailed("Unexpected retrieval scope or search method")
            rows = event.passages
            check_scope(scope, rows)
            for p in rows:
                if p.attempt != 1 or pinned.get(p.id) != (
                    p.source,
                    p.heading,
                    p.anchor,
                    p.url,
                    p.text,
                ):
                    raise CheckFailed("Passage differs from the pinned documentation")
        elif isinstance(event, Claim):
            if (
                not rows
                or stages[-1] != "generate"
                or event.provider != "gemini"
                or len(claims) >= 8
            ):
                raise CheckFailed("Claim without verified Gemini evidence")
            for ref in event.citations:
                validate_span(ref, rows, scope)
                if citations.setdefault(ref.id, ref) != ref:
                    raise CheckFailed("Citation ID reused for different evidence")
            claims.append(event)
        elif isinstance(event, Error):
            stage = stages[-1] if stages else None
            raise CheckFailed(
                f"Workflow stopped during {stage or 'startup'} ({event.code}). No retry.",
                outcome=event.code,
                stage=stage,
            )
        elif isinstance(event, Done):
            terminal = event
    if terminal is None or rows is None:
        raise CheckFailed("Incomplete stream")
    if case == "both":
        if terminal.outcome != "answered" or not claims:
            raise CheckFailed("No complete two-page answer")
        for page, term in (
            ("server-sent-events", "EventSourceResponse"),
            ("handling-errors", "RequestValidationError"),
        ):
            if not any(
                term in claim.text and term in ref.quote and pinned[ref.passage_id][0] == page
                for claim in claims
                for ref in claim.citations
            ):
                raise CheckFailed(f"Missing claim and matching quote for {term}")
    elif (
        terminal.outcome != "abstained"
        or claims
        or stages[-1] == "generate"
        or not terminal.message.strip()
        or "requestvalidationerror" in terminal.message.casefold()
    ):
        raise CheckFailed("Narrowed scope did not safely decline the missing fact")
    if evidence is not None:
        # Only show text after validating the complete stream. Keep it out of saved records.
        for claim in claims:
            evidence.append("Claim · " + ascii(claim.text))
            for ref in claim.citations:
                source, _, anchor, _, _ = pinned[ref.passage_id]
                evidence.append(f"  {source}#{anchor} · " + ascii(ref.quote))
        if not claims:
            evidence.append("Refusal · " + ascii(terminal.message))
    return {"outcome": terminal.outcome, "claims": len(claims), "citations": len(citations)}


def require_allowance(client, web, code):
    """Fail closed before a scoped live CLI check. The API still enforces each reservation."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", code):
        raise CheckFailed("Expected an individual invitation")
    try:
        response = client.get(
            "/api/v1/allowance",
            headers={"Origin": web, "Authorization": "Bearer " + code},
            follow_redirects=False,
        )
        if (
            response.status_code != 200
            or response.headers.get("access-control-allow-origin") != web
            or not {"private", "no-store"}
            <= {p.strip().lower() for p in response.headers.get("cache-control", "").split(",")}
        ):
            raise CheckFailed("Private allowance unavailable. No question sent.")
        allowance = Allowance.model_validate_json(response.content)
        reset = datetime.fromisoformat(allowance.resets_at)
    except (ValueError, httpx.HTTPError):
        raise CheckFailed("Could not verify the allowance. No question sent.") from None
    if (
        reset.date() != datetime.now(UTC).date() + timedelta(days=1)
        or allowance.shared_exhausted
        or allowance.calls_remaining != 3
        or allowance.tokens_remaining != 37_500
    ):
        raise CheckFailed("A full operator allowance is unavailable. No question sent.")


def _ask_once(client, web, revision, case, code, evidence=None):
    sample = next(c for c in MANIFEST["cases"] if c["id"] == CASES[case])
    model = next(name for name, rev in INDEXES.items() if rev == revision)
    scope = Scope(revision, tuple(sample["scope"]), model)
    pinned = pinned_passages(scope)
    body = {
        "question": sample["question"],
        "document_ids": list(scope.pages),
        "expected_revision": revision,
    }
    headers = {"Origin": web, "Authorization": "Bearer " + code, "Accept": "text/event-stream"}
    start = monotonic()
    with client.stream(
        "POST", STREAM, headers=headers, json=body, follow_redirects=False
    ) as response:
        if response.status_code != 200:
            raise CheckFailed(f"Question rejected (HTTP {response.status_code}). No retry.")
        if (
            response.headers.get("access-control-allow-origin") != web
            or response.headers.get("content-type", "").split(";")[0] != "text/event-stream"
        ):
            raise CheckFailed("Invalid live stream response")
        result = audit(
            frames(response), response.headers.get("x-request-id"), scope, pinned, case, evidence
        )
    return {
        "case": case,
        "revision": revision,
        "elapsed_ms": round((monotonic() - start) * 1000),
        **result,
    }


def deployment_key(commit, api, web):
    # The operator verifies the deployed commit. The index revision alone spans many releases.
    if not re.fullmatch("[a-f0-9]{40}", commit):
        raise ValueError("Expected a full Git commit")
    return fingerprint([commit, api, web])


def check_pair(deployment):
    """Inspect only the latest local record per scope for this deployment. Never open a client."""
    latest = {}
    for path in sorted((REPORTS / deployment).glob("*.json")):
        try:
            row = json.loads(path.read_bytes())
            case = row["case"]
            stamp = datetime.fromisoformat(row["checked_at"])
            if (
                case not in CASES
                or row["deployment"] != deployment
                or stamp.tzinfo != UTC
                or stamp > datetime.now(UTC)
                or not re.fullmatch(
                    stamp.strftime("%Y%m%dT%H%M%S%fZ") + r"(?:_\d{4})?\.json", path.name
                )
            ):
                raise ValueError
        except (OSError, KeyError, ValueError, TypeError):
            raise CheckFailed("Invalid local record. Review the deployment checks.") from None
        latest[case] = row
    if missing := CASES.keys() - latest.keys():
        raise CheckFailed("Missing scoped evidence for " + ", ".join(sorted(missing)))
    both, narrow = latest["both"], latest["streaming"]
    allowed = {v for k, v in INDEXES.items() if k != FIXTURE}
    if (
        not isinstance(both.get("revision"), str)
        or both["revision"] not in allowed
        or both["revision"] != narrow.get("revision")
    ):
        raise CheckFailed("Scoped checks require the same live index.")
    for row in latest.values():
        if not all(
            type(row.get(k)) is int and row[k] >= 0 for k in ("claims", "citations", "elapsed_ms")
        ):
            raise CheckFailed(
                "Latest scoped check failed or is incomplete. Review it before inviting testers."
            )
    if (
        both.get("outcome") != "answered"
        or not 1 <= both["claims"] <= 8
        or both["citations"] < 2
        or narrow.get("outcome") != "abstained"
        or narrow["claims"]
        or narrow["citations"]
    ):
        raise CheckFailed("Expected a cited answer and a safe refusal.")
    return (
        f"Both pages · {both['citations']} citations · {both['elapsed_ms']} ms\n"
        f"Streaming only · abstained · {narrow['elapsed_ms']} ms\n"
        "Both automated checks passed. Verify the deployed commit and inspect both quotes manually."
    )


def save_report(result, *, deployment=None):
    folder = REPORTS / deployment if deployment else REPORTS
    folder.mkdir(parents=True, exist_ok=True)
    if deployment:
        result = {**result, "deployment": deployment}
    now = datetime.now(UTC)
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    # Windows can return the same wall-clock time twice. Preserve order without replacing a report.
    for sequence in range(10_000):
        suffix = f"_{sequence:04d}" if sequence else ""
        path = folder / f"{stamp}{suffix}.json"
        try:
            output = path.open("x", encoding="utf8")
        except FileExistsError:
            continue
        with output:
            json.dump({"checked_at": now.isoformat(), **result}, output, indent=2)
        return path
    raise OSError("Too many reports for the same timestamp")


def live_check(client, web, revision, case, code, *, deployment=None, evidence=None):
    require_allowance(client, web, code)
    start = monotonic()
    try:
        result = _ask_once(client, web, revision, case, code, evidence)
    except (CheckFailed, ValueError, httpx.HTTPError) as exc:
        # Never serialize provider messages, URLs, validation inputs or HTTP bodies.
        failure = (
            exc
            if isinstance(exc, CheckFailed)
            else CheckFailed(
                "Transport or evidence validation failed. No retry.",
                outcome="transport_error"
                if isinstance(exc, httpx.HTTPError)
                else "validation_failed",
            )
        )
        path = save_report(
            {
                "case": case,
                "revision": revision,
                "outcome": failure.outcome,
                "stage": failure.stage,
                "elapsed_ms": round((monotonic() - start) * 1000),
            },
            deployment=deployment,
        )
        raise CheckFailed(f"{failure} Check record: {path}") from None
    return save_report(result, deployment=deployment)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-origin", type=origin, required=True)
    parser.add_argument("--web-origin", type=origin, required=True)
    parser.add_argument(
        "--check-allowance",
        action="store_true",
        help="Check Launch 5 allowance access without a code",
    )
    parser.add_argument(
        "--release-commit", help="Full commit verified on the deployed API and preview"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", choices=CASES, help="Send one live question with no retries")
    mode.add_argument("--summary", action="store_true", help="Check paired evidence offline")
    parser.add_argument(
        "--inspect",
        action="store_true",
        help="Display validated evidence in the private terminal only",
    )
    args = parser.parse_args()
    if args.summary and (not args.release_commit or args.check_allowance):
        parser.error("Offline summary requires --release-commit and cannot check allowance")
    if args.release_commit and not (args.live or args.summary):
        parser.error("Use --release-commit with --live or --summary")
    deployment = None
    if args.release_commit is not None:
        try:
            deployment = deployment_key(args.release_commit, args.api_origin, args.web_origin)
        except ValueError:
            parser.error("Use the full 40-character deployment commit")
    if args.live and not sys.stdin.isatty():
        parser.error("Run live checks in a private interactive terminal")
    if args.inspect and (not args.live or not sys.stdout.isatty()):
        parser.error("Inspect a live result only in a private interactive terminal")
    try:
        if args.summary:
            print(check_pair(deployment))
            return
        with httpx.Client(base_url=args.api_origin, timeout=90, trust_env=False) as client:
            revision = preflight(
                client, args.web_origin, check_allowance=args.check_allowance or bool(deployment)
            )
            print("Beta access, pinned catalog and browser permissions passed.")
            if args.live:
                print("One question can use today's entire invitation allowance.")
                code = getpass.getpass("Individual beta code: ").strip()
                evidence = [] if args.inspect else None
                path = live_check(
                    client,
                    args.web_origin,
                    revision,
                    args.live,
                    code,
                    deployment=deployment,
                    evidence=evidence,
                )
                print(f"Live evidence check passed. {path}")
                if evidence:
                    print("\n".join(evidence))
    except CheckFailed as exc:
        parser.exit(1, f"{exc}\n")
    except (httpx.HTTPError, ValueError, OSError, EOFError):
        parser.exit(
            1, "Check failed. Verify the deployment, stream and local files before retrying.\n"
        )


if __name__ == "__main__":
    main()
