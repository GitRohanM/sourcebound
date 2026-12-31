"""Record twelve preselected live answers once each, review them by hand, then publish all results."""

import argparse
import asyncio
import json
import logging
import os
import random
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from time import monotonic
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from apps.api.contracts import Error, Strict
from apps.api.database import Store
from apps.api.providers import FAST, Live
from apps.api.workflow import LOG
from ingestion.corpus import ROOT, digest
from retrieval.encoders import PREFERRED
from retrieval.indexes import INDEXES

from . import attribution
from .attribution import Reviewer, checked_by
from .compare.report import Audit, Commit, Config, RunID
from .compare.runs import (
    PUBLIC,
    RECORDED,
    RUNS,
    approved_replay,
    binding,
    blank_audit,
    checkpoint,
    choose,
    code_hash,
    inputs,
    load,
    new_run,
    read_run,
    review,
    write,
)
from .compare.trial import Trial
from .dataset import DATA, HERE, approved, load_development, reviewed_labels, verify_manifest
from .frozen import read_pages
from .provenance import Evaluation, remember, remembered, standing
from .provenance import current as current_app
from .writer import writing

SUMMARY = PUBLIC / "recorded.json"
REPLAYS = PUBLIC.parent / "replays"
BOARD = ROOT / "data/answer-review.html"
CALLS = 3  # Embed, grade and write. A refusal stops after two.
TIMEOUT = 45

# Wrong on purpose, for questions that were never recorded. A reviewer has to reject all of them
# before the review counts, so clicking through the page cannot pass as checking it.
PLANTED = {
    "D12": ["Yes. Both frontends run on localhost, so the browser treats them as the same origin."],
    "D19": ["Call await myfile.close() to go back to the start of the file."],
    "D24": ["Swagger UI is at http://127.0.0.1:8000/docs."],
    "D33": "The selected pages do not establish what status codes may CORS preflight return.",
}


def configuration(dev):
    return Config(
        corpus=INDEXES[PREFERRED],
        split_id=verify_manifest(dev)["split_id"],
        dataset=dev.fingerprint,
        code=code_hash(),
        encoder=PREFERRED,
        generator=FAST,
        grader=FAST,
        max_output_tokens=3072,
        prompt=digest((ROOT / "apps/api/providers.py").read_text(encoding="utf-8")),
        timing="warm",
        timeout_seconds=TIMEOUT,
        limits=None,
    )


def ready(dev):
    if not set(RECORDED) <= approved(dev, DATA / "reviews.json"):
        raise ValueError("Approve the expected answers for all twelve questions first")


def open_run(dev, *, owner=None):
    """Continue the run with this exact setup. A finished run is never repeated for a better score."""
    with writing(RUNS, owner):
        return _open_run(dev)


def _open_run(dev):
    config = configuration(dev)
    for path in sorted(RUNS.glob("*/run.json")):
        if load(path)["stage"] == "recording":
            run, folder = read_run(path.parent.name)
            if run.config == config:
                return run, folder
    ready(dev)
    run = new_run("recording", config)
    folder = RUNS / run.id
    folder.mkdir(parents=True, exist_ok=False)
    remember(folder, dev)
    reviews = reviewed_labels(dev, DATA / "reviews.json")
    attribution.freeze(folder, run, choose(dev, run.stage), reviews)
    write(folder / "run.json", run.model_dump(mode="json"))
    return run, folder


def unfinished(folder, cases):
    return [c for c in cases if not (folder / (c.id + ".json")).exists()]


def pending(run, folder, dev):
    return unfinished(folder, choose(dev, run.stage))


class Uncertain(ValueError):
    """A question may have been asked without a saved result. Asking again could hide a failure."""


def marker(folder, case_id):
    return folder / (case_id + ".started")


def conflict(folder, case_id):
    """Keep the first result and leave a note, so the second one is never forgotten."""
    marker(folder, case_id).with_suffix(".conflict").touch()
    raise Uncertain("A question got a second result. The first one was kept, so review the folder")


def reasons(folder):
    path = folder / "failures.json"
    return load(path) if path.exists() else {}


def start(folder, run, case, scope):
    """Note that a question is being asked. The note stays until its outcome is certain."""
    note = {"run": run.id, "case": case.id, "binding": binding(run, case, scope)}
    try:
        with marker(folder, case.id).open("x", encoding="utf-8") as file:
            file.write(json.dumps(note))
            file.flush()
            os.fsync(file.fileno())
    except FileExistsError:
        raise Uncertain("Another session is asking this question. Nothing was sent") from None


def reconcile(run, folder, cases, pages):
    """Check every saved result before asking anything. Only a valid one settles a question."""
    damaged = interrupted = conflicting = 0
    failed = reasons(folder)
    for case in cases:
        path = folder / (case.id + ".json")
        conflicting += marker(folder, case.id).with_suffix(".conflict").exists()
        if not path.exists():
            # A reason without its result means the session ended between the two.
            interrupted += marker(folder, case.id).exists() or case.id in failed
            continue
        try:
            result = checkpoint(path, run, case, inputs(case, pages, run.config.encoder)[1])
        except (ValueError, KeyError, TypeError):
            damaged += 1
            continue
        if (result.outcome == "error") != (case.id in failed):
            conflicting += 1
        else:
            # The result was saved just before the interruption, so it counts.
            marker(folder, case.id).unlink(missing_ok=True)
    problems = []
    if interrupted:
        noun = "question was" if interrupted == 1 else "questions were"
        problems.append(f"{interrupted} {noun} interrupted, so a call may have been used")
    if damaged:
        noun = "result is" if damaged == 1 else "results are"
        problems.append(f"{damaged} saved {noun} damaged or from another run")
    if conflicting:
        noun = "question has" if conflicting == 1 else "questions have"
        problems.append(f"{conflicting} {noun} results that disagree")
    if problems:
        raise Uncertain(". ".join(problems) + ". Nothing was sent, and nothing was changed")


class Summaries(logging.Handler):
    """Keep the workflow's latest summary. It has categories and timings, never questions or replies."""

    def __init__(self):
        super().__init__(logging.INFO)
        self.last = {}

    def emit(self, record):
        message = record.getMessage()
        if message.startswith("{"):
            self.last = json.loads(message)

    def reason(self, error):
        keep = (
            "failed_stage",
            "grade_failure",
            "provider_failures",
            "error_types",
            "timings_ms",
        )
        found = self.last if self.last.get("request_id") == error.request_id else {}
        return {"code": error.code, **{key: found[key] for key in keep if key in found}}


@contextmanager
def summaries():
    handler, level = Summaries(), LOG.level
    LOG.addHandler(handler)
    LOG.setLevel(logging.INFO)
    try:
        yield handler
    finally:
        LOG.removeHandler(handler)
        LOG.setLevel(level)


def save_reason(folder, case_id, reason):
    saved = reasons(folder)
    if case_id in saved:
        conflict(folder, case_id)
    write(folder / "failures.json", {**saved, case_id: reason})


async def ask_each(
    owner,
    cfg,
    run,
    folder,
    cases,
    pages,
    *,
    max_calls,
    pause=20.0,
    model=None,
    tell=lambda done, total: None,
    stopped=lambda: False,
):
    """Ask every unfinished question once and save its outcome, failures included.

    Only a denial before the first call leaves a question to ask later. A rate limit after one is
    that question's result. It ends the session, and so do two failures in a row, so an outage
    cannot use up the questions that are left.

    Only the owner of the lock can call this, and it is checked again before every question.
    """
    owner.check(RUNS)
    reconcile(run, folder, cases, pages)
    store = Store(cfg.database_url.get_secret_value(), cache_queries=False)
    await store.pool.open()
    used, failed, started = 0, 0, None
    try:
        docs, encoder = await store.catalog()
        if (docs.revision, encoder) != (run.config.corpus, run.config.encoder):
            raise ValueError("Publish the Gemini index to the local database first")
        for case in unfinished(folder, cases):
            tell(len(cases) - len(unfinished(folder, cases)), len(cases))
            if used + CALLS > max_calls:
                return "limit"
            if started is not None:
                await asyncio.sleep(max(0, started + pause - monotonic()))
            if stopped():
                return "stopped"
            owner.check(RUNS)
            started = monotonic()
            query, scope = inputs(case, pages, encoder)
            live = model() if model else Live(cfg, store, guided=True)
            path = folder / (case.id + ".json")
            start(folder, run, case, scope)
            if path.exists():
                # It was saved after this session listed its questions. Nothing was sent.
                marker(folder, case.id).unlink()
                checkpoint(path, run, case, scope)
                continue
            with summaries() as seen:
                result, _ = await Trial(store, live, "B", cfg.timeout).run(query, scope)
            used += result.costs.calls
            last = result.events[-1]
            limited = isinstance(last, Error) and last.code == "quota"
            if limited and result.costs.calls == 0:
                marker(folder, case.id).unlink()
                return "quota"
            if path.exists():
                conflict(folder, case.id)
            outcome = result.outcome
            failed = failed + 1 if isinstance(last, Error) else 0
            if failed:
                # Save the reason first. Once the outcome is saved, the question is never asked again.
                reason = seen.reason(last)
                save_reason(folder, case.id, reason)
                kinds = ", ".join(reason.get("error_types", ()))
                outcome = f"{last.code} ({reason.get('grade_failure') or kinds or 'no details'})"
            try:
                checkpoint(path, run, case, scope, result.model_dump(mode="json"))
            except FileExistsError:
                conflict(folder, case.id)
            marker(folder, case.id).unlink()
            left = len(unfinished(folder, cases))
            print(f"{len(cases) - left}/{len(cases)}  {case.id}  {outcome}", flush=True)
            if limited and left:
                return "throttled"
            if failed == 2 and left:
                return "failures"
        tell(len(cases), len(cases))
        return "complete"
    finally:
        await store.pool.close()


async def record(cfg, run, folder, dev, pages, *, owner=None, **options):
    with writing(RUNS, owner) as lock:
        if run.stage != "recording" or run.config != configuration(dev):
            raise ValueError("The code or questions changed since this recording started")
        ready(dev)
        return await ask_each(lock, cfg, run, folder, choose(dev, run.stage), pages, **options)


def results(run, folder, dev, pages):
    if run.stage != "recording" or run.config.dataset != dev.fingerprint:
        raise ValueError("Expected a recording of the current questions")
    cases = choose(dev, run.stage)
    return cases, [
        checkpoint(folder / (c.id + ".json"), run, c, inputs(c, pages, run.config.encoder)[1])
        for c in cases
    ]


def correct(case, result, audit):
    if case.expected == "answer":
        return result.outcome == "answered" and audit.complete
    return result.outcome == "abstained" and bool(audit.correct_refusal)


class Decision(Strict):
    id: Annotated[str, Field(pattern=r"^[DH][0-9]{2}$")]
    fingerprint: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    supported: list[bool]
    facts: list[bool]
    correct_refusal: bool | None

    @property
    def accepted(self):
        if self.correct_refusal is not None:
            return self.correct_refusal
        return all(self.supported) and all(self.facts)


class Batch(Strict):
    format: Literal["sourcebound-recorded-v2"]
    run: RunID
    decisions: list[Decision] = Field(min_length=1, max_length=len(RECORDED))
    planted: list[Decision] = Field(min_length=len(PLANTED), max_length=len(PLANTED))


def refuse_planted(decisions, planted):
    """A review counts only if it turned down every answer that was wrong on purpose."""
    if {d.id: d.fingerprint for d in decisions} != {r["id"]: r["fingerprint"] for r in planted}:
        raise ValueError("This file does not cover the planted answers")
    if missed := sum(d.accepted for d in decisions):
        raise ValueError(f"{missed} planted wrong answers were accepted. Read every answer again")


def save_audits(folder, run, cases, found, labels, batch, reviewer, *, release):
    if not reviewer.strip():
        raise ValueError("Supply a reviewer handle")
    if batch.run != run.id or len({d.id for d in batch.decisions}) != len(batch.decisions):
        raise ValueError("This file belongs to a different recording")
    review(folder, cases, found, ("B",), labels)
    records = load(folder / "audits.json")
    by_id = {c.id: (c, r) for c, r in zip(cases, found, strict=True)}
    for item in batch.decisions:
        if item.id not in by_id:
            raise ValueError("This file belongs to a different recording")
        case, result = by_id[item.id]
        audit = Audit(reviewer=reviewer.strip(), **item.model_dump(exclude={"id"}))
        audit.check(case, result)
        good = release and correct(case, result, audit)
        records[item.id + "-B"] = audit.model_copy(update={"release_replay": good}).model_dump()
    write(folder / "audits.json", records)


def import_reviews(run, folder, dev, pages, source, reviewer):
    if not reviewer.strip():
        raise ValueError("Supply a reviewer handle")
    batch = Batch.model_validate_json(source.read_bytes())
    if batch.run != run.id:
        raise ValueError("This file belongs to a different recording")
    refuse_planted(batch.planted, planted_rows(dev, pages))
    cases, found = results(run, folder, dev, pages)
    labels = approved(dev, DATA / "reviews.json")
    save_audits(folder, run, cases, found, labels, batch, reviewer, release=True)


class Summary(Strict):
    """Every question counts, including errors. Replays exist only for the correct ones.

    Version 2 adds the commit and the fingerprint of the app that was recorded.
    """

    schema_version: Literal[1, 2]
    run_id: RunID
    commit: Commit | None = None
    evaluation: Evaluation | None = None
    writer: Literal["gemini-3.5-flash-lite"]
    grader: Literal["gemini-3.5-flash-lite"]
    encoder: Literal["gemini-embedding-2"]
    corpus: str
    answered: Annotated[int, Field(ge=0, le=8)]
    declined: Annotated[int, Field(ge=0, le=4)]
    answerable: Literal[8] = 8
    unanswerable: Literal[4] = 4
    errors: Annotated[int, Field(ge=0, le=12)]
    median_ms: Annotated[float, Field(ge=0)]
    # The site takes its wording from these, so it cannot claim a review that did not happen.
    answers_checked_by: Reviewer
    labels_checked_by: Reviewer
    correct: list[Annotated[str, Field(pattern=r"^D[0-9]{2}$")]]

    @model_validator(mode="after")
    def says_which_app(self) -> Self:
        if {self.commit is None, self.evaluation is None} != {self.schema_version == 1}:
            raise ValueError("Only version 2 has a commit and a fingerprint, and it needs both")
        return self


def publish(run, folder, dev, pages):
    labels = approved(dev, DATA / "reviews.json")
    cases, found = results(run, folder, dev, pages)
    audits = review(folder, cases, found, ("B",), labels)["B"]
    missing = [
        c.id
        for c, r in zip(cases, found, strict=True)
        if r.outcome != "error" and c.id not in audits
    ]
    if missing:
        raise ValueError("Review every recorded answer first: " + ", ".join(missing))
    good = [
        c
        for c, r in zip(cases, found, strict=True)
        if c.id in audits and correct(c, r, audits[c.id])
    ]
    version = remembered(folder)
    summary = Summary(
        **version,
        commit=run.commit if version["schema_version"] == 2 else None,
        run_id=run.id,
        writer=run.config.generator,
        grader=run.config.grader,
        encoder=run.config.encoder,
        corpus=run.config.corpus,
        answered=sum(c.expected == "answer" for c in good),
        declined=sum(c.expected != "answer" for c in good),
        errors=sum(r.outcome == "error" for r in found),
        median_ms=round(median(r.terminal_ms for r in found)),
        answers_checked_by=checked_by({audit.reviewer for audit in audits.values()}),
        labels_checked_by=attribution.labels_checked_by(folder, run, cases),
        correct=[c.id for c in good],
    )
    bundles = {c.id: approved_replay(run, folder, c.id, "B") for c in good}
    for old in REPLAYS.glob("*.json"):
        old.unlink()
    for case_id, payload in bundles.items():
        write(REPLAYS / f"{case_id}-B.json", payload)
    write(SUMMARY, summary.model_dump(mode="json", exclude_none=True))
    return summary


def validate_public():
    """CI has no private checkpoints, so confirm that the count and the public files agree.

    Returns which results describe today's app and which describe an earlier one.
    """
    names = sorted(p.stem for p in REPLAYS.glob("*")) if REPLAYS.exists() else []
    if not SUMMARY.exists():
        if names:
            raise ValueError("Recorded answers need a published summary")
        return {}
    summary = Summary.model_validate(load(SUMMARY))
    dev = load_development()
    attribution.check_result(summary)
    kinds = {c.id: c.expected == "answer" for c in choose(dev, "recording")}
    if (
        names != [i + "-B" for i in sorted(summary.correct)]
        or not set(summary.correct) <= kinds.keys()
        or sum(kinds[i] for i in summary.correct) != summary.answered
        or len(summary.correct) != summary.answered + summary.declined
        or len(summary.correct) + summary.errors > len(RECORDED)
        or any(load(REPLAYS / (n + ".json"))["run_id"] != summary.run_id for n in names)
    ):
        raise ValueError("The recorded score and the public answers disagree")
    from .final import validate_final

    return {
        "recording": standing(summary.evaluation, current_app()),
        "final test": validate_final(),
    }


def excerpt(title, url, text, start, end):
    return {
        "title": title,
        "url": url,
        "before": text[max(0, start - 200) : start],
        "quote": text[start:end],
        "after": text[end : end + 200],
    }


def fact_excerpt(by_source, fact, span):
    page = by_source[fact.source]
    return excerpt(page.title, page.url + "#" + fact.anchor, page.article, span.start, span.end)


def planted_rows(dev, pages, planted=PLANTED):
    by_source = {p.source: p for p in pages}
    rows = []
    for case in (c for c in dev.cases if c.id in planted):
        wrong = planted[case.id]
        refusal = isinstance(wrong, str)
        claims = []
        for text, fact in zip([] if refusal else wrong, case.facts, strict=False):
            claims.append({"text": text, "quotes": [fact_excerpt(by_source, fact, fact.spans[0])]})
        row = {
            "id": case.id,
            "question": case.question,
            "answerable": case.expected == "answer",
            "outcome": "abstained" if refusal else "answered",
            "message": wrong if refusal else "",
            "facts": [f.claim for f in case.facts],
            "missing": case.missing,
            "claims": claims,
        }
        rows.append({**row, "fingerprint": digest(row), "planted": True})
    return rows


def quoted(passages, citations):
    """The texts a claim quotes. Lines quoted one after another are joined, so they read as one."""
    spans = []
    for ref in citations:
        p, start = passages[ref.passage_id], ref.start
        last = spans[-1] if spans else (None, 0, 0)
        if last[0] is p and last[2] <= start and not p.text[last[2] : start].strip():
            start = spans.pop()[1]
        spans.append((p, start, ref.end))
    return spans


def answer_rows(cases, found, pages):
    """What the app said, without any earlier verdict, so the reviewer has to form their own."""
    titles = {p.source: p.title for p in pages}
    rows = []
    for case, result in zip(cases, found, strict=True):
        passages = {p.id: p for e in result.events if e.type == "retrieval" for p in e.passages}
        claims = []
        for claim in result.claims:
            quotes = [
                excerpt(titles[p.source], p.url + "#" + p.anchor, p.text, start, end)
                for p, start, end in quoted(passages, claim.citations)
            ]
            claims.append({"text": claim.text, "quotes": quotes})
        rows.append(
            {
                "id": case.id,
                "fingerprint": blank_audit(case, result)["fingerprint"],
                "question": case.question,
                "answerable": case.expected == "answer",
                "outcome": result.outcome,
                "message": getattr(result.events[-1], "message", ""),
                "facts": [f.claim for f in case.facts],
                "missing": case.missing,
                "claims": claims,
            }
        )
    return rows


def write_page(path, rows, seed, **page):
    """Mix the planted rows in, always in the same order, and write one self-contained page."""
    rows = list(rows)
    random.Random(seed).shuffle(rows)
    data = json.dumps({**page, "rows": rows}, ensure_ascii=False).replace("</", "<\\/")
    template = (HERE / "pages/review_page.html").read_text(encoding="utf8")
    path.write_text(template.replace("/*DATA*/", data), encoding="utf8")
    return path


def board(run, folder, dev, pages, *, owner=None):
    with writing(RUNS, owner):
        return _board(run, folder, dev, pages)


def _board(run, folder, dev, pages):
    cases, found = results(run, folder, dev, pages)
    return write_page(
        BOARD,
        answer_rows(cases, found, pages) + planted_rows(dev, pages),
        run.id,
        mode="answers",
        title="Check the recorded answers",
        key="sourcebound-answers-" + run.id,
        file="sourcebound-recorded.json",
        head={"format": "sourcebound-recorded-v2", "run": run.id},
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--board", action="store_true", help="Write the local review page")
    action.add_argument("--import-reviews", type=Path, metavar="FILE")
    action.add_argument("--publish", action="store_true")
    parser.add_argument("--reviewer")
    args = parser.parse_args()
    if bool(args.import_reviews) != bool(args.reviewer):
        parser.error("Use --import-reviews and --reviewer together")
    run, folder = read_run(args.run_id)
    dev, pages = load_development(), read_pages()
    if args.board:
        print(board(run, folder, dev, pages))
    elif args.import_reviews:
        try:
            import_reviews(run, folder, dev, pages, args.import_reviews, args.reviewer)
        except (OSError, ValueError) as exc:
            parser.error(f"Nothing imported. {exc}")
        print("Imported")
    else:
        print(publish(run, folder, dev, pages))


if __name__ == "__main__":
    main()
