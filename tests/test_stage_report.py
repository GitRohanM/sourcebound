import json

import pytest

from retrieval.indexes import INDEXES
from scripts.beta import pilot_targets
from scripts.stage_report import summarize


def record(i=1, **changes):
    body = {
        "request_id": f"{i:032x}",
        "encoder": "fixture-words-v3",
        "revision": INDEXES["fixture-words-v3"],
        "outcome": "answered",
        "timings_ms": {"1.prepare": 0, "1.retrieve": 4, "1.grade": 15, "1.generate": 80},
        "total_ms": 102,
        "failed_stage": None,
        "extra": "private text",
    }
    return json.dumps(body | changes)


def test_timing_summary_separates_attempts_and_counts_failures():
    output = summarize(
        [
            record(),
            record(
                2,
                outcome="timeout",
                total_ms=1400,
                failed_stage="2.grade",
                timings_ms={
                    "1.prepare": 4,
                    "1.retrieve": 10,
                    "1.grade": 20,
                    "1.correct": 0,
                    "2.retrieve": 20,
                    "2.grade": 1300,
                },
            ),
            record(3, outcome="cancelled", timings_ms={}, total_ms=11),
        ]
    )
    rows = {stage: values for stage, *values in (line.split() for line in output.splitlines()[2:])}
    assert rows["total"] == ["3", "102", "1400", "2", "1"]
    assert rows["1.grade"] == ["2", "15", "20", "0", "0"]
    assert rows["2.grade"] == ["1", "1300", "1300", "1", "1"]
    assert rows["1.prepare"][1] == "0"
    assert "2.generate" not in output
    assert "private" not in output and f"{1:032x}" not in output


def test_an_outage_is_counted_apart_from_an_empty_allowance():
    stopped = {"timings_ms": {"1.prepare": 8}, "failed_stage": "1.prepare"}
    output = summarize(
        [
            record(
                1, outcome="unavailable", error_types=["StorageFailure", "PoolTimeout"], **stopped
            ),
            record(2, outcome="quota", error_types=["Quota"], **stopped),
        ]
    )
    assert "StorageFailure < PoolTimeout  1" in output and "Quota  1" in output
    rows = {line.split()[0]: line.split()[1:] for line in output.splitlines()[2:4]}
    assert rows["1.prepare"] == ["2", "8", "8", "2", "0"]


@pytest.mark.parametrize(
    "rows",
    [
        [],
        ["private broken input"],
        [record(), record()],
        [record(timings_ms={"private stage": 1})],
        [record(total_ms=-1)],
        [record(timings_ms={"1.prepare": True})],
        [record(failed_stage="1.grade")],
        [record(outcome="timeout", failed_stage="2.grade")],
        [record(total_ms=1)],
        [record(encoder="private")],
        [record(outcome="grader", failed_stage="1.grade", grade_failure="private")],
        [record(outcome="grader", failed_stage="1.retrieve", grade_failure="invalid_json")],
        [record(outcome="timeout", failed_stage="1.grade", grade_failure="invalid_topic")],
        [record(grade_repairs={"private": 1})],
        [record(grade_repairs={"repeated_line": 0})],
        [record(error_types=["RuntimeError"])],
        [record(provider_failures=["private"])],
        [record(grade_retries=2)],
        [record(outcome="unavailable", error_types=["private message"])],
        [record(), record(2, encoder="gemini-embedding-2", revision=INDEXES["gemini-embedding-2"])],
    ],
)
def test_timing_errors_hide_inputs_and_reject_invalid_samples(rows):
    with pytest.raises(ValueError) as exc:
        summarize(rows)
    assert "private" not in str(exc.value)


def test_grading_failures_are_aggregated_without_exposing_input_or_guessing_legacy_errors():
    rows = [
        record(i, outcome="grader", failed_stage="1.grade", grade_failure=reason)
        for i, reason in enumerate(["invalid_reference", "invalid_reference", "empty_response"])
    ]
    rows.append(record(4, outcome="grader", failed_stage="1.grade"))
    output = summarize(rows)
    assert output.endswith(
        "Grading failures\nempty_response  1\ninvalid_reference  2\nunclassified  1"
    )
    assert "private" not in output


def test_recoveries_and_error_types_are_aggregated():
    rows = [
        record(1, grade_repairs={"topic_text": 1, "repeated_line": 2}),
        record(2, grade_repairs={"topic_text": 1}),
        record(3, outcome="generation", error_types=["RuntimeError", "ServerError"]),
        record(4, outcome="generation", error_types=["RuntimeError", "ServerError"]),
    ]
    assert summarize(rows).endswith(
        "Grading recoveries\nrepeated_line  2\ntopic_text  2\n"
        "Error types\nRuntimeError < ServerError  2"
    )


def test_second_grades_and_provider_failures_are_counted_beside_older_records():
    failed = {"outcome": "grader", "failed_stage": "1.grade", "grade_failure": "provider_error"}
    rows = [
        record(1, grade_retries=1, provider_failures=["temporary"]),
        record(2, grade_retries=1, provider_failures=["temporary", "temporary"], **failed),
        record(3, provider_failures=["transport"], **failed),
        record(4, **failed),
    ]
    assert summarize(rows).endswith(
        "Grading failures\nprovider_error  3\nSecond grades\nfailed  1\ngraded  1\n"
        "Provider failures\ntemporary  3\ntransport  1"
    )


def test_pilot_targets_compare_unrounded_counts_and_ignore_missing_data():
    total = {"turns": 10, "votes": 5, "helpful": 4, "median_ms": 30000}
    assert pilot_targets(total, 9).count("Meets target") == 3
    close = {"turns": 999, "votes": 999, "helpful": 799, "median_ms": 30001}
    assert pilot_targets(close, 899).count("Misses target") == 3
    missing = {"turns": 1, "votes": 0, "helpful": 0, "median_ms": 0}
    assert pilot_targets(missing, 1).count("No data") == 1
    assert pilot_targets(missing, 1).count("Meets target") == 2
