"""Compare ranking changes on the reviewed questions, using saved Gemini vectors only.

Each experiment changes one thing. Nothing here affects the API, and every database change is
rolled back. The questions are development questions, so a win here still needs fresh ones.
"""

import argparse
import json
import os
from collections import Counter
from dataclasses import dataclass
from statistics import median
from time import perf_counter

from ingestion.corpus import ROOT
from ingestion.pilot import check_literals
from ingestion.store import candidates, connect, prepare, stage
from retrieval.encoders import PREFERRED
from retrieval.indexes import INDEXES
from retrieval.ranking import select_hits

from .__main__ import save
from .dataset import DATA, KINDS, approved, load_development
from .frozen import read_pages
from .scoring import metrics, trace
from .semantic import SCORES, load_saved

OUT = ROOT / "data/ranking"
BRANCHES = ("dense_rank", "lexical_rank", "symbol_rank")
POOL = 16  # Per branch, as in hybrid_candidates


@dataclass(frozen=True)
class Method:
    name: str
    vector_weight: float = 1.0
    pool: int = POOL
    # Settle equal scores in favor of a section that isn't in the results yet.
    spread_ties: bool = False
    # Results per section before the remaining places are filled in order.
    per_section: int | None = None


REFERENCE = Method("reference")
EXPERIMENTS = (
    Method("vector x1.5", vector_weight=1.5),
    Method("vector x2", vector_weight=2),
    Method("vector x3", vector_weight=3),
    Method("spread ties", spread_ties=True),
    Method("2 per section", per_section=2),
    Method("1 per section", per_section=1),
    Method("pool 32", pool=32),
    Method("pool 48", pool=48),
)


def section(row):
    return row["source"], row["anchor"]


def fuse(rows, method):
    """Repeat the SQL fusion with a different vector weight."""
    weights = dict(zip(BRANCHES, (method.vector_weight, 1, 1), strict=True))
    scored = [
        {**row, "score": sum(w / (60 + row[b]) for b, w in weights.items() if row[b] is not None)}
        for row in rows
    ]
    return sorted(scored, key=lambda row: (-row["score"], row["id"]))


def spread(rows):
    """Reorder only rows with equal scores. Prefer a section that hasn't appeared."""
    left, ordered, seen = list(rows), [], set()
    while left:
        tied = [row for row in left if row["score"] == left[0]["score"]]
        row = next((r for r in tied if section(r) not in seen), tied[0])
        left.remove(row)
        ordered.append(row)
        seen.add(section(row))
    return ordered


def cap(rows, limit):
    """Move extra results from one section behind the first results of the others."""
    counts, first, later = Counter(), [], []
    for row in rows:
        counts[section(row)] += 1
        (first if counts[section(row)] <= limit else later).append(row)
    return first + later


def rank(rows, method):
    # The unchanged method keeps the database's own order and scores.
    rows = rows if method.vector_weight == 1 else fuse(rows, method)
    if method.spread_ties:
        rows = spread(rows)
    if method.per_section:
        rows = cap(rows, method.per_section)
    return rows, select_hits(rows)


def widen(db, pool):
    """Change only the candidate limits, inside the caller's rolled-back transaction."""
    ddl = db.execute(
        """select pg_get_functiondef(oid) as ddl from pg_proc
           where pronamespace='sourcebound'::regnamespace and proname='hybrid_candidates'"""
    ).fetchone()["ddl"]
    old = f"order by r limit {POOL}"
    if ddl.count(old) != 3:
        raise ValueError("Expected three candidate limits")
    db.execute(ddl.replace(old, f"order by r limit {pool}"))


def collect(db, dev, encoder, revision, pool, repeats=5):
    """Read each question's candidates once and time the same search a few more times."""
    found, times = {}, []
    with db.transaction(force_rollback=True):
        if pool != POOL:
            widen(db, pool)
        for case in dev.cases:
            for i in range(repeats + 1):
                started = perf_counter()
                rows = candidates(
                    db, case.question, encoder, scope=case.scope, candidate=revision, approved=True
                )
                if i:  # The first search warms the cache.
                    times.append(1000 * (perf_counter() - started))
            # The reweighted scores are only comparable if weight 1 repeats the SQL exactly.
            if [r["id"] for r in fuse(rows, REFERENCE)] != [r["id"] for r in rows]:
                raise ValueError(f"The fusion differs from the database for {case.id}")
            found[case.id] = rows
    return found, median(times)


def evaluate(dev, reviewed, found, method, revision):
    traces, context = [], []
    for case in dev.cases:
        rows, hits = rank(found[case.id], method)
        traces.append(trace(case, "hybrid", rows, hits, revision))
        context.append(sum(len(hit["body"].encode()) for hit in hits))
    scored = [t for t in traces if t["id"] in reviewed and t["expected"] == "answer"]
    return {
        "overall": metrics(scored),
        "by_kind": {kind: metrics([t for t in scored if t["kind"] == kind]) for kind in KINDS[:3]},
        "covered": [t["id"] for t in scored if not t["missed_facts"] and not t["missing_sections"]],
        "traces": traces,
        "median_context_bytes": median(context),
    }


def compare(reference, result):
    before, after = set(reference["covered"]), set(result["covered"])
    return {"gained": sorted(after - before), "lost": sorted(before - after)}


def promotable(result, change):
    """The rule was fixed before the experiments ran."""
    count = {kind: result["by_kind"][kind]["complete_count"] for kind in KINDS[:3]}
    return (
        len(result["covered"]) >= 29
        and not change["lost"]
        and count["conceptual"] == 13
        and count["exact"] == 10
        and count["multi"] >= 6
    )


def explain(case, found, methods):
    """Follow each required section to the final eight. Skip methods that change nothing."""
    lines = []
    for i, fact in enumerate(case.facts):
        shown = None
        for method in methods:
            rows, hits = rank(found[method.pool][case.id], method)
            places = [
                (n, row)
                for n, row in enumerate(rows, 1)
                if section(row) == fact.section
                and all(
                    row["start_offset"] <= s.start < s.end <= row["end_offset"] for s in fact.spans
                )
            ]
            chosen = {hit["id"] for hit in hits}
            detail = "; ".join(
                f"fused {n}, vector {r['dense_rank']}, keyword {r['lexical_rank']}, "
                f"{'kept' if r['id'] in chosen else 'dropped'}"
                for n, r in places
            )
            if detail == shown:
                continue
            shown = shown or detail
            lines.append(
                f"{case.id} fact {i + 1} #{fact.section[1]} · {method.name}: {detail or 'absent'}"
            )
    return lines


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    if not os.getenv("SOURCEBOUND_TEST_DATABASE_URL"):
        raise SystemExit("Set SOURCEBOUND_TEST_DATABASE_URL to a migrated test database")
    os.environ["SOURCEBOUND_DATABASE_URL"] = os.environ["SOURCEBOUND_TEST_DATABASE_URL"]
    dev, pages = load_development(), read_pages()
    dev.verify(pages)
    reviewed = approved(dev, DATA / "reviews.json")
    encoder = load_saved(dev, pages)
    revision = INDEXES[PREFERRED]
    methods = (REFERENCE, *EXPERIMENTS)
    with connect() as db, db.transaction(force_rollback=True):
        if prepare(pages, encoder).revision != revision or stage(db, pages, encoder) != revision:
            raise ValueError("The saved pages do not match the Gemini index")
        if check_literals(db) != 16:
            raise ValueError("Literal checks failed")
        found, times = {}, {}
        for pool in sorted({m.pool for m in methods}):
            found[pool], times[pool] = collect(db, dev, encoder, revision, pool)
    results = {m.name: evaluate(dev, reviewed, found[m.pool], m, revision) for m in methods}
    reference = results[REFERENCE.name]
    published = json.loads(SCORES.read_text(encoding="utf8"))["methods"]["hybrid"]
    if reference["overall"] != published["overall"] or any(
        reference["by_kind"][kind] != published["by_kind"][kind] for kind in KINDS[:3]
    ):
        raise SystemExit("The reference doesn't match the published hybrid scores")
    save(OUT / "reference.json", {**reference, "search_ms": times[POOL]})
    summary = {}
    print(
        f"{'Method':<15} {'All':>5} {'Concept':>8} {'Exact':>6} {'Multi':>6} {'ms':>6} {'Bytes':>6}"
    )
    for m in methods:
        result, change = results[m.name], compare(reference, results[m.name])
        kinds = [result["by_kind"][k]["complete_count"] for k in KINDS[:3]]
        verdict = m is not REFERENCE and promotable(result, change)
        summary[m.name] = {
            **change,
            "covered": len(result["covered"]),
            "by_kind": dict(zip(KINDS[:3], kinds, strict=True)),
            "search_ms": round(times[m.pool], 2),
            "median_context_bytes": result["median_context_bytes"],
            "meets_rule": verdict,
        }
        print(
            f"{m.name:<15} {len(result['covered']):>5} {kinds[0]:>8} {kinds[1]:>6} {kinds[2]:>6} "
            f"{times[m.pool]:>6.1f} {result['median_context_bytes']:>6.0f}"
            f"  gained {', '.join(change['gained']) or '-'} · lost {', '.join(change['lost']) or '-'}"
            f"{' · meets the rule' if verdict else ''}"
        )
    save(OUT / "experiments.json", summary)
    misses = [
        case
        for case in dev.cases
        if case.id in reviewed and case.expected == "answer" and case.id not in reference["covered"]
    ]
    for case in misses:
        print("\n".join(explain(case, found, methods)))


if __name__ == "__main__":
    main()
