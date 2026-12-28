"""Rollback-only tests on a disposable, migrated PostgreSQL database."""

import hashlib
import os
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from scripts.beta import dashboard, issue, issue_cohort, revoke, snapshot

pytestmark = pytest.mark.postgres


@pytest.fixture
def db():
    url = os.getenv("SOURCEBOUND_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set SOURCEBOUND_TEST_DATABASE_URL for PostgreSQL tests")
    with (
        psycopg.connect(url, autocommit=True, row_factory=dict_row) as db,
        db.transaction(force_rollback=True),
    ):
        db.execute("set local search_path=sourcebound,extensions,pg_catalog")
        db.execute("delete from daily_usage where day=(now() at time zone 'UTC')::date")
        yield db


def lookup(db, code):
    return db.execute(
        "select beta_auth(%s) as id", (hashlib.sha256(code.encode()).hexdigest(),)
    ).fetchone()["id"]


def test_cohort_is_atomic_and_report_excludes_operator_and_unrated_failures(db):
    operator = lookup(db, issue(db, "operator-01", 3, 37500, 7))
    db.execute("select beta_record(%s,%s,'answered',1200,850,2)", (operator, uuid4()))
    issue(db, "taken-02", 3, 37500, 7)
    with pytest.raises(psycopg.errors.UniqueViolation):
        issue_cohort(db, "taken", 2)
    assert not db.execute("select from beta_testers where label='taken-01'").fetchone()

    members = issue_cohort(db, "wave", 3)
    assert [name for name, _ in members] == ["wave-01", "wave-02", "wave-03"]
    ids = [lookup(db, code) for _, code in members]
    assert None not in ids and len(set(ids)) == 3
    assert db.execute("select beta_reserve(%s,12,150000,500) as ok", (operator,)).fetchone()["ok"]
    db.execute("select beta_record(%s,%s,'timeout',53317,null,0)", (ids[0], uuid4()))
    response = uuid4()
    db.execute("select beta_record(%s,%s,'abstained',1600,null,0)", (ids[1], response))
    db.execute("select beta_feedback(%s,%s,true,null)", (ids[1], response))
    db.execute("select beta_feedback(%s,%s,false,null)", (ids[1], response))
    usage, testers, results = snapshot(db, "wave")
    assert usage["calls"] == 1 and usage["tokens"] == 500
    assert all((t["call_limit"], t["token_limit"]) == (3, 37500) for t in testers)
    assert len(testers) == 3
    assert results[0]["turns"] == 2 and results[0]["timeouts"] == 1
    assert results[0]["votes"] == 1 and results[0]["helpful"] == 0
    report = dashboard(usage, testers, results, cohort="wave")
    assert "operator-01" not in report and "taken-02" not in report
    assert "1 / 3" in report and "1 / 1 (100%)" in report and "Timeouts" in report
    assert report.count("1 / 2 (50%)") == 2  # One completion, one timeout
    assert "Pilot targets" in report and "Misses target" in report
    assert "0 / 1 (0%)" in report
    empty = dashboard(*snapshot(db, "empty"), cohort="empty")
    assert empty.count("No data") == 3
    assert "No turns" in empty and "Unrated" in empty and "0 / 0 (" not in empty
    assert all(code not in report for _, code in members)


def test_allowance_observes_reservations_without_exposing_other_testers(db):
    a, b = [lookup(db, code) for _, code in issue_cohort(db, "balance", 2)]
    tomorrow = db.execute("select (now() at time zone 'UTC')::date + 1 as day").fetchone()["day"]
    db.execute("insert into beta_usage values (%s, %s::date - 2, 3, 37500)", (a, tomorrow))
    db.execute("set local role sourcebound_api")

    def balance(who):
        return db.execute("select * from beta_allowance(%s,2,40000)", (who,)).fetchone()

    full = {
        "calls_remaining": 3,
        "tokens_remaining": 37500,
        "shared_exhausted": False,
        "resets_at": f"{tomorrow}T00:00:00Z",
    }
    assert balance(a) == balance(b) == full
    assert balance(uuid4()) is None
    assert db.execute("select beta_reserve(%s,2,40000,500) as ok", (a,)).fetchone()["ok"]
    assert balance(a) == {**full, "calls_remaining": 2, "tokens_remaining": 37000}
    assert balance(b) == full
    assert db.execute("select beta_reserve(%s,2,40000,1000) as ok", (b,)).fetchone()["ok"]
    assert balance(a)["shared_exhausted"] and balance(b)["shared_exhausted"]
    db.execute("reset role")
    assert snapshot(db)[0]["calls"] == 2
    revoke(db, "balance-01")
    db.execute("update beta_testers set expires_at=now() where id=%s", (b,))
    assert balance(a) is None and balance(b) is None


def test_shared_and_tester_budgets_are_atomic(db):
    first = issue(db, "tester-a", 2, 100, 7)
    second = issue(db, "tester-b", 4, 200, 7)
    assert len(first) == 43 and first != second
    db.execute("set local role sourcebound_api")
    a, b = lookup(db, first), lookup(db, second)
    assert a and b and a != b and lookup(db, "incorrect") is None

    def reserve(who, cost):
        return db.execute("select beta_reserve(%s,3,120,%s) as ok", (who, cost)).fetchone()["ok"]

    assert not reserve(a, 0)
    assert reserve(a, 60)
    assert not reserve(a, 41)  # individual tokens
    assert reserve(a, 40)
    assert not reserve(a, 1)
    assert not reserve(b, 21)  # global tokens
    assert reserve(b, 20)
    assert not reserve(b, 1)
    db.execute("reset role")
    summary, people, _ = snapshot(db)
    assert (summary["calls"], summary["tokens"]) == (3, 120)
    rows = {r["label"]: (r["calls"], r["tokens"]) for r in people}
    assert rows["tester-a"] == (2, 100) and rows["tester-b"] == (1, 20)
    # A new day has its own allowance. Revocation/expiry also block in-flight calls.
    db.execute("delete from daily_usage where day=(now() at time zone 'UTC')::date")
    db.execute("delete from beta_usage where tester in (%s,%s)", (a, b))
    assert reserve(a, 1) and reserve(a, 1) and not reserve(a, 1)
    assert reserve(b, 1) and not reserve(b, 1)
    db.execute("delete from daily_usage where day=(now() at time zone 'UTC')::date")
    assert revoke(db, "tester-b") and not revoke(db, "tester-b")
    db.execute("update beta_testers set expires_at=now() where id=%s", (a,))
    assert lookup(db, first) is None and lookup(db, second) is None
    assert not reserve(b, 1)
    db.execute("delete from beta_usage where tester=%s", (a,))
    assert not reserve(a, 1)


def test_feedback_ownership_privacy_and_dashboard(db):
    code = issue(db, "tester-a", 3, 37500, 7)
    owner = lookup(db, code)
    other = lookup(db, issue(db, "tester-b", 3, 37500, 7))
    rid = uuid4()
    db.execute("set local role sourcebound_api")
    db.execute("select beta_record(%s,%s,'answered',1200,850,2)", (owner, rid))

    def vote(who, req, helpful, supported):
        return db.execute(
            "select beta_feedback(%s,%s,%s,%s) as ok", (who, req, helpful, supported)
        ).fetchone()["ok"]

    assert not vote(other, rid, True, True)
    assert not vote(owner, uuid4(), True, True)
    assert vote(owner, rid, False, None)
    assert vote(owner, rid, True, False)
    refused = uuid4()
    db.execute("select beta_record(%s,%s,'abstained',200,null,0)", (owner, refused))
    assert not vote(owner, refused, True, True)
    assert vote(owner, refused, True, None)
    for table in ("beta_testers", "beta_responses", "beta_usage"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute(f"select * from sourcebound.{table}")
    db.execute("reset role")
    assert revoke(db, "tester-a")
    assert not vote(owner, rid, False, True)
    data = snapshot(db)
    row = next(t for t in data[2] if t["label"] == "tester-a")
    assert (row["helpful"], row["votes"], row["supported"], row["assessed"]) == (2, 2, 0, 1)
    assert row["first_ms"] == 850 and row["p95_ms"] == 1200 and row["citations"] == 2
    html = dashboard(*data)
    assert "Review citation failures" in html
    assert "Revoked" in html and "Unrated" in html and "0 / 1 (0%)" in html
    for secret in (code, hashlib.sha256(code.encode()).hexdigest(), str(owner), str(rid)):
        assert secret not in html
