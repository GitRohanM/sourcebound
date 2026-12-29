"""Run a development-only pilot, review the paired outputs and publish aggregate reports."""

import argparse
import asyncio
from pathlib import Path

from apps.api.providers import Settings
from evals.dataset import HERE, approved, load_development, verify_manifest
from evals.frozen import read_pages
from ingestion.corpus import digest
from retrieval.encoders import FIXTURE
from retrieval.indexes import INDEXES

from .report import Limits, Report
from .runs import (
    PUBLIC,
    RUNS,
    choose,
    configuration,
    development_report,
    execute,
    load,
    new_run,
    publish,
    read_run,
    replay,
    write,
)
from .trial import VARIANTS


def full_gate(pilot, cfg):
    if pilot.run.stage != "pilot" or not pilot.projection:
        raise ValueError("A matching five-case pilot is required")
    if any(m.service_errors or m.timed_errors for m in pilot.variants.values()):
        raise ValueError("Resolve the pilot failures first")
    if pilot.run.config.live:
        q = pilot.projection
        if (
            q.tokens is None
            or q.reserved_tokens is None
            or q.calls > cfg.daily_calls
            or q.reserved_tokens > cfg.daily_tokens
        ):
            raise ValueError("Pilot usage incomplete or projected calls/tokens exceed caps")
        if pilot.run.config.limits is None:
            raise ValueError("Record the allowable retry costs before the comparison")
        if (
            len(approved(load_development(), HERE / "reviews.json")) != 40
            or not (HERE / "baseline.json").exists()
        ):
            raise ValueError("Complete development review and the retrieval baseline first")


async def experiment(args):
    cfg = Settings()
    dev = load_development()
    pages = read_pages()
    dev.verify(pages)
    if args.command == "development":
        pilot, where = read_run(args.pilot)
        plan = development_report(pilot, where)
        full_gate(plan, cfg)
        config = configuration(
            dev, cfg, args.live, pilot.config.timing == "cold", pilot.config.limits
        )
        if config != pilot.config:
            raise ValueError("Code, corpus, split or model settings differ from the pilot")
    else:
        limits = Limits.model_validate(load(args.limits)) if args.limits else None
        config = configuration(dev, cfg, args.live, args.cold, limits)
    if args.resume:
        run, folder = read_run(args.resume)
        if run.stage != args.command or run.config != config:
            raise ValueError("Cannot resume a changed experiment")
    else:
        run = new_run(args.command, config)
        folder = RUNS / run.id
        folder.mkdir(parents=True, exist_ok=False)
        write(folder / "run.json", run.model_dump(mode="json"))
    print("Run", run.id, flush=True)
    await execute(folder, run, choose(dev, run.stage), pages, cfg)
    return development_report(run, folder)


def validate():
    dev = load_development()
    public = Report.model_validate(load(PUBLIC / "development.json"))
    if (
        public.split != "development"
        or public.run.config.split_id != verify_manifest(dev)["split_id"]
        or dev.revision != INDEXES[FIXTURE]
        or public.run.config.dataset != dev.fingerprint
    ):
        raise ValueError("Obsolete report")
    labels = approved(dev, HERE / "reviews.json")
    if public.approved_labels != sum(c.id in labels for c in choose(dev, public.run.stage)):
        raise ValueError("Report label count is stale")
    final = PUBLIC / "final.json"
    if final.exists():
        sealed = Report.model_validate(load(final))
        if (
            public.run.stage != "development"
            or public != Report.model_validate(load(HERE / "frozen-decision.json"))
            or sealed.run.config != public.run.config
            or sealed.decision != public.decision
            or sealed.split != "heldout"
        ):
            raise ValueError("Held-out report does not match the frozen configuration")
    if set(PUBLIC.iterdir()) - {PUBLIC / "development.json", final, PUBLIC / "recorded.json"}:
        raise ValueError("Unexpected public benchmark file")
    from evals.recording import validate_public

    validate_public()
    print("Validated benchmark reports", digest(public.model_dump())[:12])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("pilot", "development"):
        job = commands.add_parser(name)
        job.add_argument("--live", action="store_true", help="Use verified free Gemini access")
        job.add_argument("--resume", metavar="RUN_ID")
        job.add_argument("--publish", action="store_true")
        if name == "pilot":
            job.add_argument("--cold", action="store_true", help="Open new connections for timing")
            job.add_argument("--limits", type=Path, help="Predeclared retry cost limits as JSON")
        else:
            job.add_argument("--pilot", required=True, metavar="RUN_ID")
    show = commands.add_parser("report")
    show.add_argument("run_id")
    show.add_argument("--publish", action="store_true")
    bundle = commands.add_parser("replay")
    bundle.add_argument("run_id")
    bundle.add_argument("case_id")
    bundle.add_argument("variant", choices=VARIANTS)
    commands.add_parser("validate")
    commands.add_parser("freeze").add_argument("run_id")
    for name in ("heldout", "final"):
        sub = commands.add_parser(name)
        sub.add_argument("--private", type=Path, required=True)
        if name == "heldout":
            sub.add_argument("--live", action="store_true", required=True)
        else:
            sub.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if args.command == "validate":
        return validate()
    if args.command in ("freeze", "heldout", "final"):
        from .sealed import process

        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            return runner.run(process(args))
    if args.command in ("report", "replay"):
        run, folder = read_run(args.run_id)
        report = development_report(run, folder)
        if args.command == "replay":
            return replay(run, folder, args.case_id, args.variant)
    else:
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            report = runner.run(experiment(args))
    if args.publish:
        publish(report)
    print("Run", report.run.id, "reviewed labels", report.approved_labels, "of", report.cases)
    print("Retry", report.decision.retry, report.decision.reasons)
    print("Projected usage", report.projection)


if __name__ == "__main__":
    main()
