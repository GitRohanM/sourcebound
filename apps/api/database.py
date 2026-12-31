"""Read-only search sessions. Each database operation returns its lease before inference."""

from dataclasses import dataclass
from time import monotonic

from pgvector import Vector
from pgvector.psycopg import register_vector_async
from psycopg.errors import InsufficientPrivilege
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from retrieval.corpus import digest, symbols
from retrieval.encoders import FIXTURE, Encoder, unit_vector
from retrieval.ranking import select_hits

from .contracts import Document, Documents, Feedback, Passage, Query
from .starters import PUBLIC

HOLDS = (
    "beta_admit(uuid,uuid,int,int,int,int,int,int,int)",
    "beta_charge(uuid,uuid,int,int,int,int)",
    "beta_release(uuid,uuid)",
)


@dataclass(frozen=True)
class Scope:
    revision: str
    pages: tuple[str, ...]
    encoder: str


def cache_key(scope, text):
    return digest(
        scope.revision,
        scope.pages,
        scope.encoder,
        "retrieval_query",
        Encoder(scope.encoder).query(text),
    )


def is_starter(query, text):
    """Only an unchanged public question without history may reuse a saved vector."""
    return not query.history and text == query.question and text in PUBLIC


async def configure(conn):
    await conn.execute("set role sourcebound_api")
    await conn.execute("set search_path = sourcebound, extensions, pg_catalog")
    await conn.execute("set statement_timeout = '3s'")
    await register_vector_async(conn)


class Store:
    def __init__(self, url, *, cache_queries=True, revision=None):
        self.cache_queries = cache_queries
        self.revision = revision
        self.pool = AsyncConnectionPool(
            url,
            open=False,
            min_size=0,
            max_size=3,
            timeout=2,
            kwargs={"autocommit": True, "row_factory": dict_row, "connect_timeout": 3},
            configure=configure,
        )
        self.cache = {}

    async def catalog(self) -> tuple[Documents, str]:
        async with self.pool.connection() as conn, conn.transaction():
            if self.revision:
                # Set only for this read. A pooled connection must never leak its pin.
                await conn.execute(
                    "select set_config('sourcebound.revision', %s, true)", (self.revision,)
                )
            rows = await (
                await conn.execute("select * from ready_documents order by id")
            ).fetchall()
        if not rows:
            raise RuntimeError("No published corpus")
        encoder = rows[0]["encoder"]
        revision = rows[0]["revision"]
        docs = [
            Document(id=r["id"], title=r["title"], url=r["url"], chunks=r["chunks"]) for r in rows
        ]
        return Documents(revision=revision, documents=docs), encoder

    async def reserve(self, calls, tokens, cost):
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    "select reserve_call(%s,%s,%s) as allowed", (calls, tokens, cost)
                )
            ).fetchone()
        return row["allowed"]

    async def tester(self, token_hash):
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute("select beta_auth(%s) as tester", (token_hash,))
            ).fetchone()
        return row["tester"]

    async def allowance(self, tester, calls, tokens):
        async with self.pool.connection() as conn:
            return await (
                await conn.execute(
                    "select * from beta_allowance(%s,%s,%s)", (tester, calls, tokens)
                )
            ).fetchone()

    async def check_holds(self):
        """Raise unless this login can use the functions a live question needs."""
        async with self.pool.connection() as conn:
            # A missing function raises an error, and a missing grant returns false.
            row = await (
                await conn.execute(
                    """select bool_and(has_function_privilege('sourcebound.' || f, 'execute')) as ok
                       from unnest(%s::text[]) f""",
                    (list(HOLDS),),
                )
            ).fetchone()
        if not row["ok"]:
            raise InsufficientPrivilege("Missing a grant on the hold functions")

    async def admit(self, tester, request_id, caps, calls, want_calls, need, want, seconds):
        """Set capacity aside for one turn, or return None. This is not usage."""
        async with self.pool.connection() as conn:
            return await (
                await conn.execute(
                    "select * from beta_admit(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (tester, request_id, *caps, calls, want_calls, need, want, seconds),
                )
            ).fetchone()

    async def charge(self, tester, request_id, attempt, caps, cost):
        """Turn held capacity into usage. Each attempt number succeeds at most once."""
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    "select beta_charge(%s,%s,%s,%s,%s,%s) as allowed",
                    (tester, request_id, attempt, *caps, cost),
                )
            ).fetchone()
        return row["allowed"]

    async def release(self, tester, request_id):
        async with self.pool.connection() as conn:
            await conn.execute("select beta_release(%s,%s)", (tester, request_id))

    async def record(self, tester, request_id, outcome, elapsed, first, citations):
        async with self.pool.connection() as conn:
            await conn.execute(
                "select beta_record(%s,%s,%s,%s,%s,%s)",
                (tester, request_id, outcome, elapsed, first, citations),
            )

    async def feedback(self, tester, vote: Feedback):
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    "select beta_feedback(%s,%s,%s,%s) as saved",
                    (tester, vote.request_id, vote.helpful, vote.supported),
                )
            ).fetchone()
        return row["saved"]

    def saved_vector(self, scope, query: Query, text):
        """The vector this turn can reuse, or None. Uncertain counts as a miss."""
        if not (self.cache_queries and is_starter(query, text)):
            return None
        saved = self.cache.get(cache_key(scope, text))
        return saved[1] if saved and saved[0] > monotonic() else None

    async def vector(self, scope, text, cacheable, model):
        encoder = Encoder(scope.encoder)
        query = encoder.query(text)
        key = cache_key(scope, text)
        now = monotonic()
        cached = self.cache.get(key) if cacheable else None
        if cached and cached[0] > now:
            return cached[1]
        if scope.encoder == FIXTURE:
            values = encoder.embed([query], query=True)[0]
        else:
            values = await model.embed(scope.encoder, query)
        vector = Vector(unit_vector(values))
        if cacheable:
            if len(self.cache) >= 128:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = now + 3600, vector
        return vector

    async def retrieve(self, scope: Scope, query: Query, text, attempt, model, vector=None):
        """A vector found while planning is passed in, so its expiry cannot add a call."""
        if not scope.pages:
            return [], "none"
        cacheable = self.cache_queries and is_starter(query, text)
        try:
            vec = vector if vector is not None else await self.vector(scope, text, cacheable, model)
        except (ValueError, RuntimeError, TimeoutError):
            vec = None
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "select * from api_search(%s, %s, %s, %s, %s)",
                    (scope.revision, list(scope.pages), text, symbols(text, query=True), vec),
                )
            ).fetchall()
        if any(r["source"] not in scope.pages for r in rows):
            raise ValueError("Scope mismatch")
        result = []
        for rank, row in enumerate(select_hits(rows), 1):
            if row["id"] != digest(row["source"], row["anchor"], row["start_offset"], row["body"]):
                raise ValueError("Passage identity mismatch")
            result.append(
                Passage(
                    id=row["id"],
                    revision=scope.revision,
                    source=row["source"],
                    heading=row["heading"],
                    anchor=row["anchor"],
                    url=row["url"],
                    text=row["body"],
                    rank=rank,
                    attempt=attempt,
                    dense_rank=row["dense_rank"],
                    lexical_rank=row["lexical_rank"],
                    symbol_rank=row["symbol_rank"],
                    score=row["score"],
                    matched=row["matched"],
                )
            )
        return result, "hybrid" if vec is not None else "lexical"
