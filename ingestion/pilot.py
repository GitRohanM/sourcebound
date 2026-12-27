"""Measure starter section hits, never generated-answer quality."""

from time import perf_counter

from .corpus import MANIFEST, ROOT, symbols
from .store import prepare, search, stage


def check_literals(db):
    sql = (ROOT / "supabase/tests/Sourcebound-search-checks.sql").read_text(encoding="utf-8")
    rows = db.execute(sql).fetchall()
    for r in rows:
        query = symbols(r["needle"], query=True)
        hit = bool(set(query).intersection(symbols(r["passage"])))
        if not r["literal_pass"] or hit != r["expected"]:
            raise ValueError(f"Literal regression in fixture {r['id']}")
    if len(rows) != 16:
        raise ValueError("Incomplete SQL fixture")
    return len(rows)


def run_pilot(db, pages, encoder):
    before = encoder.calls
    revision = stage(db, pages, encoder)
    indexed = encoder.calls
    repeated = stage(db, pages, encoder)
    repeat_calls = encoder.calls - indexed
    if repeated != revision or repeat_calls:
        raise RuntimeError("Unchanged import did not reuse the index")
    cases = []
    for case in MANIFEST["cases"]:
        started = perf_counter()
        hits = search(db, case["question"], encoder, scope=case["scope"], candidate=revision)
        if not hits or any(h["revision"] != revision for h in hits):
            raise RuntimeError("Missing or stale pilot results")
        if case["scope"] is not None and any(h["source"] not in case["scope"] for h in hits):
            raise RuntimeError("Scope leak")
        required = case["evidence"] + case.get("partial_evidence", [])
        ranks = []
        for target in required:
            rank = next(
                (
                    i
                    for i, h in enumerate(hits, 1)
                    if (h["source"], h["heading"]) == (target["source"], target["section"])
                ),
                None,
            )
            ranks.append(rank)
        cases.append(
            {
                "id": case["id"],
                "section_ranks": ranks,
                "latency_ms": round(1000 * (perf_counter() - started), 2),
                "top8": [
                    {
                        k: h[k]
                        for k in (
                            "id",
                            "source",
                            "anchor",
                            "dense_rank",
                            "lexical_rank",
                            "symbol_rank",
                            "matched",
                            "score",
                        )
                    }
                    for h in hits
                ],
            }
        )
    eligible = [
        r for c, r in zip(MANIFEST["cases"], cases, strict=True) if c["expected"] == "answer"
    ]
    complete = sum(bool(c["section_ranks"]) and all(c["section_ranks"]) for c in eligible)
    size = db.execute("""select sum(pg_total_relation_size(oid)) as bytes from pg_class
        where relnamespace='sourcebound'::regnamespace and relkind='r'""").fetchone()
    return {
        **prepare(pages, encoder).estimate(),
        "encoder": encoder.name,
        "pages": len(pages),
        "import_calls": indexed - before,
        "repeat_import_calls": repeat_calls,
        "query_calls": encoder.calls - indexed,
        "schema_bytes_including_indexes_and_prior_revisions": int(size["bytes"]),
        "complete_at_8": complete,
        "answerable": len(eligible),
        "passed": complete == len(eligible) == 6 and all(all(c["section_ranks"]) for c in cases),
        "cases": cases,
    }
