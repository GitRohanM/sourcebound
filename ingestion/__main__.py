"""Local source rendering, offline estimation, pilot, publication and search."""

import argparse
import json
import os
import subprocess
import sys

from retrieval.encoders import COMPARATOR, FIXTURE, MODELS, PREFERRED, Encoder

from .corpus import COMMIT, MANIFEST, ROOT, check_evidence, load_pages
from .pilot import check_literals, run_pilot
from .store import active, connect, prepare, publish, search

CHECKOUT = ROOT / "data/pinned"
REPORT = ROOT / "data/phase1.json"


def render():
    if not CHECKOUT.exists():
        CHECKOUT.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=CHECKOUT, check=True)
    if not (CHECKOUT / ".git").exists():
        raise ValueError("Expected a dedicated Git checkout at data/pinned")
    git = ["git", "-C", str(CHECKOUT)]
    if subprocess.run(
        [*git, "rev-parse", "-q", "--verify", "HEAD"], capture_output=True, check=False
    ).returncode:
        subprocess.run(
            [*git, "fetch", "--depth=1", "https://github.com/fastapi/fastapi.git", COMMIT],
            check=True,
        )
        subprocess.run(
            [*git, "-c", "core.autocrlf=false", "checkout", "--detach", COMMIT], check=True
        )
    if subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip() != COMMIT:
        raise ValueError("Unexpected upstream checkout")
    subprocess.run([*git, "diff", "--quiet", "HEAD"], check=True)
    subprocess.run(
        [
            "uv",
            "run",
            "--locked",
            "--no-dev",
            "--group",
            "docs",
            "--python",
            "3.12",
            "python",
            str(ROOT / "scripts/render_docs.py"),
        ],
        cwd=CHECKOUT,
        env={**os.environ, "PYTHONUTF8": "1"},
        check=True,
    )
    print(f"Verified {len(load_pages(CHECKOUT))} smoke pages at {COMMIT}")


def dump(data):
    return json.dumps(data, indent=2, ensure_ascii=False)


def manifest(pages):
    return [
        {
            "source": p.source,
            "title": p.title,
            "url": p.url,
            "hash": p.content_hash,
            "passage_count": len(p.passages),
        }
        for p in pages
    ]


def pilot(db, args):
    previous = active(db)
    models = [PREFERRED, COMPARATOR] if args.compare else [args.encoder]
    if args.compare and args.encoder != FIXTURE:
        raise ValueError("Use --compare or --encoder, not both")
    report = {
        "commit": COMMIT,
        "mode": "fixture" if models == [FIXTURE] else "live",
        "sql_checks": check_literals(db),
        "runs": [],
        "published": None,
    }
    if models == [FIXTURE]:
        report["comparison"] = "Unavailable. Calibrated word-hash fixture only."
    elif not args.compare:
        report["comparison"] = "Incomplete. Single encoder qualification only."
    else:
        report["comparison"] = "Matched four-page pilot with both encoders."
    encoders = {m: Encoder(m, call_limit=args.live_max_calls) for m in models}
    try:
        smoke = load_pages(CHECKOUT)
        for enc in encoders.values():
            report["runs"].append(run_pilot(db, smoke, enc))
        # Full coverage on the preferred model implies zero missing required
        # starter sections relative to the comparator. Investigate misses first.
        selected = report["runs"][0]
        if not selected["passed"]:
            raise ValueError("Smoke pilot failed. Inspect misses before choosing an encoder.")
        if args.full:
            pages = load_pages(CHECKOUT, full=True)
            selected = run_pilot(db, pages, encoders[models[0]])
            report["runs"].append(selected)
            if not selected["passed"]:
                raise ValueError("Expanded pilot failed. Previous revision retained.")
        else:
            pages = smoke
        report["manifest"] = manifest(pages)
        report["evidence_examples"] = check_evidence(pages)
        report["selected_encoder"] = selected["encoder"]
        if args.publish:
            publish(db, selected["revision"], expected=previous)
            report["published"] = selected["revision"]
    except Exception as exc:
        report["failure"] = type(exc).__name__
        raise
    finally:
        report["attempts_by_encoder"] = {m: e.calls for m, e in encoders.items()}
        REPORT.write_text(dump(report) + "\n", encoding="utf-8")
        print(
            dump(
                {
                    "report": str(REPORT),
                    "published": report["published"],
                    "runs": [{k: v for k, v in r.items() if k != "cases"} for r in report["runs"]],
                }
            )
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("render", help="Fetch and build the pinned English docs")
    estimate = commands.add_parser(
        "estimate", help="Inspect cold-start inputs without provider calls"
    )
    estimate.add_argument("--full", action="store_true")
    check = commands.add_parser(
        "pilot", help="Stage and test. Only --publish switches the active index."
    )
    check.add_argument(
        "--full", action="store_true", help="Expand only after the smoke pilot passes"
    )
    check.add_argument("--publish", action="store_true")
    check.add_argument("--compare", action="store_true", help="Run both live Gemini encoders")
    query = commands.add_parser("search")
    query.add_argument("question")
    query.add_argument("--pages", nargs="*", choices=[s["key"] for s in MANIFEST["sources"]])
    query.add_argument("--revision")
    query.add_argument("--lexical-only", action="store_true")
    for command in (check, query):
        command.add_argument("--encoder", choices=MODELS, default=FIXTURE)
        command.add_argument(
            "--live-max-calls",
            type=int,
            default=0,
            help="Per-model cap. Supply only after verifying free access and quota.",
        )
    args = parser.parse_args()
    if args.command == "render":
        return render()
    if args.command == "estimate":
        pages = load_pages(CHECKOUT, full=args.full)
        print(
            dump(
                {
                    "pages": len(pages),
                    "queries_per_pilot": len(MANIFEST["cases"]),
                    "models": {m: prepare(pages, Encoder(m)).estimate() for m in MODELS},
                }
            )
        )
        return
    live = args.encoder != FIXTURE or getattr(args, "compare", False)
    if (
        live
        and not getattr(args, "lexical_only", False)
        and (args.live_max_calls <= 0 or not os.getenv("GEMINI_API_KEY"))
    ):
        parser.error("Live use requires GEMINI_API_KEY and an explicit --live-max-calls cap")
    with connect() as db:
        if args.command == "pilot":
            return pilot(db, args)
        encoder = Encoder(args.encoder, call_limit=args.live_max_calls)
        print(
            dump(
                search(
                    db,
                    args.question,
                    encoder,
                    scope=args.pages,
                    expected=args.revision,
                    lexical_only=args.lexical_only,
                )
            )
        )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError) as error:
        sys.exit(str(error))
