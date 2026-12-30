"""Database operations. Never hold a transaction while waiting for an encoder."""

import math
import os
from dataclasses import dataclass
from itertools import batched

import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from retrieval.encoders import BATCH, DIM, unit_vector
from retrieval.ranking import select_hits

from .corpus import COMMIT, SETTINGS, TOKEN, digest, symbols


def connect():
    db = psycopg.connect(
        os.environ["SOURCEBOUND_DATABASE_URL"],
        autocommit=True,
        connect_timeout=5,
        row_factory=dict_row,
    )
    db.execute("set search_path = sourcebound, extensions, public")
    register_vector(db)
    return db


def active(db):
    row = db.execute("select revision from active").fetchone()
    return row["revision"] if row else None


@dataclass
class Index:
    revision: str
    settings: dict
    rows: list
    inputs: dict

    def estimate(self):
        return {
            "revision": self.revision,
            "passages": len(self.rows),
            "unique_inputs": len(self.inputs),
            "document_batches_cold": math.ceil(len(self.inputs) / BATCH),
            "approximate_tokens": sum(len(TOKEN.findall(t)) for t in self.inputs.values()),
            "raw_vector_bytes": len(self.inputs) * (4 * DIM + 8),
        }


def prepare(pages, encoder):
    if not pages or len({p.source for p in pages}) != len(pages):
        raise ValueError("Empty or duplicate page set")
    settings = {**SETTINGS, "dimension": DIM, "encoder": encoder.name}
    rows, inputs = [], {}
    for page in pages:
        if not page.passages:
            raise ValueError(f"No passages for {page.source}")
        for p in page.passages:
            if p.source != page.source or page.article[p.start : p.end] != p.body:
                raise ValueError("Bad passage mapping")
            formatted = encoder.document(page.title, p.body)
            key = encoder.key(formatted)
            inputs[key] = formatted
            rows.append(
                (
                    p.id,
                    p.source,
                    p.heading,
                    p.anchor,
                    p.start,
                    p.end,
                    p.body,
                    digest(p.body),
                    symbols(p.body),
                    encoder.name,
                    key,
                )
            )
    revision = digest(
        COMMIT, settings, sorted((p.source, p.content_hash) for p in pages), sorted(inputs)
    )
    return Index(revision, settings, rows, inputs)


def stage(db, pages, encoder):
    """Publishable revisions are immutable. A cache entry may survive a failed stage."""
    index = prepare(pages, encoder)
    rev = index.revision
    if db.execute("select 1 from revisions where id=%s", (rev,)).fetchone():
        return rev
    cached = db.execute(
        "select input_hash from embeddings where encoder=%s and input_hash=any(%s)",
        (encoder.name, list(index.inputs)),
    ).fetchall()
    missing = sorted(index.inputs.keys() - {r["input_hash"] for r in cached})
    for keys in batched(missing, BATCH):
        vectors = encoder.embed([index.inputs[k] for k in keys])
        with db.transaction(), db.cursor() as cur:
            cur.executemany(
                "insert into embeddings values (%s,%s,%s) on conflict do nothing",
                [
                    (encoder.name, key, Vector(unit_vector(vec)))
                    for key, vec in zip(keys, vectors, strict=True)
                ],
            )
    with db.transaction(), db.cursor() as cur:
        cur.execute(
            "insert into revisions (id,source_commit,encoder,settings) values (%s,%s,%s,%s) "
            "on conflict do nothing",
            (rev, COMMIT, encoder.name, Jsonb(index.settings)),
        )
        if not cur.rowcount:  # concurrent importer committed the identical immutable revision
            return rev
        cur.executemany(
            "insert into documents values (%s,%s,%s,%s,%s,%s)",
            [(rev, p.source, p.url, p.title, p.content_hash, p.article) for p in pages],
        )
        cur.executemany(
            """
            insert into passages (revision,id,source,heading,anchor,start_offset,end_offset,
                                  body,content_hash,symbols,encoder,input_hash)
            values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
            [(rev, *row) for row in index.rows],
        )
        check = cur.execute(
            """
            select count(distinct source) as docs, count(*) as chunks,
                   bool_and(substr(article,start_offset+1,end_offset-start_offset)=body) as valid
            from passages join documents using (revision,source) where revision=%s
        """,
            (rev,),
        ).fetchone()
        if check != {"docs": len(pages), "chunks": len(index.rows), "valid": True}:
            raise ValueError("Incomplete revision")
    return rev


def publish(db, revision, *, expected):
    """Compare-and-swap after qualification. Never undo a concurrent publication."""
    with db.transaction():
        db.execute("lock table active in exclusive mode")
        if active(db) != expected:
            raise ValueError("Active revision changed during staging")
        db.execute(
            "insert into active (revision) values (%s) "
            "on conflict (singleton) do update set revision=excluded.revision",
            (revision,),
        )


def cache_key(kind, revision, scope, config, inputs):
    if kind == "evaluation":
        required = {"split", "case", "code", "prompt", "encoder", "retriever", "generator", "judge"}
        if missing := required.difference(config):
            raise ValueError(f"Incomplete evaluation configuration: {sorted(missing)}")
    return digest(kind, revision, sorted(set(scope)), config, inputs)


def cache_get(db, kind, rev, key):
    row = db.execute(
        """select payload from result_cache
        where kind=%s and revision=%s and key_hash=%s and expires_at>now()""",
        (kind, rev, key),
    ).fetchone()
    return row["payload"] if row else None


def cache_put(db, kind, rev, key, payload, *, approved=False):
    if not approved:
        raise ValueError("Only approved inputs and replay bundles can be cached")
    with db.transaction():
        db.execute("delete from result_cache where expires_at<=now()")
        db.execute(
            """insert into result_cache values (%s,%s,%s,%s,now()+%s::interval)
            on conflict (kind,revision,key_hash) do update set
            payload=excluded.payload, expires_at=excluded.expires_at""",
            (kind, rev, key, Jsonb(payload), "1 hour" if kind == "query" else "30 days"),
        )
        db.execute(
            """delete from result_cache where (kind,revision,key_hash) in
            (select kind,revision,key_hash from result_cache where kind=%s
             order by expires_at desc,revision,key_hash offset 1000)""",
            (kind,),
        )


def candidates(
    db,
    question,
    encoder,
    *,
    scope=None,
    expected=None,
    candidate=None,
    approved=False,
    method="hybrid",
):
    """Expose scoped branch ranks for diagnostics before overlap removal and top-eight selection."""
    if method not in ("vector", "lexical", "hybrid"):
        raise ValueError("Unknown search method")
    rev = candidate or active(db)
    if not rev or (expected is not None and expected != rev):
        raise ValueError("Missing or stale revision")
    if not question.strip():
        raise ValueError("Empty question")
    docs = db.execute(
        """select d.source, r.encoder from documents d
        join revisions r on d.revision=r.id where r.id=%s""",
        (rev,),
    ).fetchall()
    if not docs or docs[0]["encoder"] != encoder.name:
        raise ValueError("Unknown revision or incompatible encoder")
    available = {d["source"] for d in docs}
    pages = sorted(available if scope is None else set(scope))
    if not available.issuperset(pages):
        raise ValueError("Unknown page in scope")
    if not pages:
        return []
    vec = None
    if method != "lexical":
        query = encoder.query(question)
        key = cache_key("query", rev, pages, [encoder.name, DIM, "retrieval_query"], query)
        values = cache_get(db, "query", rev, key) if approved else None
        if values is None:
            values = encoder.embed([query], query=True)[0]
            if approved:
                cache_put(db, "query", rev, key, values, approved=approved)
        vec = Vector(unit_vector(values))
    # Empty text and symbols disable both non-vector branches during the vector ablation.
    text = "" if method == "vector" else question
    rows = db.execute(
        "select * from hybrid_candidates(%s,%s,%s,%s,%s)",
        (rev, pages, text, symbols(text, query=True), vec),
    ).fetchall()
    return [{"revision": rev, **r} for r in rows]


def search(
    db,
    question,
    encoder,
    *,
    scope=None,
    expected=None,
    candidate=None,
    approved=False,
    lexical_only=False,
):
    """Use candidate only for offline pilot runs. New queries resolve the active revision."""
    return select_hits(
        candidates(
            db,
            question,
            encoder,
            scope=scope,
            expected=expected,
            candidate=candidate,
            approved=approved,
            method="lexical" if lexical_only else "hybrid",
        )
    )
