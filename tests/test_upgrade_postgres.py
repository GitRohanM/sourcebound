"""Rehearse the upgrade of a running private version, then going back, in a throwaway database."""

import asyncio
import os
from uuid import uuid4

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

from apps.api.database import Store
from ingestion.corpus import ROOT
from scripts.beta import issue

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
