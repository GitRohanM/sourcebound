"""Record the twelve answers, or run the final test. The key is typed once and never saved."""

import argparse
import asyncio
import os
import subprocess
import sys
from contextlib import contextmanager
from functools import partial
from pathlib import Path

import psycopg

from apps.api.providers import Settings
from evals import final
from evals.__main__ import save
from evals.compare.runs import RECORDED, RUNS
from evals.dataset import DATA, REVISION, approved, load_development
from evals.frozen import read_pages
from evals.recording import board, check_recording, open_run, record
from evals.semantic import BUNDLE, SCORES, load_saved, score
from evals.writer import writing
from ingestion.store import connect, publish, stage
from scripts.key_window import run_with_key
from scripts.offline_comparison import database, offline_environment
from scripts.rehearse import docker

ENDINGS = {
    "complete": "Every question has been asked.",
    "limit": "This session reached its limit. Run it again to continue.",
    "quota": "The free limit is used up for now. The next question was not asked, so it can wait.",
    "throttled": (
        "A rate limit stopped the last question. It is saved as failed and won't be asked again. "
        "The questions that are left can wait."
    ),
    "failures": "Two questions failed in a row, so the ones that are left can wait.",
    "stopped": "Stopped. The questions that are left can wait.",
}


@contextmanager
def environment(**values):
    saved = {name: os.environ.get(name) for name in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def check_limit(max_calls):
    if not 3 <= max_calls <= 60:
        raise ValueError("Choose between 3 and 60 calls")


def session(key, tell, stopped, *, max_calls, private=None):
    check_limit(max_calls)
    with writing(RUNS) as lock:
        return _session(lock, key, tell, stopped, max_calls=max_calls, private=private)


def _session(lock, key, tell, stopped, *, max_calls, private=None):
    dev, pages = load_development(), read_pages()
    dev.verify(pages)
    # Check a resumed session under the writer lock, before any setup or score writes.
    if private:
        sealed = final.open_sealed(dev, pages, private)
        final.check_ready(sealed, dev)
        if sealed.started:
            final.results(sealed, pages, complete=False)
    else:
        check_recording(dev, pages)
    if not BUNDLE.is_file():
        raise ValueError("Restore fixtures/semantic-vectors.json.gz from Git. Nothing was sent")
    encoder = load_saved(dev, pages)
    print("Starting a temporary local database", flush=True)
    with database() as (owner, serving):
        with environment(SOURCEBOUND_DATABASE_URL=owner), connect() as db:
            if not private:
                with db.transaction(force_rollback=True):
                    scores = score(db, dev, pages, encoder)
                save(SCORES, scores)
                for method, result in scores["methods"].items():
                    print("search score", method, result["overall"]["complete_count"], "of 30")
            publish(db, stage(db, pages, encoder), expected=REVISION)
        cfg = Settings(
            database_url=serving,
            gemini_free_verified=True,
            gemini_key=key,
            daily_calls=max_calls,
            daily_tokens=max_calls * 12_500,
            timeout=final.configuration(dev).timeout_seconds,
        )
        options = {"owner": lock, "max_calls": max_calls, "tell": tell, "stopped": stopped}
        if private:
            asking = final.ask(cfg, sealed, dev, pages, **options)
        else:
            run, folder = open_run(dev, owner=lock)
            print("Recording", run.id, flush=True)
            asking = record(cfg, run, folder, dev, pages, **options)
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            outcome = runner.run(lock.lead(asking))
    if outcome == "complete":
        if private:
            page = final.answer_board(sealed, dev, pages, owner=lock)
        else:
            page = board(run, folder, dev, pages, owner=lock)
        print("Review page:", page)
    return ENDINGS[outcome]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--final", action="store_true", help="Ask the sealed questions, once")
    parser.add_argument("--private", type=Path, default=final.SEALED, help="Path to heldout.json")
    parser.add_argument("--max-calls", type=int, help="Most Gemini calls for answers")
    args = parser.parse_args()
    max_calls = (60 if args.final else 36) if args.max_calls is None else args.max_calls
    try:
        check_limit(max_calls)
    except ValueError as exc:
        parser.error(str(exc))
    dev = load_development()
    try:
        if args.final:
            sealed = final.open_sealed(dev, read_pages(), args.private)
            total = len(final.check_ready(sealed, dev)[1])
        elif set(RECORDED) <= approved(dev, DATA / "reviews.json"):
            total = len(RECORDED)
        else:
            raise ValueError("Approve the expected answers for the twelve questions first")
        docker("info", "--format", "{{.ServerVersion}}")
    except ValueError as exc:
        parser.error(f"Nothing was sent. {exc}")
    except (OSError, subprocess.SubprocessError):
        sys.exit("Start Docker Desktop first. Nothing was sent.")
    work = partial(session, max_calls=max_calls, private=args.private if args.final else None)
    note = (
        f"This asks the app {total} questions, once each. It takes about {total // 3 + 2} minutes."
    )
    try:
        with offline_environment():
            print(run_with_key(work, note=note))
    except (ValueError, RuntimeError, psycopg.Error, subprocess.SubprocessError) as exc:
        # Provider errors can quote a request. Name the problem without repeating it.
        safe = str(exc) if type(exc) is ValueError else type(exc).__name__
        sys.exit("Stopped. " + safe)


if __name__ == "__main__":
    main()
