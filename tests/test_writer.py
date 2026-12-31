"""Two sessions must never score the same question. Every folder, reply and process here is pretend."""

import asyncio
import contextvars
import json
import os
import subprocess
import sys
import threading
from contextlib import contextmanager

import pytest
import test_final
from test_recording import Model, Search, attempt, everything, folders, material, saved  # noqa: F401

from apps.api.providers import ProviderLimit, Settings
from evals import final, recording, writer
from evals.compare import runs
from evals.recording import RECORDED, Uncertain
from evals.writer import Busy, writing
from ingestion.corpus import ROOT
from scripts import live_session

WAIT = 30
sealed = test_final.sealed


@pytest.fixture
def ask(material, folders, monkeypatch):  # noqa: F811
    """Start a session. Patches are made once, so several threads can call this."""
    dev, pages = material
    search = Search(dev, pages)
    monkeypatch.setattr(recording, "Store", lambda url, cache_queries: search)
    monkeypatch.setattr(runs, "read_pages", lambda: pages)
    cfg = Settings(database_url="postgresql://unused", timeout=5)

    def session(*, failing=(), asked=None, max_calls=36, **options):
        class Watched(Model):
            async def search(self, case):
                if asked is not None:
                    asked.append(case.id)
                await super().search(case)

        run, folder = recording.open_run(dev)
        work = recording.record(
            cfg,
            run,
            folder,
            dev,
            pages,
            max_calls=max_calls,
            pause=0,
            model=lambda: Watched(search.cases, failing),
            **options,
        )
        return asyncio.run(work), folder

    return session


@contextmanager
def background(work):
    """Run in a thread, always wait for it, and pass on what it returned or raised."""
    result = {}

    def target():
        try:
            result["value"] = work()
        except BaseException as exc:  # noqa: BLE001 - raised again below
            result["error"] = exc

    thread = threading.Thread(target=target)
    thread.start()
    try:
        yield result
    finally:
        thread.join(WAIT)
        assert not thread.is_alive()


def child(root, code):
    """A separate process that uses the same folder and says when it is ready."""
    script = f"""
import json, sys
from pathlib import Path
from evals import recording
from evals.compare import runs
from evals.dataset import load_development
from evals.writer import Busy, writing
root = Path({str(root)!r})
runs.RUNS = recording.RUNS = root
{code}
"""
    return subprocess.Popen(
        [sys.executable, "-c", script],
        cwd=ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )


HOLD = """
with writing(root):
    print("held", flush=True)
    sys.stdin.readline()
"""


def test_writer_lock_keeps_a_paused_session_in_charge(ask):
    """The first session has chosen its question. The second one must not answer it meanwhile."""
    chosen, go, first, second = threading.Event(), threading.Event(), [], []

    def pause(_done, _total):
        chosen.set()
        assert go.wait(WAIT)

    limited = {"D01": ProviderLimit("private")}
    with background(lambda: ask(failing=limited, asked=first, tell=pause)) as result:
        try:
            assert chosen.wait(WAIT)
            with pytest.raises(Busy, match="Another session is at work"):
                ask(asked=second)
        finally:
            go.set()
    outcome, folder = result["value"]
    assert (outcome, first, second) == ("throttled", ["D01"], [])
    before = saved(folder)
    assert attempt(folder, "D01")["costs"]["calls"] == 2
    later = []
    assert ask(asked=later)[0] == "complete"
    assert later == list(RECORDED[1:])
    assert saved(folder).items() >= before.items()
    failures = (folder / "failures.json").read_text(encoding="utf8")
    assert list(json.loads(failures)) == ["D01"] and "private" not in failures


def test_writer_lock_works_between_processes_and_ends_with_them(ask, folders):  # noqa: F811
    holder = child(folders / "runs", HOLD)
    try:
        assert holder.stdout.readline().strip() == "held"
        asked = []
        with pytest.raises(Busy):
            ask(asked=asked)
        assert not asked and not list((folders / "runs").glob("*/"))
    finally:
        holder.kill()
        holder.communicate(timeout=WAIT)
    # The system freed the lock, although its file is still there.
    assert (folders / "runs" / writer.NAME).exists()
    assert ask(max_calls=3)[0] == "limit"


def test_writer_lock_ending_does_not_settle_an_interrupted_question(
    ask,
    material,  # noqa: F811
    folders,  # noqa: F811
):
    _, folder = ask(max_calls=3)
    code = f"""
with writing(root):
    dev = load_development()
    run = runs.read_run({folder.name!r})[0]
    from evals.frozen import read_pages
    case = runs.choose(dev, "recording")[1]
    recording.start(root / run.id, run, case, runs.inputs(case, read_pages(), run.config.encoder)[1])
    print("held", flush=True)
    sys.stdin.readline()
"""
    crashed = child(folders / "runs", code)
    try:
        assert crashed.stdout.readline().strip() == "held"
    finally:
        crashed.kill()
        crashed.communicate(timeout=WAIT)
    asked, before = [], saved(folder)
    for _ in range(2):
        with pytest.raises(Uncertain, match="1 question was interrupted"):
            ask(asked=asked)
    assert not asked and saved(folder) == before


@pytest.mark.parametrize("kind", ["threads", "processes"])
def test_writer_lock_lets_two_first_launches_share_one_run(
    kind,
    ask,
    material,  # noqa: F811
    folders,  # noqa: F811
):
    root = folders / "runs"
    if kind == "threads":
        together = threading.Barrier(2)

        def launch():
            together.wait(WAIT)
            try:
                return recording.open_run(material[0])[0].id
            except Busy:
                return "busy"

        with background(launch) as one, background(launch) as two:
            pass
        found = [one["value"], two["value"]]
    else:
        code = """
dev = load_development()
print("ready", flush=True)
sys.stdin.readline()
try:
    print(recording.open_run(dev)[0].id)
except Busy:
    print("busy")
"""
        launched = [child(root, code) for _ in range(2)]
        try:
            assert [p.stdout.readline().strip() for p in launched] == ["ready"] * 2
            for process in launched:
                process.stdin.write("\n")
                process.stdin.flush()
            found = [p.communicate(timeout=WAIT)[0].strip() for p in launched]
        finally:
            for process in launched:
                process.kill()
    [manifest] = root.glob("*/run.json")
    run_id = manifest.parent.name
    assert run_id in found and set(found) <= {run_id, "busy"}
    assert recording.open_run(material[0])[0].id == run_id


def test_writer_lock_a_result_saved_after_the_list_was_made_is_skipped(
    ask,
    tmp_path,
    monkeypatch,
):
    """Even if the lock were somehow bypassed, the question is checked again before it is sent."""
    _, folder = ask(max_calls=6)
    result = (folder / "D05.json").read_bytes()
    (folder / "D05.json").unlink()
    real = recording.start

    def start(where, run, case, scope):
        real(where, run, case, scope)
        if case.id == "D05":
            (where / "D05.json").write_bytes(result)

    monkeypatch.setattr(recording, "start", start)
    asked = []
    assert ask(asked=asked)[0] == "complete"
    assert "D05" not in asked and len(asked) == 10
    assert (folder / "D05.json").read_bytes() == result and not list(folder.glob("*.started"))


@pytest.mark.parametrize("moment", ["asking", "saving"])
def test_writer_lock_a_second_result_never_replaces_the_first(moment, ask, monkeypatch):
    _, folder = ask(max_calls=6)
    path = folder / "D05.json"
    result = path.read_bytes()
    path.unlink()
    if moment == "asking":
        real = Model.generate

        async def generate(self, question, grade, **options):
            if not path.exists() and self.cases[question].id == "D05":
                path.write_bytes(result)
            return await real(self, question, grade, **options)

        monkeypatch.setattr(Model, "generate", generate)
    else:
        link = os.link

        def late(source, target):
            if not path.exists() and target == path:
                path.write_bytes(result)
            link(source, target)

        monkeypatch.setattr(runs.os, "link", late)
    with pytest.raises(Uncertain, match="The first one was kept"):
        ask()
    assert path.read_bytes() == result and not list(folder.glob("*.tmp"))
    assert (folder / "D05.conflict").exists()
    # The disagreement stays visible, although the first result is valid.
    asked = []
    with pytest.raises(Uncertain, match="1 question has results that disagree"):
        ask(asked=asked)
    assert not asked and path.read_bytes() == result


def test_writer_lock_a_reason_has_to_match_its_result(ask):
    _, folder = ask(max_calls=6)
    notes = folder / "failures.json"
    for case_id, problem in (("D01", "disagree"), ("D08", "interrupted")):
        notes.write_text(json.dumps({case_id: {"code": "quota"}}))
        with pytest.raises(Uncertain, match=problem):
            ask()
    notes.unlink()
    assert ask()[0] == "complete"


def test_writer_lock_covers_the_sealed_test_too(sealed, material, monkeypatch, folders):  # noqa: F811
    test_final.approve(sealed, material)
    held, go, asked = threading.Event(), threading.Event(), []

    def hold():
        with writing(recording.RUNS):
            held.set()
            assert go.wait(WAIT)

    with background(hold):
        try:
            assert held.wait(WAIT)
            for attempt_ in (
                lambda: final.open_test(sealed, material[0]),
                lambda: test_final.run(sealed, material, monkeypatch, asked=asked),
            ):
                with pytest.raises(Busy):
                    attempt_()
            assert not asked and not sealed.started
        finally:
            go.set()
    assert test_final.run(sealed, material, monkeypatch, asked=asked, max_calls=3) == "limit"
    assert asked == ["H01"]


@pytest.mark.parametrize("mode", [[], ["--final"]])
def test_zero_budget_never_reaches_setup(mode, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["live_session", *mode, "--max-calls", "0"])
    monkeypatch.setattr(live_session, "load_development", lambda: pytest.fail("Too early"))
    with pytest.raises(SystemExit) as stopped:
        live_session.main()
    assert stopped.value.code == 2 and "between 3 and 60" in capsys.readouterr().err
    with pytest.raises(ValueError, match="between 3 and 60"):
        live_session.session("", print, bool, max_calls=0)


@pytest.mark.parametrize("private", [False, True], ids=["recording", "final"])
def test_disputes_stop_before_loading_vectors_or_writing_scores(
    private,
    sealed,
    material,  # noqa: F811
    folders,  # noqa: F811
    monkeypatch,
):
    dev, _ = material
    monkeypatch.setattr(live_session, "RUNS", recording.RUNS)
    monkeypatch.setattr(live_session, "BUNDLE", folders / "missing.gz")
    for name in ("load_saved", "database", "save"):
        monkeypatch.setattr(live_session, name, lambda *_: pytest.fail("Too early"))
    if private:
        test_final.approve(sealed, material)
        final.open_test(sealed, dev)
        monkeypatch.setattr(final, "open_sealed", lambda *_: sealed)
        conflict = sealed.folder / "H01.conflict"
    else:
        _, folder = recording.open_run(dev)
        conflict = folder / "D01.conflict"
    conflict.touch()
    before = everything(folders)
    with pytest.raises(Uncertain, match="disagree"):
        live_session.session("", print, bool, max_calls=3, private=folders if private else None)
    assert everything(folders) == before


def test_missing_vectors_never_trigger_embedding_or_create_a_run(folders, monkeypatch):  # noqa: F811
    monkeypatch.setattr(live_session, "RUNS", recording.RUNS)
    monkeypatch.setattr(live_session, "BUNDLE", folders / "missing.gz")
    monkeypatch.setattr(live_session, "database", lambda: pytest.fail("Too early"))
    with pytest.raises(ValueError, match="Restore fixtures"):
        live_session.session("", print, bool, max_calls=3)
    assert not list(recording.RUNS.glob("*/run.json"))


def test_writer_lock_comes_before_loading_vectors(tmp_path, monkeypatch):
    monkeypatch.setattr(live_session, "RUNS", tmp_path)
    for name in ("load_development", "load_saved", "database"):
        monkeypatch.setattr(live_session, name, lambda *_: pytest.fail("Too early"))
    held, go = threading.Event(), threading.Event()

    def hold():
        with writing(tmp_path):
            held.set()
            assert go.wait(WAIT)

    with background(hold):
        try:
            assert held.wait(WAIT)
            with pytest.raises(Busy, match="Nothing was sent"):
                live_session.session("key", print, bool, max_calls=3)
        finally:
            go.set()


@pytest.mark.parametrize("fresh", [True, False], ids=["fresh", "resumed"])
@pytest.mark.parametrize("kind", ["task", "thread", "context", "handle"])
def test_writer_owner_is_not_inherited(kind, fresh, ask, material, monkeypatch):  # noqa: F811
    """A task, thread or context started by the owner must not ask, whatever it was given."""
    dev, _ = material
    if not fresh:
        assert ask(max_calls=6)[0] == "limit"
    owned, refused = [], []
    real = recording.ask_each

    async def watched(owner, cfg, run, folder, cases, pages, **options):
        before = saved(folder)

        async def intrude(given=None):
            """The whole session again, with a model that notes every question it sends."""
            await recording.record(
                cfg,
                run,
                folder,
                dev,
                pages,
                owner=given,
                max_calls=36,
                pause=0,
                model=lambda: pytest.fail("Another session was let in"),
            )

        def alone():
            asyncio.run(intrude())

        started = {
            "task": lambda: asyncio.create_task(intrude()),
            "thread": lambda: asyncio.to_thread(alone),
            "context": lambda: asyncio.create_task(intrude(), context=contextvars.copy_context()),
            "handle": lambda: asyncio.create_task(intrude(owner)),
        }[kind]
        with pytest.raises(Busy, match="Nothing was sent"):
            await asyncio.wait_for(started(), WAIT)
        refused.append(kind)
        with pytest.raises(Busy):
            await asyncio.wait_for(asyncio.to_thread(recording.open_run, dev), WAIT)
        assert saved(folder) == before and not list(folder.glob("*.started"))
        return await real(owner, cfg, run, folder, cases, pages, **options)

    monkeypatch.setattr(recording, "ask_each", watched)
    outcome, folder = ask(asked=owned)
    assert (outcome, refused) == ("complete", [kind])
    assert owned == list(RECORDED[0 if fresh else 2 :]) and len(saved(folder)) == 12


def test_writer_owner_leads_one_task_and_ends_with_its_session(tmp_path):
    """The live script locks in ordinary code, then hands the lock to the task that asks."""

    async def work(owner, *, fail=None):
        owner.check(tmp_path)
        with writing(tmp_path, owner) as same:
            assert same is owner
        # Not even the owner gets in without its proof.
        with pytest.raises(Busy), writing(tmp_path):
            pass
        with pytest.raises(Busy):
            await asyncio.create_task(check(owner))
        with pytest.raises(Busy):
            await asyncio.to_thread(owner.check, tmp_path)
        with pytest.raises(Busy):
            owner.check(tmp_path / "other")
        if fail:
            raise fail
        return "done"

    async def check(owner):
        owner.check(tmp_path)

    for fail in (None, OSError("private"), asyncio.CancelledError(), KeyboardInterrupt()):
        with writing(tmp_path) as owner:
            owner.check(tmp_path)
            with asyncio.Runner() as runner:
                if fail:
                    with pytest.raises(type(fail)):
                        runner.run(owner.lead(work(owner, fail=fail)))
                else:
                    assert runner.run(owner.lead(work(owner))) == "done"
                    with pytest.raises(Busy):  # Only one task is ever chosen.
                        runner.run(owner.lead(work(owner)))
            owner.check(tmp_path)
        with pytest.raises(Busy):
            owner.check(tmp_path)
        with pytest.raises(Busy):
            asyncio.run(owner.lead(work(owner)))


@pytest.mark.parametrize("private", [False, True], ids=["recording", "final"])
def test_writer_owner_runs_the_whole_live_script(
    private,
    sealed,
    material,  # noqa: F811
    folders,  # noqa: F811
    monkeypatch,
):
    """Everything real but the pages, the database and Gemini. The lock must not stop its owner."""
    dev, pages = material
    test_final.approve(sealed, material)
    search = Search(sealed.data if private else dev, pages)
    monkeypatch.setattr(recording, "Store", lambda url, cache_queries: search)
    monkeypatch.setattr(recording, "Live", lambda cfg, store, guided: Model(search.cases))
    busy = []

    @contextmanager
    def database():
        with pytest.raises(Busy):
            recording.open_run(dev)
        busy.append(True)
        yield "postgresql://owner", "postgresql://serving"

    @contextmanager
    def connect():
        yield None

    sleep = asyncio.sleep
    monkeypatch.setattr(recording.asyncio, "sleep", lambda _seconds: sleep(0))
    for name, stand_in in {
        "RUNS": recording.RUNS,
        "BUNDLE": folders / "held-vectors.gz",
        "database": database,
        "connect": connect,
        "load_saved": lambda *_: None,
        "stage": lambda *_: None,
        "publish": lambda *_args, **_options: None,
        "save": lambda *_: None,
        "score": lambda *_: {"methods": {}},
    }.items():
        monkeypatch.setattr(live_session, name, stand_in)
    live_session.BUNDLE.touch()
    monkeypatch.setattr(final, "open_sealed", lambda *_: sealed)
    if not private:
        monkeypatch.setattr(live_session, "score", lambda *_: {"methods": {}})
        monkeypatch.setattr(live_session, "connect", scoring_connection)
    said = live_session.session(
        "", lambda *_: None, bool, max_calls=60, private=folders if private else None
    )
    assert said == live_session.ENDINGS["complete"] and busy == [True]
    page = sealed.home / "final-answers.html" if private else recording.BOARD
    assert page.exists()


@contextmanager
def scoring_connection():
    class Connection:
        @contextmanager
        def transaction(self, *, force_rollback):
            yield

    yield Connection()


def test_writer_lock_that_cannot_be_taken_or_used_stops_the_session(ask, monkeypatch):
    def unsupported(*_args):
        raise OSError("private")

    asked = []
    with monkeypatch.context() as patch:
        patch.setattr(writer, "_lock", unsupported)
        with pytest.raises(Busy, match="Nothing was sent"):
            ask(asked=asked)
    assert not asked
    # Without safe publishing the result stays uncertain, so the question is not asked again.
    with monkeypatch.context() as patch:
        patch.setattr(runs.os, "link", unsupported)
        with pytest.raises(OSError):
            ask(asked=asked)
    assert asked == ["D01"]
    with pytest.raises(Uncertain, match="1 question was interrupted"):
        ask(asked=asked)
    assert asked == ["D01"]
