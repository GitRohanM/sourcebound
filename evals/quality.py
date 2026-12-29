"""Audit development outputs locally. Export decisions separately from aggregate publication."""

import argparse
import json
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from .audit_board import groups, render
from .compare.report import Audit, RunID, summarize
from .compare.runs import (
    VARIANTS,
    blank_audit,
    code_hash,
    development_pairs,
    load,
    publish,
    read_run,
    review,
    write,
)
from .dataset import HERE, Record, approved, verify_manifest
from .frozen import metadata
from .scoring import METHODS, validate_baseline


class Decision(Record):
    key: str = Field(pattern=r"^D[0-9]{2}-[ABC]$")
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    supported: list[bool]
    facts: list[bool]
    correct_refusal: bool | None


class Batch(Record):
    format: Literal["sourcebound-audits-v1"]
    run: RunID
    dataset: str
    decisions: list[Decision] = Field(min_length=1, max_length=120)


def import_batch(path, source, reviewer, run, cases, pairs, labels):
    reviewer = reviewer.strip()
    if not reviewer or reviewer == "YOUR_REVIEWER_ID":
        raise ValueError("Supply a reviewer handle")
    if source.stat().st_size > 131072:
        raise ValueError("Expected a small audit export")
    batch = Batch.model_validate_json(source.read_bytes())
    if run.stage != "development" or batch.run != run.id or batch.dataset != run.config.dataset:
        raise ValueError("Export does not belong to this development run")
    available = {
        f"{case.id}-{variants[0]}": (case, variants, result)
        for case, pair in zip(cases, pairs, strict=True)
        for variants, result in groups(pair)
    }
    records = load(path)
    for item in batch.decisions:
        if item.key not in available:
            raise ValueError("Unknown output or duplicate half of a shared decision")
        case, variants, result = available[item.key]
        if case.id not in labels:
            raise ValueError("Obtain label approval before auditing " + case.id)
        audit = Audit(reviewer=reviewer, **item.model_dump(exclude={"key"}))
        audit.check(case, result)
        for variant in variants:
            key = f"{case.id}-{variant}"
            if records.get(key) != blank_audit(case, result):
                raise ValueError("Duplicate, recorded or partially edited audit for " + key)
            records[key] = audit.model_dump()
    # Replace the worksheet only after every decision and both halves of shared outputs pass.
    write(path, records)


def baseline_ready(dev, labels, path):
    if not path.exists():
        return False
    baseline = load(path)
    validate_baseline(baseline)
    frozen = metadata()
    expected = sorted(case.id for case in dev.cases if case.expected == "answer")
    if (
        baseline["schema"] != 1
        or baseline["encoder"] != frozen["encoder"]
        or baseline["encoder_code"] != frozen["encoder_code"]
        or baseline["source_commit"] != frozen["commit"]
        or baseline["tokenizer"] != frozen["settings"]["tokenizer"]
        or baseline["revision"] != dev.revision
        or baseline["split_id"] != verify_manifest(dev)["split_id"]
        or baseline["scored_ids"] != expected
        or not set(expected) <= set(baseline["approved_ids"]) <= labels
        or len(set(baseline["approved_ids"])) != baseline["approved_count"]
        or len(baseline["approved_ids"]) != baseline["approved_count"]
        or baseline["development_count"] != len(dev.cases)
    ):
        raise ValueError("Baseline differs from the reviewed development population")
    for name in METHODS:
        m = baseline["methods"][name]["overall"]
        n = m["complete_count"]
        if (
            type(n) is not int
            or not 0 <= n <= 30
            or round(n / 30, 6) != m["complete_coverage_at_8"]
            or m["complete_coverage_at_8"] > m["section_recall_at_8"]
        ):
            raise ValueError("Inconsistent retrieval counts")
    return True


def blockers(report, baseline):
    reasons = []
    if report.run.stage != "development" or report.approved_labels != 40:
        reasons.append("Approve all 40 development labels")
    if not baseline:
        reasons.append("Record the reviewed retrieval baseline")
    if any(m.audited != 40 for m in report.variants.values()):
        reasons.append("Audit every method on all 40 questions")
    if any(m.service_errors or m.timed_errors for m in report.variants.values()):
        reasons.append("Resolve workflow failures and run again")
    if report.run.config.code != code_hash():
        reasons.append("Run the comparison on the current evaluation code")
    return reasons


def prepare(run_id, *, batch=None, reviewer="", release=False):
    run, folder = read_run(run_id)
    if run.stage != "development":
        raise ValueError("Use a full development comparison")
    if release and batch:
        raise ValueError("Inspect the updated report before publication")
    dev, cases, pairs = development_pairs(run, folder)
    labels = approved(dev, HERE / "reviews.json")
    baseline = baseline_ready(dev, labels, HERE / "baseline.json")
    audits = review(folder, cases, pairs, VARIANTS, labels)
    if batch:
        import_batch(folder / "audits.json", batch, reviewer, run, cases, pairs, labels)
        audits = review(folder, cases, pairs, VARIANTS, labels)
    report = summarize(run, cases, pairs, labels, audits)
    reasons = blockers(report, baseline)
    board = folder / "audit-session.html"
    board.write_text(
        render(report, cases, pairs, labels, audits, baseline, reasons), encoding="utf8"
    )
    write(folder / "report.json", report.model_dump(mode="json"))
    print(board)
    print(
        f"{len(labels)}/40 approved labels. {sum(len(rows) for rows in audits.values())}/120 audited outputs."
    )
    if reasons:
        print("Pending:", " | ".join(reasons))
    else:
        print("Ready for aggregate publication.")
    if release:
        if reasons:
            raise ValueError("Incomplete review. Public files unchanged.")
        publish(report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--import-audits", type=Path)
    mode.add_argument(
        "--publish",
        action="store_true",
        help="Write the reviewed aggregate report to the local public folder",
    )
    parser.add_argument("--reviewer")
    args = parser.parse_args()
    if bool(args.import_audits) != bool(args.reviewer):
        parser.error("Use --import-audits and --reviewer together")
    try:
        prepare(args.run_id, batch=args.import_audits, reviewer=args.reviewer, release=args.publish)
    except (ValidationError, json.JSONDecodeError, KeyError, TypeError):
        parser.error("Check the run, baseline and audit formats. No public files written.")
    except FileNotFoundError:
        parser.error("Missing local run or checkpoint. Prepare a full offline comparison first.")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
