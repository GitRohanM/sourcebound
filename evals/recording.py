"""Record twelve preselected live answers once each, review them by hand, then publish all results."""

import argparse
import asyncio
import json
import logging
import random
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from time import monotonic
from typing import Annotated, Literal

from pydantic import Field

from apps.api.contracts import Error, Strict
from apps.api.database import Store
from apps.api.providers import FAST, Live
from apps.api.workflow import LOG
from ingestion.corpus import ROOT, digest
from retrieval.encoders import PREFERRED
from retrieval.indexes import INDEXES

from .compare.report import Audit, Config, RunID
from .compare.runs import (
    PUBLIC,
    RECORDED,
    RUNS,
    approved_replay,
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
from .dataset import HERE, approved, load_development, reviewed_labels, verify_manifest
from .frozen import read_pages
from .review import AI_REVIEWER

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


def open_run(dev):
    """Continue the run with this exact setup. A finished run is never repeated for a better score."""
    config = configuration(dev)
    for path in sorted(RUNS.glob("*/run.json")):
        if load(path)["stage"] == "recording":
            run, folder = read_run(path.parent.name)
            if run.config == config:
                return run, folder
    run = new_run("recording", config)
    folder = RUNS / run.id
    folder.mkdir(parents=True, exist_ok=False)
    write(folder / "run.json", run.model_dump(mode="json"))
    return run, folder


def pending(run, folder, dev):
    return [c for c in choose(dev, run.stage) if not (folder / (c.id + ".json")).exists()]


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
        keep = ("failed_stage", "grade_failure", "error_types", "timings_ms")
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
    path = folder / "failures.json"
    write(path, {**(load(path) if path.exists() else {}), case_id: reason})


async def record(cfg, run, folder, dev, pages, *, max_calls, pause=20.0, model=None):
    """Save each finished question, including failures. Only a quota stop leaves one to try again."""
    if run.stage != "recording" or run.config != configuration(dev):
        raise ValueError("The code or questions changed since this recording started")
    if not set(RECORDED) <= approved(dev, HERE / "reviews.json"):
        raise ValueError("Approve the expected answers for all twelve questions first")
    store = Store(cfg.database_url.get_secret_value(), cache_queries=False)
    await store.pool.open()
    used, started = 0, None
    try:
        docs, encoder = await store.catalog()
        if (docs.revision, encoder) != (run.config.corpus, run.config.encoder):
            raise ValueError("Publish the Gemini index to the local database first")
        for case in pending(run, folder, dev):
            if used + CALLS > max_calls:
                return "limit"
            if started is not None:
                await asyncio.sleep(max(0, started + pause - monotonic()))
            started = monotonic()
            query, scope = inputs(case, pages, encoder)
            live = model() if model else Live(cfg, store, guided=True)
            with summaries() as seen:
                result, _ = await Trial(store, live, "B", cfg.timeout).run(query, scope)
            used += result.costs.calls
            last = result.events[-1]
            if isinstance(last, Error) and last.code == "quota":
                return "quota"
            checkpoint(
                folder / (case.id + ".json"), run, case, scope, result.model_dump(mode="json")
            )
            outcome = result.outcome
            if isinstance(last, Error):
                reason = seen.reason(last)
                save_reason(folder, case.id, reason)
                outcome = f"{last.code} ({reason.get('grade_failure', 'no details')})"
            done = len(RECORDED) - len(pending(run, folder, dev))
            print(f"{done}/12  {case.id}  {outcome}", flush=True)
        return "complete"
    finally:
        await store.pool.close()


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
    id: Annotated[str, Field(pattern=r"^D[0-9]{2}$")]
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


def import_reviews(run, folder, dev, pages, source, reviewer):
    if not reviewer.strip():
        raise ValueError("Supply a reviewer handle")
    batch = Batch.model_validate_json(source.read_bytes())
    if batch.run != run.id or len({d.id for d in batch.decisions}) != len(batch.decisions):
        raise ValueError("This file belongs to a different recording")
    planted = {row["id"]: row["fingerprint"] for row in planted_rows(dev, pages)}
    if {d.id: d.fingerprint for d in batch.planted} != planted:
        raise ValueError("This file does not cover the planted answers")
    if missed := sum(d.accepted for d in batch.planted):
        raise ValueError(f"{missed} planted wrong answers were accepted. Read every answer again")
    cases, found = results(run, folder, dev, pages)
    review(folder, cases, found, ("B",), approved(dev, HERE / "reviews.json"))
    records = load(folder / "audits.json")
    by_id = {c.id: (c, r) for c, r in zip(cases, found, strict=True)}
    for item in batch.decisions:
        case, result = by_id[item.id]
        audit = Audit(reviewer=reviewer.strip(), **item.model_dump(exclude={"id"}))
        audit.check(case, result)
        audit = audit.model_copy(update={"release_replay": correct(case, result, audit)})
        records[item.id + "-B"] = audit.model_dump()
    write(folder / "audits.json", records)


def checked_by(reviewers):
    return "person" if reviewers and AI_REVIEWER not in reviewers else "ai"


def labels_checked_by(dev):
    return checked_by({r.reviewer for r in reviewed_labels(dev, HERE / "reviews.json").values()})


class Summary(Strict):
    """Every question counts, including errors. Replays exist only for the correct ones."""

    schema_version: Literal[1] = 1
    run_id: RunID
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
    answers_checked_by: Literal["ai", "person"]
    labels_checked_by: Literal["ai", "person"]
    correct: list[Annotated[str, Field(pattern=r"^D[0-9]{2}$")]]


def publish(run, folder, dev, pages):
    labels = approved(dev, HERE / "reviews.json")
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
    summary = Summary(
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
        labels_checked_by=labels_checked_by(dev),
        correct=[c.id for c in good],
    )
    bundles = {c.id: approved_replay(run, folder, c.id, "B") for c in good}
    for old in REPLAYS.glob("*.json"):
        old.unlink()
    for case_id, payload in bundles.items():
        write(REPLAYS / f"{case_id}-B.json", payload)
    write(SUMMARY, summary.model_dump(mode="json"))
    return summary


def validate_public():
    """CI has no private checkpoints, so confirm that the count and the public files agree."""
    names = sorted(p.stem for p in REPLAYS.glob("*")) if REPLAYS.exists() else []
    if not SUMMARY.exists():
        if names:
            raise ValueError("Recorded answers need a published summary")
        return
    summary = Summary.model_validate(load(SUMMARY))
    dev = load_development()
    if summary.labels_checked_by != labels_checked_by(dev):
        raise ValueError("The site names the wrong reviewer for the expected answers")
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


def excerpt(title, url, text, start, end):
    return {
        "title": title,
        "url": url,
        "before": text[max(0, start - 200) : start],
        "quote": text[start:end],
        "after": text[end : end + 200],
    }


def planted_rows(dev, pages):
    by_source = {p.source: p for p in pages}
    rows = []
    for case in (c for c in dev.cases if c.id in PLANTED):
        wrong = PLANTED[case.id]
        refusal = isinstance(wrong, str)
        claims = []
        for text, fact in zip([] if refusal else wrong, case.facts, strict=False):
            page, span = by_source[fact.source], fact.spans[0]
            url = page.url + "#" + fact.anchor
            claims.append(
                {
                    "text": text,
                    "quotes": [excerpt(page.title, url, page.article, span.start, span.end)],
                }
            )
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


def board(run, folder, dev, pages):
    """Show no earlier verdict, so the reviewer has to form their own."""
    cases, found = results(run, folder, dev, pages)
    titles = {p.source: p.title for p in pages}
    rows = []
    for case, result in zip(cases, found, strict=True):
        passages = {p.id: p for e in result.events if e.type == "retrieval" for p in e.passages}
        claims = []
        for claim in result.claims:
            quotes = []
            for ref in claim.citations:
                p = passages[ref.passage_id]
                quotes.append(
                    excerpt(titles[p.source], p.url + "#" + p.anchor, p.text, ref.start, ref.end)
                )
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
    rows += planted_rows(dev, pages)
    random.Random(run.id).shuffle(rows)
    data = json.dumps({"run": run.id, "rows": rows}, ensure_ascii=False).replace("</", "<\\/")
    template = (HERE / "recorded_board.html").read_text(encoding="utf8")
    BOARD.write_text(template.replace("/*DATA*/", data), encoding="utf8")
    return BOARD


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
