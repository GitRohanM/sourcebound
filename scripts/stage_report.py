"""Summarize a local JSONL export of Sourcebound workflow logs without printing raw records."""

import argparse
from collections import Counter
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    StringConstraints,
)

from apps.api.failures import ProviderIssue
from apps.api.grading import GradeIssue, GradeRepair
from evals.compare.report import distribution
from retrieval.indexes import INDEXES

STAGES = (
    "1.prepare",
    "1.retrieve",
    "1.grade",
    "1.correct",
    "2.retrieve",
    "2.grade",
    "1.generate",
    "2.generate",
)
COMPLETE = ("answered", "abstained", "clarification")


class Timing(BaseModel):
    # Ignore unrelated fields such as provider metadata. Never display a validation exception.
    model_config = ConfigDict(strict=True, extra="ignore", hide_input_in_errors=True)
    request_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    encoder: str
    revision: str
    outcome: Literal[
        "answered",
        "abstained",
        "clarification",
        "cancelled",
        "quota",
        "timeout",
        "grader",
        "citation",
        "generation",
        "unavailable",
    ]
    timings_ms: dict[str, NonNegativeInt]
    failed_stage: str | None
    grade_failure: GradeIssue | None = None
    grade_repairs: dict[GradeRepair, PositiveInt] = {}
    # Older records have neither field.
    grade_retries: int = Field(0, ge=0, le=1)
    provider_failures: list[ProviderIssue] = Field([], max_length=7)
    error_types: list[Annotated[str, StringConstraints(pattern=r"^[A-Za-z_]\w{0,79}$")]] = Field(
        [], max_length=4
    )
    total_ms: NonNegativeInt


def summarize(lines):
    requests = set()
    revision = None
    samples = {name: [] for name in (*STAGES, "total")}
    failures = dict.fromkeys(samples, 0)
    timeouts = dict.fromkeys(samples, 0)
    grade_failures = Counter()
    repairs = Counter()
    errors = Counter()
    providers = Counter()
    retries = Counter()
    for i, line in enumerate(lines, 1):
        try:
            row = Timing.model_validate_json(line)
        except ValueError:
            raise ValueError(f"Invalid workflow record on line {i}") from None
        if row.request_id in requests:
            raise ValueError(f"Duplicate request on line {i}")
        if INDEXES.get(row.encoder) != row.revision or revision not in (None, row.revision):
            raise ValueError(f"Unknown or mixed index on line {i}")
        timings = row.timings_ms
        failed = row.failed_stage
        incomplete = row.outcome not in COMPLETE
        if (
            timings.keys() - set(STAGES)
            or any(t > row.total_ms for t in timings.values())
            or (failed is not None and (failed not in timings or not incomplete))
            or (row.error_types and not incomplete)
            or (
                row.grade_failure is not None
                and (row.outcome != "grader" or failed not in ("1.grade", "2.grade"))
            )
        ):
            raise ValueError(f"Inconsistent stages on line {i}")
        if row.outcome == "grader":
            grade_failures[row.grade_failure.value if row.grade_failure else "unclassified"] += 1
        repairs.update({kind.value: n for kind, n in row.grade_repairs.items()})
        providers.update(issue.value for issue in row.provider_failures)
        if row.grade_retries:
            graded = row.outcome in COMPLETE or failed in ("1.generate", "2.generate")
            retries["graded" if graded else "failed"] += 1
        if row.error_types:
            errors[" < ".join(row.error_types)] += 1
        requests.add(row.request_id)
        revision = row.revision
        for name, ms in timings.items():
            samples[name].append(ms)
        samples["total"].append(row.total_ms)
        if incomplete:
            for name in ("total", failed):
                if name is not None:
                    failures[name] += 1
                    timeouts[name] += row.outcome == "timeout"
    if not requests:
        raise ValueError("No workflow records")
    output = [
        f"Workflow timings (ms) · index {revision[:12]}",
        f"{'Stage':<14} {'Samples':>8} {'p50':>9} {'p95':>9} {'Unfinished':>11} {'Timeouts':>9}",
    ]
    for name, values in samples.items():
        if values:
            d = distribution(values)
            output.append(
                f"{name:<14} {d.n:8d} {d.p50:9.0f} {d.p95:9.0f} {failures[name]:11d} {timeouts[name]:9d}"
            )
    for title, counts in (
        ("Grading failures", grade_failures),
        ("Grading recoveries", repairs),
        ("Second grades", retries),
        ("Provider failures", providers),
        ("Error types", errors),
    ):
        if counts:
            output.append(title)
            output.extend(f"{name}  {count}" for name, count in sorted(counts.items()))
    return "\n".join(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        with args.path.open("rb") as source:
            print(summarize(source))
    except OSError:
        parser.error("Unable to read the local workflow file")
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
