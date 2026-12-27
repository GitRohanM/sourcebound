"""Freeze on development evidence before opening the isolated, single-use final split."""

from apps.api.providers import Settings
from evals.dataset import HERE, approved, load_development, split_record, verify_manifest
from evals.frozen import read_pages
from evals.review import private_set

from .report import Report, Run, measure
from .runs import (
    PUBLIC,
    checkpoint,
    code_hash,
    development_report,
    execute,
    inputs,
    load,
    new_run,
    publish,
    read_run,
    review,
    write,
)

FROZEN = HERE / "frozen-decision.json"


def eligible(report):
    if (
        report.run.stage != "development"
        or report.approved_labels != 40
        or not report.run.config.live
        or report.run.config.code != code_hash()
        or report.run.config.limits is None
        or any(
            m.audited != 40 or m.service_errors or m.timed_errors or m.tokens is None
            for m in report.variants.values()
        )
    ):
        raise ValueError(
            "Freeze requires a complete, reviewed, budgeted live development comparison"
        )


def freeze(run_id):
    run, folder = read_run(run_id)
    report = development_report(run, folder)
    eligible(report)
    if Report.model_validate(load(PUBLIC / "development.json")) != report:
        raise ValueError("Publish the reviewed development report before freezing")
    with FROZEN.open("x", encoding="utf8") as out:
        out.write(report.model_dump_json(indent=2) + "\n")
    print("Frozen retry decision", report.decision.retry)


async def process(args):
    if args.command == "freeze":
        return freeze(args.run_id)
    if not FROZEN.exists():
        raise ValueError("Freeze the development configuration before accessing any private data")
    report = Report.model_validate(load(FROZEN))
    eligible(report)
    if report != Report.model_validate(load(PUBLIC / "development.json")):
        raise ValueError("The frozen decision and published development report differ")
    variant = "C" if report.decision.retry else "B"
    dev = load_development()
    manifest = verify_manifest(dev)
    if (
        manifest["split_id"] != report.run.config.split_id
        or len(approved(dev, HERE / "reviews.json")) != 40
    ):
        raise ValueError("Development split or approvals changed")
    held = private_set(args.private)
    if split_record(dev, held) != manifest:
        raise ValueError("Split fingerprint changed")
    private = args.private.resolve().parent
    labels = approved(held, private / "reviews.json")
    if len(labels) != 20:
        raise ValueError("All private labels require review before the single final run")
    pages = read_pages()
    held.verify(pages)
    folder = private / ("final-" + manifest["split_id"])
    if args.command == "heldout":
        cfg = Settings()
        if not (
            cfg.gemini_free_verified
            and cfg.gemini_key
            and cfg.database_url
            and cfg.daily_calls > 0
            and cfg.daily_tokens > 0
            and cfg.timeout == report.run.config.timeout_seconds
        ):
            raise ValueError("Check the frozen settings, verified access and quota before starting")
        # The exclusive marker survives interruption. Never submit an automatic replay.
        folder.mkdir(exist_ok=False)
        run = new_run("heldout", report.run.config)
        write(folder / "run.json", run.model_dump(mode="json"))
        await execute(folder, run, held.cases, pages, cfg, chosen=variant)
    run = Run.model_validate(load(folder / "run.json"))
    if run.stage != "heldout" or run.config != report.run.config:
        raise ValueError("Mismatched sealed configuration")
    results = [
        checkpoint(folder / (c.id + ".json"), run, c, inputs(c, pages, run.config.encoder)[1])
        for c in held.cases
    ]
    audits = review(folder, held.cases, results, [variant], labels)[variant]
    if len(audits) != 20:
        print("Complete the private audit before publishing any aggregate")
        return
    # There is one physical execution per case. Do not repeat it for timings.
    metrics = measure(held.cases, results, results, labels, audits)
    final = Report(
        run=run,
        split="heldout",
        cases=20,
        approved_labels=20,
        variants={variant: metrics},
        comparisons={},
        projection=None,
        decision=report.decision,
    )
    write(folder / "report.json", final.model_dump(mode="json"))
    if args.command == "final" and args.publish:
        publish(final)
