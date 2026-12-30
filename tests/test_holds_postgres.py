"""Overlapping turns on a disposable database. These need committed rows, then remove them."""

import asyncio
import os
from threading import Barrier, Thread
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from apps.api.database import Store
from scripts.beta import issue, revoke

pytestmark = pytest.mark.postgres
TODAY = "(now() at time zone 'UTC')::date"
CAPS = 12, 150_000
TURN = 3, 3, 9_000, 37_500


@pytest.fixture
def connect():
    url = os.getenv("SOURCEBOUND_EMPTY_DATABASE_URL")
    if not url:
        pytest.skip("Set SOURCEBOUND_EMPTY_DATABASE_URL to a disposable database")
    opened = []

    def new():
        conn = psycopg.connect(url, autocommit=True, row_factory=dict_row)
        conn.execute("set search_path=sourcebound,extensions,pg_catalog")
        if not opened:  # Other tests on this disposable database also use calls.
            conn.execute(f"delete from daily_usage where day={TODAY}")
        opened.append(conn)
        return conn

    yield new
    for conn in opened[1:]:
        conn.close()
    if opened:
        db = opened[0]
        people = "(select id from beta_testers where label like 'hold-%')"
        for table in ("beta_holds", "beta_usage"):
            db.execute(f"delete from {table} where tester in {people}")
        db.execute("delete from beta_testers where label like 'hold-%'")
        db.execute(f"delete from daily_usage where day={TODAY}")
        db.close()


def invite(db, *names, calls=3, tokens=37_500):
    ids = []
    for name in names:
        issue(db, "hold-" + name, calls, tokens, 7)
        row = db.execute("select id from beta_testers where label=%s", ("hold-" + name,)).fetchone()
        ids.append(row["id"])
    return ids


def admit(db, who, rid, *, caps=CAPS, turn=TURN, seconds=90):
    row = db.execute(
        "select * from beta_admit(%s,%s,%s,%s,%s,%s,%s,%s,%s)", (who, rid, *caps, *turn, seconds)
    ).fetchone()
    return row and (row["held_calls"], row["held_tokens"])


def charge(db, who, rid, attempt, cost=500, *, caps=CAPS):
    return db.execute(
        "select beta_charge(%s,%s,%s,%s,%s,%s) as ok", (who, rid, attempt, *caps, cost)
    ).fetchone()["ok"]


def balance(db, who, caps=CAPS):
    row = db.execute("select * from beta_allowance(%s,%s,%s)", (who, *caps)).fetchone()
    return row["calls_remaining"], row["tokens_remaining"], row["shared_exhausted"]


def spent(db):
    return db.execute(
        f"select coalesce(sum(calls),0)::int as n from daily_usage where day={TODAY}"
    ).fetchone()["n"]


def together(*actions):
    """Release every action at the same moment and collect the results in order."""
    barrier, results = Barrier(len(actions), timeout=10), [None] * len(actions)

    def run(i, action):
        barrier.wait()
        results[i] = action()

    threads = [Thread(target=run, args=item) for item in enumerate(actions)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert not any(thread.is_alive() for thread in threads)
    return results


def test_balance_reads_alone_let_two_turns_waste_the_last_capacity(connect):
    """The race this migration closes, with the shared pool holding one complete turn."""
    first, second = connect(), connect()
    a, b = invite(first, "a", "b")
    caps = 3, 150_000
    reads = together(lambda: balance(first, a, caps), lambda: balance(second, b, caps))
    assert reads == [(3, 37_500, False)] * 2  # Both turns appear to fit.

    def reserve(db, who):
        return db.execute("select beta_reserve(%s,3,150000,500) as ok", (who,)).fetchone()["ok"]

    granted = [reserve(db, who) for _ in range(3) for db, who in ((first, a), (second, b))]
    assert sum(granted) == 3 and max(sum(granted[::2]), sum(granted[1::2])) < 3
    assert spent(first) == 3  # Everything is used and neither turn could finish.


@pytest.mark.parametrize("caps", [(3, 150_000), (12, 45_000)], ids=["calls", "tokens"])
def test_only_one_of_two_simultaneous_turns_starts(caps, connect):
    first, second = connect(), connect()
    a, b = invite(first, "a", "b")
    turns = (first, a, uuid4()), (second, b, uuid4())
    held = together(*(lambda t=t: admit(*t, caps=caps) for t in turns))
    if caps[0] == 3:
        assert sorted(held, key=bool) == [None, (3, 37_500)]
    else:
        assert None in held  # 7,500 tokens cannot cover a turn.
    winner, loser = (0, 1) if held[0] else (1, 0)
    assert spent(first) == 0
    assert all(charge(*turns[winner], n, caps=caps) for n in (1, 2, 3))
    assert not charge(*turns[loser], 1, caps=caps)
    assert not charge(*turns[winner], 4, caps=caps)
    assert spent(first) == 3


def test_one_invitation_cannot_start_two_turns_at_once(connect):
    first, second = connect(), connect()
    [a] = invite(first, "a")
    held = together(lambda: admit(first, a, uuid4()), lambda: admit(second, a, uuid4()))
    assert sorted(held, key=bool) == [None, (3, 37_500)]


def test_an_attempt_is_charged_once_even_when_repeated_together(connect):
    first, second = connect(), connect()
    [a] = invite(first, "a")
    rid = uuid4()
    assert admit(first, a, rid) and admit(first, a, rid) is None
    results = together(lambda: charge(first, a, rid, 1), lambda: charge(second, a, rid, 1))
    assert sorted(results) == [False, True] and spent(first) == 1
    assert not charge(first, a, rid, 3) and charge(first, a, rid, 2)
    assert balance(first, a) == (0, 0, False)  # The third call is still set aside.


def test_release_returns_only_unused_capacity(connect):
    db = connect()
    a, b = invite(db, "a", "b")
    rid, caps = uuid4(), (3, 150_000)
    assert admit(db, a, rid, caps=caps) and balance(db, b, caps)[2]
    assert charge(db, a, rid, 1, caps=caps)
    for _ in range(2):
        db.execute("select beta_release(%s,%s)", (b, rid))  # Someone else's request
    assert balance(db, a, caps)[0] == 0
    for _ in range(2):
        db.execute("select beta_release(%s,%s)", (a, rid))
    assert balance(db, a, caps) == (2, 37_000, False)
    assert not charge(db, a, rid, 2, caps=caps) and admit(db, a, rid, caps=caps) is None
    assert spent(db) == 1


def test_an_abandoned_hold_expires_without_refunding_usage(connect):
    db = connect()
    [a] = invite(db, "a")
    rid = uuid4()
    assert admit(db, a, rid) and charge(db, a, rid, 1)
    assert admit(db, a, uuid4(), turn=(2, 2, 9_000, 37_500)) is None
    db.execute("update beta_holds set expires_at=now() where request_id=%s", (rid,))
    assert not charge(db, a, rid, 2) and balance(db, a) == (2, 37_000, False)
    assert admit(db, a, uuid4(), turn=(2, 2, 9_000, 37_500)) == (2, 37_000)
    assert spent(db) == 1


def test_a_hold_ends_with_its_utc_day(connect):
    db = connect()
    [a] = invite(db, "a")
    rid = uuid4()
    assert admit(db, a, rid)
    db.execute("update beta_holds set day=day-1 where request_id=%s", (rid,))
    assert not charge(db, a, rid, 1) and balance(db, a) == (3, 37_500, False)
    assert admit(db, a, uuid4()) == (3, 37_500)
    assert not db.execute("select from beta_holds where request_id=%s", (rid,)).fetchone()


def test_revocation_and_limits_apply_to_an_admitted_turn(connect):
    db = connect()
    a, b = invite(db, "a", "b")
    first, second = uuid4(), uuid4()
    assert admit(db, a, first) and admit(db, b, second)
    assert not charge(db, a, first, 1, 37_501) and not charge(db, a, first, 1, 0)
    assert revoke(db, "hold-a")
    assert not charge(db, a, first, 1) and admit(db, a, uuid4()) is None
    # An older worker can use held capacity, but never exceed the shared limit.
    assert db.execute("select beta_reserve(%s,1,150000,500) as ok", (b,)).fetchone()["ok"]
    assert not charge(db, b, second, 1, caps=(1, 150_000)) and spent(db) == 1


def test_a_turn_holds_what_is_left_and_rejects_invalid_requests(connect):
    db = connect()
    [a] = invite(db, "a", tokens=20_000)
    for turn in [(4, 4, 9_000, 37_500), (3, 3, 20_001, 37_500), (0, 3, 1, 1), (3, 2, 1, 1)]:
        assert admit(db, a, uuid4(), turn=turn) is None
    assert admit(db, a, uuid4(), seconds=0) is None and admit(db, a, None) is None
    assert admit(db, uuid4(), uuid4()) is None
    assert admit(db, a, uuid4(), turn=(2, 5, 9_000, 37_500)) == (3, 20_000)


def test_the_api_role_uses_functions_and_never_the_table(connect):
    db = connect()
    [a] = invite(db, "a")
    rid = uuid4()
    db.execute("set role sourcebound_api")
    assert admit(db, a, rid) and charge(db, a, rid, 1)
    db.execute("select beta_release(%s,%s)", (a, rid))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.execute("select * from sourcebound.beta_holds")
    db.execute("reset role")


def test_the_store_admits_charges_and_releases_one_turn(connect):
    db = connect()
    [a] = invite(db, "a")
    rid = uuid4().hex  # The API sends its request IDs in this form.

    async def turn():
        store = Store(os.environ["SOURCEBOUND_EMPTY_DATABASE_URL"])
        await store.pool.open()
        try:
            hold = await store.admit(a, rid, CAPS, 3, 3, 9_000, 37_500, 90)
            assert hold == {"held_calls": 3, "held_tokens": 37_500}
            assert await store.admit(a, uuid4().hex, CAPS, 3, 3, 9_000, 37_500, 90) is None
            assert await store.charge(a, rid, 1, CAPS, 700)
            assert not await store.charge(a, rid, 1, CAPS, 700)
            assert (await store.allowance(a, *CAPS))["calls_remaining"] == 0
            await store.release(a, rid)
            return await store.allowance(a, *CAPS)
        finally:
            await store.pool.close()

    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        left = runner.run(turn())
    assert (left["calls_remaining"], left["tokens_remaining"]) == (2, 36_800)
