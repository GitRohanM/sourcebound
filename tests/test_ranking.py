"""Ranking experiments are pure functions of one frozen candidate list."""

import pytest

from evals.ranking import (
    EXPERIMENTS,
    REFERENCE,
    Method,
    cap,
    compare,
    fuse,
    promotable,
    rank,
    spread,
)
from evals.scoring import metrics


def row(key, anchor, *, dense=None, lexical=None, symbol=None, matched=(), at=0):
    ranks = {"dense_rank": dense, "lexical_rank": lexical, "symbol_rank": symbol}
    return {
        "id": key,
        "source": "page",
        "anchor": anchor,
        "body": f"text {key}",
        "start_offset": at,
        "end_offset": at + 5,
        "matched": list(matched),
        "score": sum(1 / (60 + r) for r in ranks.values() if r),
        **ranks,
    }


def ids(rows):
    return [r["id"] for r in rows]


def test_each_experiment_changes_one_setting():
    fields = ("vector_weight", "pool", "spread_ties", "per_section")
    for method in EXPERIMENTS:
        assert sum(getattr(method, f) != getattr(REFERENCE, f) for f in fields) == 1


def test_vector_weight_moves_a_strong_vector_match_past_weak_agreement():
    rows = fuse([row("a", "x", dense=16, lexical=16), row("b", "y", dense=1)], REFERENCE)
    assert ids(rows) == ["a", "b"]
    assert ids(fuse(rows, Method("w", vector_weight=2))) == ["a", "b"]
    assert ids(fuse(rows, Method("w", vector_weight=9))) == ["b", "a"]
    assert ids(rank(rows, REFERENCE)[0]) == ["a", "b"]


def test_spreading_reorders_only_equal_scores():
    rows = [
        row("a", "x", dense=1),
        row("b", "x", dense=2),
        row("c", "y", lexical=2),
        row("d", "z", dense=3),
    ]
    assert ids(spread(rows)) == ["a", "c", "b", "d"]


def test_a_section_limit_defers_extra_results_and_drops_none():
    rows = [row(k, a, dense=i) for i, (k, a) in enumerate(["ax", "bx", "cx", "dy"], 1)]
    assert ids(cap(rows, 1)) == ["a", "d", "b", "c"]
    assert ids(cap(rows, 2)) == ["a", "b", "d", "c"]


@pytest.mark.parametrize("method", [REFERENCE, *EXPERIMENTS], ids=lambda m: m.name)
def test_every_method_keeps_the_exact_identifier_and_eight_results(method):
    rows = [row(f"{i:02}", f"s{i}", dense=i, lexical=i, at=i * 10) for i in range(1, 13)]
    rows.append(row("exact", "flag", symbol=1, matched=["--reload"], at=500))
    rows = fuse(rows, REFERENCE)
    hits = rank(rows, method)[1]
    assert len(hits) == 8 and "exact" in ids(hits)


def test_the_promotion_rule_rejects_any_lost_question():
    kinds = {"conceptual": 13, "exact": 10, "multi": 6}

    def result(**changes):
        counts = {**kinds, **changes}
        return {
            "covered": [f"{k}{i}" for k, n in counts.items() for i in range(n)],
            "by_kind": {k: {**metrics([]), "complete_count": n} for k, n in counts.items()},
        }

    reference = result(multi=5)
    better = result()
    assert promotable(better, compare(reference, better))
    assert not promotable(better, {"gained": ["a", "b"], "lost": ["c"]})
    assert not promotable(result(conceptual=12, multi=7), {"gained": [], "lost": []})
    assert not promotable(reference, compare(reference, reference))
