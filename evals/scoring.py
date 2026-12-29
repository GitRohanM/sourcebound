"""Macro-average section recall and all-section coverage, with evidence diagnostics."""

from statistics import mean

from .dataset import KINDS, REVISION, Case

METHODS = ("vector", "lexical", "hybrid")


class ScopeLeak(ValueError):
    pass


def check_scope(case: Case, rows, revision=REVISION):
    for row in rows:
        if row["revision"] != revision or (
            case.scope is not None and row["source"] not in case.scope
        ):
            raise ScopeLeak(f"Scope or revision leak in {case.id}")


def supports(fact, row):
    return (row["source"], row["anchor"]) == fact.section and any(
        row["start_offset"] <= s.start < s.end <= row["end_offset"]
        and row["body"][s.start - row["start_offset"] : s.end - row["start_offset"]] == s.quote
        for s in fact.spans
    )


def trace(case, method, rows, hits, revision=REVISION):
    check_scope(case, rows, revision)
    check_scope(case, hits, revision)
    if len(hits) > 8:
        raise ValueError("Expected at most eight selected hits")
    required = {f.section for f in case.facts}
    found = {(h["source"], h["anchor"]) for h in hits}
    misses = []
    for i, fact in enumerate(case.facts):
        if any(supports(fact, h) for h in hits):
            continue
        # Extraction, chunk alignment and label scope are preconditions checked by Dataset.
        positions = [j for j, r in enumerate(rows, 1) if supports(fact, r)]
        cause = (
            "branch_cutoff"
            if not positions
            else "fusion_or_top8"
            if min(positions) > 8
            else "selection_or_overlap"
        )
        misses.append(
            {
                "fact": i,
                "section": fact.section,
                "stage": cause,
                "candidate_positions": positions,
                "branch_ranks": [
                    {
                        name: rows[pos - 1].get(name)
                        for name in ("dense_rank", "lexical_rank", "symbol_rank")
                    }
                    for pos in positions
                ],
            }
        )
    return {
        "id": case.id,
        "kind": case.kind,
        "method": method,
        "expected": case.expected,
        "required_sections": len(required),
        "found_sections": len(found & required),
        "missing_sections": sorted(required - found),
        "missed_facts": misses,
        "passages": [h["id"] for h in hits],
    }


def metrics(rows):
    if not rows:
        return {
            "n": 0,
            "section_recall_at_8": None,
            "complete_coverage_at_8": None,
            "complete_count": 0,
            "all_facts_found": 0,
            "missing_section_count": 0,
            "missing_fact_count": 0,
        }
    complete = sum(r["found_sections"] == r["required_sections"] for r in rows)
    return {
        "n": len(rows),
        "section_recall_at_8": round(
            mean(r["found_sections"] / r["required_sections"] for r in rows), 6
        ),
        "complete_coverage_at_8": round(complete / len(rows), 6),
        "complete_count": complete,
        "all_facts_found": sum(not r["missed_facts"] for r in rows),
        "missing_section_count": sum(len(r["missing_sections"]) for r in rows),
        "missing_fact_count": sum(len(r["missed_facts"]) for r in rows),
    }


def summarize(traces, approved_ids):
    # Never publish scores for pending/rejected labels or count abstentions as recall successes.
    by_method = {}
    for method in METHODS:
        rows = [
            r
            for r in traces
            if r["id"] in approved_ids and r["expected"] == "answer" and r["method"] == method
        ]
        by_method[method] = {
            "overall": metrics(rows),
            "by_kind": {
                kind: metrics([r for r in rows if r["kind"] == kind]) for kind in KINDS[:3]
            },
            "missing_sections": {
                r["id"]: r["missing_sections"] for r in rows if r["missing_sections"]
            },
        }
    return by_method


METRICS = ("section_recall_at_8", "complete_coverage_at_8")


def validate_baseline(report):
    if report.get("approved_answerable") != 30 or len(set(report["scored_ids"])) != 30:
        raise ValueError("Incomplete baseline")
    for method in METHODS:
        metrics = report["methods"][method]["overall"]
        if metrics["n"] != 30 or any(
            metrics[k] is None or not 0 <= metrics[k] <= 1 for k in METRICS
        ):
            raise ValueError(f"Incomplete {method} benchmark")


def enforce(reference, current):
    validate_baseline(reference)
    validate_baseline(current)
    for field in (
        "schema",
        "revision",
        "split_id",
        "encoder",
        "encoder_code",
        "tokenizer",
        "scored_ids",
    ):
        if reference[field] != current[field]:
            raise ValueError(f"Cannot compare different {field}")
    for method in METHODS:
        for key in METRICS:
            floor = reference["methods"][method]["overall"][key]
            actual = current["methods"][method]["overall"][key]
            if actual < floor:
                raise ValueError(f"Regression in {method} {key}: {actual} below {floor}")
