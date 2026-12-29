"""Record twelve preselected live answers once each, review them by hand, then publish all results."""

import argparse
import asyncio
import json
from pathlib import Path
from statistics import median
from time import monotonic
from typing import Annotated, Literal

from pydantic import Field

from apps.api.contracts import Error, Strict
from apps.api.database import Store
from apps.api.providers import FAST, Live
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
from .dataset import HERE, approved, load_development, verify_manifest
from .frozen import read_pages

SUMMARY = PUBLIC / "recorded.json"
REPLAYS = PUBLIC.parent / "replays"
BOARD = ROOT / "data/recorded-review.html"
CALLS = 3  # Embed, grade and write. A refusal stops after two.
TIMEOUT = 45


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
            result, _ = await Trial(store, live, "B", cfg.timeout).run(query, scope)
            used += result.costs.calls
            last = result.events[-1]
            if isinstance(last, Error) and last.code == "quota":
                return "quota"
            checkpoint(
                folder / (case.id + ".json"), run, case, scope, result.model_dump(mode="json")
            )
            done = len(RECORDED) - len(pending(run, folder, dev))
            print(
                f"{done}/12  {case.id}  {getattr(last, 'code', None) or result.outcome}", flush=True
            )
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


class Batch(Strict):
    format: Literal["sourcebound-recorded-v1"]
    run: RunID
    decisions: list[Decision] = Field(min_length=1, max_length=len(RECORDED))


def import_reviews(run, folder, dev, pages, source, reviewer):
    if not reviewer.strip():
        raise ValueError("Supply a reviewer handle")
    batch = Batch.model_validate_json(source.read_bytes())
    if batch.run != run.id or len({d.id for d in batch.decisions}) != len(batch.decisions):
        raise ValueError("This file belongs to a different recording")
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
    kinds = {c.id: c.expected == "answer" for c in choose(load_development(), "recording")}
    if (
        names != [i + "-B" for i in sorted(summary.correct)]
        or not set(summary.correct) <= kinds.keys()
        or sum(kinds[i] for i in summary.correct) != summary.answered
        or len(summary.correct) != summary.answered + summary.declined
        or len(summary.correct) + summary.errors > len(RECORDED)
        or any(load(REPLAYS / (n + ".json"))["run_id"] != summary.run_id for n in names)
    ):
        raise ValueError("The recorded score and the public answers disagree")


def board(run, folder, dev, pages):
    cases, found = results(run, folder, dev, pages)
    titles = {p.source: p.title for p in pages}
    rows = []
    for case, result in zip(cases, found, strict=True):
        passages = {p.id: p for e in result.events if e.type == "retrieval" for p in e.passages}
        last = result.events[-1]
        rows.append(
            {
                "id": case.id,
                "fingerprint": blank_audit(case, result)["fingerprint"],
                "question": case.question,
                "answerable": case.expected == "answer",
                "outcome": result.outcome,
                "message": getattr(last, "message", ""),
                "facts": [f.claim for f in case.facts],
                "missing": case.missing,
                "claims": [
                    {
                        "text": claim.text,
                        "quotes": [
                            {
                                "title": titles[passages[ref.passage_id].source],
                                "url": passages[ref.passage_id].url
                                + "#"
                                + passages[ref.passage_id].anchor,
                                "before": passages[ref.passage_id].text[
                                    max(0, ref.start - 200) : ref.start
                                ],
                                "quote": ref.quote,
                                "after": passages[ref.passage_id].text[ref.end : ref.end + 200],
                            }
                            for ref in claim.citations
                        ],
                    }
                    for claim in result.claims
                ],
            }
        )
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
        import_reviews(run, folder, dev, pages, args.import_reviews, args.reviewer)
        print("Imported")
    else:
        print(publish(run, folder, dev, pages))


if __name__ == "__main__":
    main()
