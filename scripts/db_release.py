"""Release a reviewed database change. The default command is entirely offline."""

import argparse
import hashlib
import os
import re
import sys
from pathlib import Path

import httpx
import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row

from ingestion.corpus import ROOT
from ingestion.store import active
from scripts.index_release import Snapshot
from scripts.pilot import origin, to_apply

MIGRATIONS = ROOT / "supabase/migrations"
CHECKS = ROOT / "supabase/tests/release.sql"
# Supabase signs its database certificates itself, so no public root can verify them.
CA = ROOT / "supabase/prod-ca-2021.crt"
INSTALL = "20270101000000_release_pins.sql"
MAX_BYTES = 400_000_000  # Leave at least 100 MB of the free project allowance unused.
NAME = re.compile(r"[0-9]{14}_[a-z0-9_]+\.sql")
# Positive grammar, one statement per file. Never execute a file as raw SQL.
COLUMN = re.compile(
    r"alter\s+table\s+sourcebound\.(documents|passages|revisions)\s+"
    r"add\s+column\s+([a-z][a-z0-9_]{0,62})\s+"
    r"(text|integer|bigint|boolean|timestamptz|jsonb)\s*;",
    re.ASCII,
)


class Blocked(Exception):
    """Only fixed messages from this module may reach public workflow logs."""


def files(directory=MIGRATIONS):
    sql = {}
    versions = set()
    for path in sorted(directory.iterdir()):
        if not NAME.fullmatch(path.name) or path.is_symlink() or path.name[:14] in versions:
            raise Blocked("Invalid or duplicate migration version")
        versions.add(path.name[:14])
        sql[path.name] = path.read_text(encoding="utf8")
    if INSTALL not in sql:
        raise Blocked("The release enrollment migration is missing")
    return sql


def hashes(sql):
    return {name: hashlib.sha256(body.encode()).hexdigest() for name, body in sql.items()}


def fingerprint(sql):
    rows = "".join(f"{name} {sha}\n" for name, sha in sorted(hashes(sql).items()))
    return hashlib.sha256(rows.encode()).hexdigest()


def column(body):
    match = COLUMN.fullmatch(body.strip().lower())
    if not match:
        raise Blocked("Owner review required. No pending migrations were applied.")
    return match.groups()


def pending(sql, previous):
    if INSTALL not in previous:
        raise Blocked("Missing owner-reviewed baseline")
    current = hashes(sql)
    try:
        names = to_apply(previous, current)
    except ValueError:
        raise Blocked(
            "Applied migration changed, disappeared or was inserted out of order"
        ) from None
    return [(name, current[name], *column(sql[name])) for name in names]


def enrollment_sql(sql, confirmation):
    """Emit a receipt for files already applied and verified by the owner. No connection."""
    if confirmation != fingerprint(sql):
        raise Blocked("Confirm the exact reviewed migration fingerprint")
    # Both interpolated fields are strictly validated before rendering.
    if any(not NAME.fullmatch(name) for name in sql):
        raise Blocked("Invalid filename")
    values = ",\n".join(f"('{name}', '{sha}')" for name, sha in hashes(sql).items())
    return f"""begin;
set local lock_timeout = '3s';
lock table sourcebound.release_migrations in exclusive mode;
{CHECKS.read_text(encoding="utf8")}
create temporary table reviewed(filename text primary key, checksum text) on commit drop;
insert into reviewed values {values};
do $$
declare
    unknown text;
begin
    if exists (select filename,checksum from sourcebound.release_migrations
               except select * from reviewed)
       or exists (select from reviewed r where r.filename <
                  (select max(filename) from sourcebound.release_migrations)
                  and not exists (select from sourcebound.release_migrations m
                                  where m.filename=r.filename))
    then raise exception 'Existing release ledger disagrees with reviewed files'; end if;
    if to_regclass('supabase_migrations.schema_migrations') is not null then
        -- Supabase's own tools can record a different time for a reviewed file. Accept that only
        -- when the name and the exact SQL are the same.
        select string_agg(s.version, ', ' order by s.version) into unknown
        from supabase_migrations.schema_migrations s
        where not exists (
            select from reviewed r where left(r.filename,14) = s.version
               or (substr(r.filename,16) = s.name || '.sql' and r.checksum = encode(
                   sha256(convert_to(array_to_string(s.statements,''),'UTF8')),'hex')));
        if unknown is not null
        then raise exception 'Reconcile unknown Supabase versions before enrollment: %', unknown;
        end if;
    end if;
end $$;
insert into sourcebound.release_migrations(filename,checksum)
select * from reviewed on conflict (filename) do nothing;
commit;"""


def history(db):
    return {
        row["filename"]: row["checksum"]
        for row in db.execute("select filename,checksum from sourcebound.release_migrations")
    }


def check_storage(db, reserve=0):
    size = db.execute("select pg_database_size(current_database()) as bytes").fetchone()["bytes"]
    if size + reserve >= MAX_BYTES:
        raise Blocked("Free database safety margin exhausted")


def check_pinned(api, previous, *, restoring=None):
    # Never hold a write lock while waking a sleeping Render instance.
    if not origin(api).startswith("https://"):
        raise Blocked("Require an HTTPS API origin")
    response = httpx.get(api + "/ready", timeout=90, trust_env=False)
    served = response.headers.get("x-sourcebound-pinned-revision")
    if (
        response.status_code != 200
        or not served
        or served not in (previous, restoring)
        or response.headers.get("x-sourcebound-access") != "pilot"
        or response.json().get("status") != "ready"
    ):
        raise Blocked("The serving API has not confirmed its current revision pin")


def validate_grants(db):
    db.execute(CHECKS.read_text(encoding="utf8"))


def release(db, sql, snapshot, *, apply, api=None, check_head=None):
    """One transaction covers all DDL, receipts, staging and pointer changes."""
    previous = active(db)
    if not previous:
        raise Blocked("Enroll an existing published database first")
    target = snapshot.index.revision
    changing = previous != target
    changes = pending(sql, history(db))
    if changing and apply:
        # If Render rejected a build, the previous instance can still be serving a
        # qualified pin. Allow returning to exactly that pin, never an unknown third one.
        known = db.execute(
            "select 1 from sourcebound.release_pins where revision=%s", (target,)
        ).fetchone()
        check_pinned(api, previous, restoring=target if known else None)
    with db.transaction(force_rollback=not apply):
        db.execute("set local lock_timeout='3s'")
        db.execute("set local statement_timeout='30s'")
        if not db.execute("select pg_try_advisory_xact_lock(719412, 1) as acquired").fetchone()[
            "acquired"
        ]:
            raise Blocked("Another database release is running")
        if active(db) != previous or pending(sql, history(db)) != changes:
            raise Blocked("Database changed during planning")
        validate_grants(db)
        check_storage(
            db, 10_000_000 + snapshot.index.estimate()["raw_vector_bytes"] if changing else 0
        )
        # Do the slow work before anything that live questions would have to wait for.
        if changing:
            snapshot.stage_and_check(db)
        if check_head and (changes or changing):
            check_head()
        if changing:
            db.execute(
                """insert into sourcebound.release_pins(revision)
                   values (%s),(%s) on conflict do nothing""",
                (previous, target),
            )
            changed = db.execute(
                "update sourcebound.active set revision=%s where revision=%s", (target, previous)
            )
            if changed.rowcount != 1:
                raise Blocked("Concurrent publication detected")
            snapshot.check_catalog(db, previous)
        # Adding a column locks its table until the commit, so only quick checks may follow.
        for params in changes:
            db.execute("select sourcebound.release_column(%s,%s,%s,%s,%s)", params)
        if history(db) != hashes(sql):
            raise Blocked("Incomplete migration history")
        snapshot.check_catalog(db, target)
        if changes or changing:
            validate_grants(db)
            check_storage(db)
    return len(changes), changing


def verify_head():
    # Do not let a delayed or re-run job publish over a newer merge.
    repo = os.environ["GITHUB_REPOSITORY"]
    r = httpx.get(
        f"https://api.github.com/repos/{repo}/git/ref/heads/main",
        headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"]},
        timeout=8,
        trust_env=False,
    )
    r.raise_for_status()
    if r.json()["object"]["sha"] != os.environ["GITHUB_SHA"]:
        raise Blocked("A newer main commit exists")


def connection():
    ref = os.environ["SUPABASE_PROJECT_REF"]
    host = os.environ["SUPABASE_SESSION_HOST"]
    if not re.fullmatch("[a-z0-9]{20}", ref) or not re.fullmatch(
        r"aws-[0-9]+-[a-z0-9-]+\.pooler\.supabase\.com", host
    ):
        raise Blocked("Require the approved Supabase session pooler")
    return psycopg.connect(
        host=host,
        port=5432,
        dbname="postgres",
        user=f"sourcebound_deploy.{ref}",
        password=os.environ["SOURCEBOUND_DEPLOY_PASSWORD"],
        sslmode="verify-full",
        sslrootcert=str(CA),
        connect_timeout=10,
        autocommit=True,
        row_factory=dict_row,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", default="plan", choices=["plan", "receipt", "ci"])
    parser.add_argument("--confirm", help="Owner-reviewed fingerprint for receipt generation")
    args = parser.parse_args()
    sql = files()
    if args.command == "receipt":
        print(enrollment_sql(sql, args.confirm))
        return
    snapshot = Snapshot.load()
    if args.command == "plan":
        for name, sha in hashes(sql).items():
            print(name, sha)
        print("Reviewed file fingerprint", fingerprint(sql))
        print("Candidate", snapshot.index.revision, "passages", len(snapshot.index.rows))
        return
    mode = os.getenv("RELEASE_MODE")
    if (
        mode not in {"dry-run", "apply"}
        or os.getenv("GITHUB_EVENT_NAME") != "push"
        or os.getenv("GITHUB_REF") != "refs/heads/main"
        or os.getenv("GITHUB_REPOSITORY") != "GitRohanM/sourcebound"
        or os.getenv("SUPABASE_FREE_VERIFIED") != "true"
    ):
        raise Blocked("Only an enabled free main release may connect")
    verify_head()
    with connection() as db:
        db.execute("set role sourcebound_release")
        db.execute("set search_path=pg_catalog,sourcebound,extensions,pg_temp")
        register_vector(db)
        count, changed = release(
            db,
            sql,
            snapshot,
            apply=mode == "apply",
            api=os.environ["SOURCEBOUND_API_ORIGIN"],
            check_head=verify_head,
        )
    message = (
        f"Database release {mode}. Migrations: {count}. Index changed: {changed}. "
        f"Revision: {snapshot.index.revision[:12]}. Provider calls: 0."
    )
    print(message)
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf8") as out:
            print(message, file=out)
    if mode == "dry-run" and (count or changed):
        raise Blocked("Dry run rolled back pending changes. Hold the API until they are applied.")


if __name__ == "__main__":
    try:
        main()
    except Blocked as exc:
        sys.exit(str(exc))
    except Exception as exc:  # noqa: BLE001 - never send database error details to CI
        # Database errors can include connection details or row data.
        sys.exit(f"Release stopped ({type(exc).__name__}). Check configuration and database state.")
