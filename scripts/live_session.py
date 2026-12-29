"""Score Gemini search and record the twelve answers. The key is typed once and never saved."""

import argparse
import asyncio
import os
import re
import subprocess
import sys
from contextlib import contextmanager

import psycopg

from apps.api.providers import Settings
from evals.__main__ import save
from evals.compare.runs import RECORDED
from evals.dataset import HERE, REVISION, approved, load_development
from evals.frozen import read_pages
from evals.recording import board, open_run, pending, record
from evals.semantic import BUNDLE, SCORES, embed, load_saved, score
from ingestion.store import connect, publish, stage
from retrieval.encoders import PREFERRED, Encoder
from scripts.quality_run import database, offline_environment
from scripts.rehearse import docker

KEY = re.compile(r"[A-Za-z0-9_.-]{30,180}")


def ask_key():
    """A small window, because pasting into a hidden terminal prompt is unreliable on Windows."""
    import tkinter as tk
    from tkinter import ttk

    window = tk.Tk()
    window.title("Sourcebound | Gemini key")
    window.resizable(False, False)
    pane = ttk.Frame(window, padding=22)
    pane.pack()
    found = []
    ttk.Label(pane, text="Paste your Gemini API key", font=("Segoe UI", 14, "bold")).pack(
        anchor="w"
    )
    ttk.Label(
        pane,
        text="It is used for this run only. It is never saved or shown.\n"
        "Use the key for your free Sourcebound project.",
    ).pack(anchor="w", pady=(6, 12))
    entry = ttk.Entry(pane, show="*", width=60)
    entry.pack()
    status = tk.StringVar(value="Waiting for a key")
    ttk.Label(pane, textvariable=status).pack(anchor="w", pady=(6, 12))

    def submit(_event=None):
        value = entry.get().strip()
        if KEY.fullmatch(value):
            found.append(value)
            entry.delete(0, "end")
            window.destroy()
        else:
            status.set("That doesn't look like a Gemini key. Copy it again.")

    ttk.Button(pane, text="Start", command=submit).pack(anchor="e")
    entry.bind("<Return>", submit)
    window.attributes("-topmost", True)
    entry.focus_set()
    window.after(900_000, window.destroy)
    window.mainloop()
    if not found:
        raise ValueError("No key entered. Nothing was sent.")
    return found[0]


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


def session(key, *, max_calls):
    dev, pages = load_development(), read_pages()
    dev.verify(pages)
    if not BUNDLE.exists():
        print("Reading the 40 questions with Gemini, in 3 requests", flush=True)
        with environment(GEMINI_API_KEY=key):
            embed(dev, pages, Encoder(PREFERRED, call_limit=3))
    encoder = load_saved(dev, pages)
    print("Starting a temporary local database", flush=True)
    with database() as (owner, serving):
        with environment(SOURCEBOUND_DATABASE_URL=owner), connect() as db:
            with db.transaction(force_rollback=True):
                scores = score(db, dev, pages, encoder)
            save(SCORES, scores)
            for method, result in scores["methods"].items():
                print(
                    "search score", method, result["overall"]["complete_count"], "of 30", flush=True
                )
            publish(db, stage(db, pages, encoder), expected=REVISION)
        run, folder = open_run(dev)
        print("Recording", run.id, flush=True)
        cfg = Settings(
            database_url=serving,
            gemini_free_verified=True,
            gemini_key=key,
            daily_calls=max_calls,
            daily_tokens=max_calls * 12_500,
            timeout=run.config.timeout_seconds,
        )
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            outcome = runner.run(record(cfg, run, folder, dev, pages, max_calls=max_calls))
    left = len(pending(run, folder, dev))
    if left:
        print(f"Stopped at the {outcome}. {left} questions left. Run this again later.")
    else:
        print("All 12 recorded. Review page:", board(run, folder, dev, pages))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-calls", type=int, default=36, help="Most Gemini calls for answers")
    args = parser.parse_args()
    if not 3 <= args.max_calls <= 60:
        parser.error("Choose between 3 and 60 calls")
    if not set(RECORDED) <= approved(load_development(), HERE / "reviews.json"):
        parser.error("Approve the expected answers for the twelve questions first")
    try:
        docker("info", "--format", "{{.ServerVersion}}")
    except (OSError, subprocess.SubprocessError):
        sys.exit("Start Docker Desktop first. Nothing was sent.")
    try:
        with offline_environment():
            session(ask_key(), max_calls=args.max_calls)
    except (ValueError, RuntimeError, psycopg.Error, subprocess.SubprocessError) as exc:
        # Provider errors can quote a request. Name the problem without repeating it.
        safe = str(exc) if type(exc) is ValueError else type(exc).__name__
        sys.exit("Stopped. " + safe)


if __name__ == "__main__":
    main()
