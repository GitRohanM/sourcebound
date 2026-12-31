"""Test a packaged service on newly created containers only. No remote database input."""

import argparse
import json
import os
import secrets
import shutil
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import psycopg
from pgvector.psycopg import register_vector
from psycopg import sql
from psycopg.rows import dict_row

from apps.api.starters import STARTERS
from evals.dataset import REVISION
from evals.frozen import read_pages
from ingestion.corpus import ROOT
from ingestion.store import active, publish, stage
from retrieval.encoders import PREFERRED, Encoder, fixture
from retrieval.indexes import INDEXES
from scripts.pilot import probe
from scripts.release import fingerprint, inventory, verified_image, verify

ORIGIN = "http://127.0.0.1:4186"
IMAGE = "sourcebound-api:phase6"
PILOT_IMAGE = "sourcebound-api:pilot"
PG = (
    "pgvector/pgvector:pg17@sha256:5b07d56d9dff59b4dcfa6bb385f1870c9c4a2f30389bab4444e8d361e0739061"
)


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, encoding="utf8").strip()


@contextmanager
def container(*args):
    identity = docker("run", "-d", "--rm", *args)
    try:
        yield identity
    finally:
        subprocess.run(["docker", "stop", identity], check=False, stdout=subprocess.DEVNULL)


def wait_for(probe):
    start = time.monotonic()
    while time.monotonic() - start < 60:
        try:
            if probe():
                return round((time.monotonic() - start) * 1000)
        except (httpx.TransportError, psycopg.OperationalError):
            pass
        time.sleep(0.15)
    raise TimeoutError("Local service did not become ready")


def seed(db, password):
    db.execute("create role anon nologin")
    db.execute("create role authenticated nologin")
    for migration in sorted((ROOT / "supabase/migrations").glob("*.sql")):
        db.execute(migration.read_text(encoding="utf8"))
    db.execute("set search_path = sourcebound, extensions, pg_catalog")
    register_vector(db)
    db.execute(
        sql.SQL("create role demo login password {} in role sourcebound_api").format(
            sql.Literal(password)
        )
    )
    revision = stage(db, read_pages(), Encoder())
    assert revision == REVISION
    publish(db, revision, expected=None)
    cursor = db.execute((ROOT / "supabase/tests/release.sql").read_text(encoding="utf8"))
    assert cursor.nextset()
    print("Local PostgreSQL storage", cursor.fetchone())
    for command in [
        "delete from sourcebound.documents",
        "select * from sourcebound.api_search(null,null,null,null,null)",
    ]:
        try:
            with db.transaction(force_rollback=True):
                db.execute("set local role anon")
                db.execute(command)
        except psycopg.errors.InsufficientPrivilege:
            continue
        raise RuntimeError("Anonymous access unexpectedly succeeded")


def query(client, ids, revision=REVISION):
    response = client.post(
        "/api/v1/query/stream",
        json={"question": STARTERS["dev-06"], "document_ids": ids, "expected_revision": revision},
    )
    response.raise_for_status()
    assert response.headers["access-control-allow-origin"] == ORIGIN
    events = [
        json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")
    ]
    assert all(e["request_id"] == response.headers["x-request-id"] for e in events)
    assert all(e["revision"] == revision for e in events)
    return events


def restore_site(folder):
    record = verify(folder)
    with TemporaryDirectory() as work:
        restored = Path(work) / "site"
        shutil.copytree(folder / "site", restored)
        if fingerprint(inventory(restored)) != record["site_sha256"]:
            raise ValueError("Static restore was incomplete")
        print("Restored matching static export", record["site_sha256"][:12])


def smoke(db, client, archive=None):
    assert client.get("/health").json() == {"status": "ok"}
    docs = client.get("/api/v1/documents").json()
    assert docs["revision"] == REVISION and len(docs["documents"]) == 20
    ids = ["server-sent-events", "handling-errors"]
    body = {"question": STARTERS["dev-06"], "expected_revision": REVISION}
    route = "/api/v1/query/stream"
    assert (
        client.post(route, json=body, headers={"origin": "https://invalid.test"}).status_code == 403
    )
    saved = json.loads((ROOT / "fixtures/walkthrough.json").read_text(encoding="utf8"))
    for name, pages in (("both", ids), ("streaming", ids[:1])):
        events = query(client, pages)
        if archive and name == "streaming":
            # The published service has corrective search disabled. The saved trace
            # demonstrates the optional second search with the same page selection.
            assert events[-1]["outcome"] == "abstained" and events[-1]["attempt"] == 1
            assert not any(e["type"] == "claim" for e in events)
            assert "RequestValidationError" not in json.dumps(events)
            continue
        assert [{**event, "request_id": saved[name][0]["request_id"]} for event in events] == saved[
            name
        ]

    with client.stream("POST", route, json={**body, "document_ids": ids}) as stream:
        stream.raise_for_status()
        assert next(line for line in stream.iter_lines() if line.startswith("data:"))
    assert client.get("/ready").status_code == 200

    # Change the active revision, reject the stale request, then restore the original.
    temporary = stage(db, read_pages()[:4], Encoder())
    publish(db, temporary, expected=REVISION)
    try:
        assert client.get("/api/v1/documents").json()["revision"] == temporary
        assert client.post(route, json=body).status_code == 409
    finally:
        publish(db, REVISION, expected=temporary)
    if archive:
        restore_site(archive)
    restored = query(client, ids)
    assert active(db) == REVISION and restored[-1]["outcome"] == "answered"
    assert sum(e["type"] == "claim" for e in restored) == 2
    print("CORS, two scopes, stale rejection and rollback passed", REVISION[:12])


def pilot_check(db, client, token):
    """Use only the disposable database. No quota reservation can fit in one token."""

    class Simulated(Encoder):
        def embed(self, texts, *, query=False):
            return [fixture(text) for text in texts]

    wait_for(lambda: client.get("/health").status_code == 200)
    assert client.get("/ready").status_code == 503
    revision = stage(db, read_pages(), Simulated(PREFERRED))
    assert revision == INDEXES[PREFERRED]
    publish(db, revision, expected=REVISION)
    try:
        assert probe(client, ORIGIN) == revision
        route = "/api/v1/query/stream"
        body = {"question": "How do request dependencies work?", "expected_revision": revision}
        assert client.post(route, json=body).status_code == 401
        headers = {"Authorization": "Bearer " + token}
        response = client.post(route, json=body, headers=headers)
        response.raise_for_status()
        events = [
            json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")
        ]
        assert events[0]["mode"] == "live" and events[-1]["code"] == "quota"
        assert all(e["type"] != "claim" for e in events)
        assert token not in response.text
        assert not db.execute("select 1 from sourcebound.daily_usage").fetchone()
    finally:
        publish(db, REVISION, expected=revision)
    assert client.get("/ready").status_code == 503
    # A staged revision alone must stay unavailable. Once the release has qualified it,
    # this instance must stay healthy even as another revision becomes the default.
    db.execute("insert into sourcebound.release_pins(revision) values (%s)", (revision,))
    ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.headers["x-sourcebound-pinned-revision"] == revision
    assert client.get("/api/v1/documents").json()["revision"] == revision
    assert active(db) == REVISION
    print("Simulated pilot passed revision pinning, preflight, authentication and quota denial")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--record", action="store_true")
    action.add_argument(
        "--pilot", action="store_true", help="Test the pilot image with zero provider traffic"
    )
    action.add_argument("--restore", type=Path, help="Verify a local release and rehearse rollback")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Use Python with assertions enabled")
    image = verified_image(args.restore) if args.restore else IMAGE
    extras = []
    if args.pilot:
        image = PILOT_IMAGE
        token = secrets.token_urlsafe(32)
        for setting in (
            "PUBLIC=false",
            "GEMINI_FREE_VERIFIED=true",
            "GEMINI_KEY=simulation-only",
            "PILOT_TOKEN=" + token,
            "DAILY_CALLS=1",
            "DAILY_TOKENS=1",
        ):
            extras.extend(["-e", "SOURCEBOUND_API_" + setting])
    password = secrets.token_hex(16)
    with container(
        "-p",
        "127.0.0.1::5432",
        "-p",
        "127.0.0.1::10000",
        "--tmpfs",
        "/var/lib/postgresql/data",
        "-e",
        "POSTGRES_DB=sourcebound",
        "-e",
        f"POSTGRES_PASSWORD={password}",
        PG,
    ) as pg:
        db_port = docker("port", pg, "5432/tcp").split(":")[-1]
        api_port = docker("port", pg, "10000/tcp").split(":")[-1]
        os.environ["SOURCEBOUND_DATABASE_URL"] = (
            f"postgresql://postgres:{password}@127.0.0.1:{db_port}/sourcebound"
        )
        wait_for(
            lambda: (
                docker(
                    "exec",
                    pg,
                    "sh",
                    "-c",
                    "pg_isready -h 127.0.0.1 -U postgres >/dev/null && echo ready || echo waiting",
                )
                == "ready"
            )
        )
        with psycopg.connect(
            os.environ["SOURCEBOUND_DATABASE_URL"], autocommit=True, row_factory=dict_row
        ) as db:
            seed(db, password)
            url = f"http://127.0.0.1:{api_port}"
            started = time.monotonic()
            with (
                container(
                    "--pull=never",
                    "--network",
                    f"container:{pg}",
                    "--read-only",
                    "--cap-drop=ALL",
                    "-e",
                    f"SOURCEBOUND_API_DATABASE_URL=postgresql://demo:{password}@127.0.0.1/sourcebound",
                    "-e",
                    "SOURCEBOUND_API_ORIGINS=" + json.dumps([ORIGIN]),
                    "-e",
                    "SOURCEBOUND_API_CORRECTIVE="
                    + ("false" if args.restore or args.pilot else "true"),
                    *extras,
                    image,
                ) as api,
                httpx.Client(
                    base_url=url, headers={"Origin": ORIGIN}, timeout=5, trust_env=False
                ) as client,
            ):
                if args.pilot:
                    pilot_check(db, client, token)
                    logs = subprocess.check_output(
                        ["docker", "logs", api], stderr=subprocess.STDOUT, text=True
                    )
                    assert token not in logs and "How do request dependencies work?" not in logs
                    rows = [json.loads(line) for line in logs.splitlines() if line.startswith("{")]
                    assert len(rows) == 1 and rows[0]["usage"]["calls"] == 0
                    return
                wait_for(lambda: client.get("/ready").status_code == 200)
                print(
                    "Local container start to readiness (ms)",
                    round(1000 * (time.monotonic() - started)),
                )
                smoke(db, client, args.restore)
                if args.record:
                    subprocess.run(
                        ["node", "scripts/walkthrough.mts", url], cwd=ROOT / "apps/web", check=True
                    )
                logs = subprocess.check_output(
                    ["docker", "logs", api], stderr=subprocess.STDOUT, text=True
                )
                assert not any(question in logs for question in STARTERS.values())
                rows = [json.loads(line) for line in logs.splitlines() if line.startswith("{")]
                assert len(rows) >= 3
                assert all(r["usage"]["calls"] == 0 and r["models"] == ["fixture"] for r in rows)
                print("Fixture service emitted safe JSON summaries with zero provider calls")


if __name__ == "__main__":
    main()
