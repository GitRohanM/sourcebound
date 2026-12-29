"""Prepare a development comparison in disposable local PostgreSQL, with no provider calls."""

import argparse
import asyncio
import os
import secrets
import subprocess
import sys
from contextlib import contextmanager
from types import SimpleNamespace

import psycopg
from psycopg.rows import dict_row

from evals.compare.__main__ import experiment
from evals.dataset import HERE, approved, load_development
from ingestion.corpus import ROOT
from scripts.rehearse import PG, container, docker, seed, wait_for


@contextmanager
def database():
    host = os.getenv("DOCKER_HOST")
    if not host or os.getenv("DOCKER_CONTEXT"):
        host = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    if not host.startswith(("unix:///", "npipe:////./pipe/")):
        raise RuntimeError("Select a local Docker socket for the offline comparison")
    password = secrets.token_hex(24)
    with container(
        "--pull=never",
        "-p",
        "127.0.0.1::5432",
        "-e",
        "POSTGRES_DB=sourcebound",
        "-e",
        "POSTGRES_PASSWORD=" + password,
        PG,
    ) as pg:
        port = int(docker("port", pg, "5432/tcp").split(":")[-1])
        target = f"127.0.0.1:{port}/sourcebound"
        owner = f"postgresql://postgres:{password}@{target}"

        def ready():
            with psycopg.connect(owner, connect_timeout=2) as conn:
                return bool(conn.execute("select 1").fetchone())

        wait_for(ready)
        with psycopg.connect(owner, autocommit=True, row_factory=dict_row) as conn:
            seed(conn, password)
        yield owner, f"postgresql://demo:{password}@{target}"


async def comparison():
    args = SimpleNamespace(
        command="pilot",
        live=False,
        resume=None,
        limits=None,
        cold=False,
    )
    pilot = await experiment(args)
    args.command = "development"
    args.pilot = pilot.run.id
    return await experiment(args)


@contextmanager
def offline_environment():
    prefixes = ("SOURCEBOUND_", "GEMINI_", "GOOGLE_", "GROQ_", "LANGSMITH_", "LANGCHAIN_")
    saved = {k: v for k, v in os.environ.items() if k.upper().startswith(prefixes)}
    try:
        for key in saved:
            del os.environ[key]
        yield
    finally:
        os.environ.pop("SOURCEBOUND_API_DATABASE_URL", None)
        os.environ.update(saved)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline", action="store_true", help="Record only the reviewed retrieval baseline"
    )
    args = parser.parse_args()
    if args.baseline:
        dev = load_development()
        labels = approved(dev, HERE / "reviews.json")
        if (HERE / "baseline.json").exists():
            parser.error("A baseline already exists. Use the regular run to check for regressions.")
        if not all(c.id in labels for c in dev.cases if c.expected == "answer"):
            parser.error("All 30 answerable cases need human approval before starting a baseline.")
    with offline_environment(), database() as (owner, serving):
        subprocess.run(
            [sys.executable, "-m", "evals", "baseline" if args.baseline else "run"],
            env={**os.environ, "SOURCEBOUND_TEST_DATABASE_URL": owner},
            cwd=ROOT,
            check=True,
        )
        if args.baseline:
            return
        os.environ["SOURCEBOUND_API_DATABASE_URL"] = serving
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            report = runner.run(comparison())
        if report.projection.calls or report.run.config.live:
            raise RuntimeError("Unexpected provider usage")
        print("Offline run", report.run.id, flush=True)
        subprocess.run([sys.executable, "-m", "evals.review"], cwd=ROOT, check=True)
        subprocess.run([sys.executable, "-m", "evals.quality", report.run.id], cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
