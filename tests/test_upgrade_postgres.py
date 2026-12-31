"""Rehearse the upgrade of a running private version, then going back, in a throwaway database."""

import asyncio
import os
from uuid import uuid4

import psycopg
import pytest
from pgvector.psycopg import register_vector
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

from apps.api.database import Store
from ingestion.corpus import ROOT
from ingestion.store import active, publish, stage
from retrieval.encoders import Encoder
from scripts import db_release
from scripts.beta import issue
from scripts.index_release import Snapshot

pytestmark = pytest.mark.postgres
CAPS = 12, 150_000
MIGRATIONS = sorted((ROOT / "supabase/migrations").glob("*.sql"))
HOLDS = next(p for p in MIGRATIONS if p.name.endswith("_beta_holds.sql"))
API_ROLE = "-c role=sourcebound_api"


@pytest.fixture
def fresh():
    url = os.getenv("SOURCEBOUND_EMPTY_DATABASE_URL")
    if not url:
        pytest.skip("Set SOURCEBOUND_EMPTY_DATABASE_URL to a disposable database")
    name = "upgrade_" + uuid4().hex[:12]
    with psycopg.connect(url, autocommit=True) as server:
        server.execute(f"create database {name}")
        try:
            yield make_conninfo(url, dbname=name)
        finally:
            server.execute(f"drop database {name} with (force)")


def open_as(url, **options):
    db = psycopg.connect(url, autocommit=True, row_factory=dict_row, **options)
    db.execute("set search_path=sourcebound,extensions,pg_catalog")
    return db


def value(db, query, *params):
    return next(iter(db.execute(query, params).fetchone().values()))


def check_holds(url):
    async def check():
        store = Store(make_conninfo(url, options=API_ROLE), cache_queries=False)
        await store.pool.open()
        try:
            await store.check_holds()
        finally:
            await store.pool.close()

    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(check())


def test_the_holds_upgrade_keeps_usage_limits_and_the_way_back(fresh):
    with psycopg.connect(fresh, autocommit=True) as db:
        for path in MIGRATIONS[: MIGRATIONS.index(HOLDS)]:
            db.execute(path.read_text(encoding="utf8"))
    with open_as(fresh) as owner, open_as(fresh, options=API_ROLE) as api:

        def reserve():  # How the older API pays for a call.
            return value(api, "select beta_reserve(%s,%s,%s,%s)", who, *CAPS, 500)

        def left():
            row = api.execute("select * from beta_allowance(%s,%s,%s)", (who, *CAPS)).fetchone()
            return row["calls_remaining"]

        issue(owner, "upgrade-01", 3, 37_500, 7)
        who = value(owner, "select id from beta_testers")
        assert reserve() and left() == 2
        with pytest.raises(psycopg.errors.UndefinedFunction):
            check_holds(fresh)

        with psycopg.connect(fresh, autocommit=True) as db:
            db.execute(HOLDS.read_text(encoding="utf8"))
            db.execute((ROOT / "supabase/tests/release.sql").read_text(encoding="utf8"))
        check_holds(fresh)
        assert left() == 2
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            api.execute("select * from beta_holds")

        # The new API sets both remaining calls aside while the older one is still finishing.
        rid = uuid4()
        held = "select held_calls from beta_admit(%s,%s,%s,%s,2,2,9000,20000,90)"
        assert value(api, held, who, rid, *CAPS) == 2 and left() == 0
        charge = "select beta_charge(%s,%s,%s,%s,%s,500)"
        assert value(api, charge, who, rid, 1, *CAPS)
        # The older API can't see the hold, but nobody gets past the daily limit.
        assert reserve() and not reserve()
        assert not value(api, charge, who, rid, 2, *CAPS)

        # Going back means running the older API again. The counts and the table stay.
        owner.execute("update beta_holds set expires_at = now()")
        assert left() == 0 and not reserve()
        assert value(owner, "select sum(calls)::int from beta_usage") == 3
        assert value(owner, "select sum(calls)::int from daily_usage") == 3


def test_release_as_restricted_role_recovers_and_preserves_serving_pins(fresh, monkeypatch):
    sql = db_release.files()
    snapshot = Snapshot.load()
    target = snapshot.index.revision
    change = {
        **sql,
        "20990101000000_column.sql": "alter table sourcebound.documents add column note text;",
    }
    with open_as(fresh) as owner:
        for statement in sql.values():
            owner.execute(statement)
        owner.execute("set search_path=pg_catalog,sourcebound,extensions,pg_temp")
        register_vector(owner)
        old = stage(owner, snapshot.pages, Encoder())
        publish(owner, old, expected=None)
        owner.execute(db_release.enrollment_sql(sql, db_release.fingerprint(sql)))

    async def read_pin(revision):
        store = Store(make_conninfo(fresh, options=API_ROLE), revision=revision)
        await store.pool.open()
        try:
            docs, _ = await store.catalog()
            assert docs.revision == revision
        finally:
            await store.pool.close()

    def pinned(api, previous, *, restoring):
        assert api == "https://api.example.org" and previous == old
        assert restoring is None

    monkeypatch.setattr(db_release, "check_pinned", pinned)
    with open_as(fresh, options="-c role=sourcebound_release") as db:
        register_vector(db)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("select * from beta_testers")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("delete from release_migrations")
        with pytest.raises(psycopg.errors.RaiseException):
            db.execute("select release_column('bad','bad','beta_testers','leak','text')")
        assert db_release.release(db, change, snapshot, apply=False) == (1, True)
        assert active(db) == old
        assert db_release.history(db) == db_release.hashes(sql)

        def moved():
            # GitHub can take seconds to answer. Live questions have to keep working meanwhile.
            with open_as(fresh, options=API_ROLE) as live:
                live.execute("set statement_timeout = '1s'")
                assert live.execute("select * from ready_documents").fetchall()
                query = "select * from api_search(%s,%s,%s,%s,null)"
                assert live.execute(query, (old, ["body"], "request body", [])).fetchall()
            raise db_release.Blocked("new main")

        def untouched():
            assert active(db) == old and db_release.history(db) == db_release.hashes(sql)
            assert not db.execute("select id from revisions where id=%s", (target,)).fetchone()
            assert not db.execute(
                """select 1 from information_schema.columns
                   where table_schema='sourcebound' and column_name='note'"""
            ).fetchone()

        released = {"apply": True, "api": "https://api.example.org"}
        with pytest.raises(db_release.Blocked, match="new main"):
            db_release.release(db, change, snapshot, **released, check_head=moved)
        untouched()

        # Fail at the very last check, after everything has been written.
        checked = []

        def broken(connection):
            checked.append(active(connection))
            if len(checked) == 2:
                raise db_release.Blocked("grants")

        with monkeypatch.context() as patch:
            patch.setattr(db_release, "validate_grants", broken)
            with pytest.raises(db_release.Blocked, match="grants"):
                db_release.release(db, change, snapshot, **released)
        assert checked == [old, target]
        untouched()
        assert db_release.release(db, change, snapshot, **released) == (1, True)
        assert active(db) == target
        assert db_release.release(db, change, snapshot, apply=True) == (0, False)
        assert db_release.history(db) == db_release.hashes(change)
        assert value(db, "select count(*) from documents where note is not null") == 0
        assert snapshot.encoder.calls == 0

    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(read_pin(old))
        runner.run(read_pin(target))
        with pytest.raises(RuntimeError, match="No published corpus"):
            runner.run(read_pin("0" * 64))


@pytest.mark.parametrize(
    ("version", "name", "edit", "accepted"),
    [
        # Supabase's dashboard tools record their own time instead of the file's.
        ("20261231053823", "beta_holds", "", True),
        ("20261231000000", "beta_holds", "", True),
        ("20261231053823", "beta_holds", "-- changed later", False),
        ("20261231053823", "other_name", "", False),
        ("20261231053823", None, None, False),
    ],
)
def test_enrollment_accepts_another_version_only_for_the_same_sql(
    fresh, version, name, edit, accepted
):
    sql = db_release.files()
    receipt = db_release.enrollment_sql(sql, db_release.fingerprint(sql))
    with psycopg.connect(fresh, autocommit=True) as owner:
        for statement in sql.values():
            owner.execute(statement)
        owner.execute("create schema supabase_migrations")
        owner.execute(
            """create table supabase_migrations.schema_migrations
               (version text primary key, statements text[], name text)"""
        )
        body = None if edit is None else [sql[HOLDS.name] + edit]
        owner.execute(
            "insert into supabase_migrations.schema_migrations values (%s,%s,%s)",
            (version, body, name),
        )
        if accepted:
            owner.execute(receipt)
        else:
            with pytest.raises(psycopg.errors.RaiseException, match=version):
                owner.execute(receipt)
            owner.execute("rollback")
        count = owner.execute("select count(*) from sourcebound.release_migrations").fetchone()[0]
        assert count == (len(sql) if accepted else 0)


def test_readiness_fails_when_the_api_lost_a_grant(fresh):
    with psycopg.connect(fresh, autocommit=True) as db:
        for path in MIGRATIONS:
            db.execute(path.read_text(encoding="utf8"))
        check_holds(fresh)
        db.execute(
            "revoke execute on function sourcebound.beta_release(uuid,uuid) from sourcebound_api"
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            check_holds(fresh)
