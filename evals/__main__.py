"""Run only the development benchmark. Provider keys and private data are unnecessary."""

import argparse
import json
import os
from pathlib import Path

from pgvector import Vector

from ingestion.corpus import COMMIT, ROOT, SETTINGS, digest
from ingestion.encoders import FIXTURE
from ingestion.pilot import check_literals
from ingestion.store import candidates, connect, prepare, select_hits, stage
from retrieval.indexes import INDEXES

from .dataset import HERE, REVISION, approved, load_development, verify_manifest
from .frozen import load_encoder, metadata, read_pages, refresh
from .scoring import METHODS, ScopeLeak, enforce, summarize, trace, validate_baseline

BASELINE = HERE / "baseline.json"


def run(db, dev, pages, encoder, *, expected=REVISION):
    if dev.split != "development":
        raise ValueError("Development only")
    if check_literals(db) != 16:
        raise ValueError("Literal checks failed")
    revision = stage(db, pages, encoder)
    if revision != expected:
        raise ValueError("Unexpected staged revision")
    # On a warm database verify that cached passage vectors really match the frozen inputs.
    index = prepare(pages, encoder)
    stored = db.execute(
        """select p.id,p.input_hash,e.embedding from passages p join embeddings e
                    using (encoder,input_hash) where p.revision=%s""",
        (revision,),
    ).fetchall()
    if {r["id"]: r["input_hash"] for r in stored} != {r[0]: r[-1] for r in index.rows}:
        raise ValueError("Database passage set differs from frozen input")
    for row in stored:
        value = index.inputs[row["input_hash"]]
        if row["embedding"] != Vector(encoder.embed([value])[0]):
            raise ValueError("Database vector differs from frozen input")
    passages = {p.id: p for page in pages for p in page.passages}
    traces = []
    for case in dev.cases:
        for method in METHODS:
            rows = candidates(
                db, case.question, encoder, scope=case.scope, candidate=revision, method=method
            )
            for row in rows:
                pinned = passages.get(row["id"])
                if pinned is None or (
                    row["source"],
                    row["anchor"],
                    row["start_offset"],
                    row["end_offset"],
                    row["body"],
                ) != (pinned.source, pinned.anchor, pinned.start, pinned.end, pinned.body):
                    raise ScopeLeak(f"Unexpected passage for {case.id} in {method}")
            traces.append(trace(case, method, rows, select_hits(rows), revision))
    return traces


def report(dev, split, reviewed, traces, *, encoder=FIXTURE):
    scored = sorted(c.id for c in dev.cases if c.expected == "answer" and c.id in reviewed)
    return {
        "schema": 1,
        "source_commit": COMMIT,
        "revision": INDEXES[encoder],
        "split_id": split["split_id"],
        "encoder": encoder,
        "encoder_code": metadata()["encoder_code"],
        "tokenizer": SETTINGS["tokenizer"],
        "ranking": {
            "branch_limit": 16,
            "rrf_constant": 60,
            "top_k": 8,
            "lexical": "English plus symbols",
            "reserve_literal": True,
        },
        "retriever_hash": digest(
            *[
                p.read_text(encoding="utf8")
                for p in [
                    ROOT / "ingestion/store.py",
                    ROOT / "retrieval/ranking.py",
                    ROOT / "retrieval/corpus.py",
                    *sorted((ROOT / "supabase/migrations").glob("*.sql")),
                ]
            ]
        ),
        "approved_ids": sorted(reviewed),
        "approved_count": len(reviewed),
        "scored_ids": scored,
        "development_count": len(dev.cases),
        "approved_answerable": len(scored),
        "methods": summarize(traces, reviewed),
    }


def save(path: Path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf8")


def remove_scope_for_test(db):
    """Mutate only the current rollback-only transaction in the test database."""
    definition = db.execute(
        """select pg_get_functiondef(oid) as ddl from pg_proc
           where pronamespace='sourcebound'::regnamespace and proname='hybrid_candidates'"""
    ).fetchone()["ddl"]
    condition = "and p.source = any(pages)"
    if definition.count(condition) != 1:
        raise ValueError("Expected exactly one scope predicate")
    db.execute(definition.replace(condition, ""))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run", "baseline", "refresh", "scope-control"])
    args = parser.parse_args()
    dev = load_development()
    split = verify_manifest(dev)
    if args.command == "refresh":
        refresh()
        return
    pages = read_pages()
    dev.verify(pages)
    encoder = load_encoder(dev, pages)
    reviewed = approved(dev, HERE / "reviews.json")
    if not os.getenv("SOURCEBOUND_TEST_DATABASE_URL"):
        parser.error("Set SOURCEBOUND_TEST_DATABASE_URL to a migrated test database")
    os.environ["SOURCEBOUND_DATABASE_URL"] = os.environ["SOURCEBOUND_TEST_DATABASE_URL"]
    with connect() as db, db.transaction(force_rollback=True):
        if args.command == "scope-control":
            remove_scope_for_test(db)
        traces = run(db, dev, pages, encoder)
    if args.command == "scope-control":
        parser.error("Broken filter was not detected")
    current = report(dev, split, reviewed, traces)
    save(ROOT / "data/retrieval-traces.json", traces)
    save(ROOT / "data/retrieval-report.json", current)
    if BASELINE.exists():
        enforce(json.loads(BASELINE.read_text(encoding="utf8")), current)
    if args.command == "baseline":
        if BASELINE.exists():
            parser.error("The baseline already exists. Review and version changes separately.")
        if current["approved_answerable"] != 30:
            parser.error(
                "All 30 answerable labels need human approval before fixing regression limits"
            )
        validate_baseline(current)
        save(BASELINE, current)
    print(f"{len(traces)} searches, 16 literal checks, zero scope leaks.")
    print(f"{len(reviewed)}/40 reviewed and approved. Scores use approved answerable cases only.")
    for method, summary in current["methods"].items():
        print(method, summary["overall"])


if __name__ == "__main__":
    main()
