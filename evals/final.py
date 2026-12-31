"""Test the recorded app once on the twenty sealed questions. Nothing here prints a question."""

import argparse
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from apps.api.contracts import Digest, Strict
from ingestion.corpus import ROOT, digest

from . import attribution
from .attribution import checked_by
from .compare.report import Commit, Run, RunID
from .compare.runs import RUNS, checkpoint, git, inputs, load, new_run, read_run, review, write
from .dataset import (
    DATA,
    Dataset,
    Review,
    load_development,
    reviewed_labels,
    split_record,
    verify_manifest,
)
from .frozen import read_pages
from .provenance import Evaluation, current, remember, remembered, standing
from .recording import (
    SUMMARY,
    Decision,
    Summary,
    answer_rows,
    ask_each,
    configuration,
    correct,
    fact_excerpt,
    planted_rows,
    refuse_planted,
    save_audits,
    unfinished,
    write_page,
)
from .review import private_set, save_reviews
from .writer import writing

SEALED = ROOT.parent / "sourcebound-private/heldout.json"
RESULT = DATA / "final.json"
QUESTIONS = 20
MINIMUM = 15  # Fewer usable questions would say little about the app.

# Wrong on purpose, from development questions the reviewer has not been shown. A text is a gap the
# page does fill. D28 is true but answers only half of its question.
WRONG_LABELS = {
    "D09": ["The server rejects the upload with an error."],
    "D16": ["Use include_in_schema=True."],
    "D20": "The name of the decorator.",
    "D28": ["Use the :path converter."],
}
WRONG_ANSWERS = {
    "D02": ["The handler receives the digits as text."],
    "D21": ["Use exclude_none=True in model_dump."],
    "D26": ["A preflight OPTIONS request has Origin and Access-Control-Request-Method headers."],
    "D35": "The selected pages do not establish Is short=off false.",
}


@dataclass(frozen=True)
class Sealed:
    data: Dataset
    home: Path
    split: str

    @property
    def ledger(self):
        return self.home / "reviews.json"

    @property
    def folder(self):
        return self.home / ("final-" + self.split)

    @property
    def started(self):
        return (self.folder / "run.json").exists()

    @property
    def pointed_out(self):
        """The planted answers someone told the reviewer about. The public result counts them."""
        path = self.home / "pointed-out.json"
        named = set(load(path)) if path.exists() else set()
        if unknown := len(named - set(WRONG_LABELS)):
            raise ValueError(f"{unknown} IDs in pointed-out.json are not planted answers")
        return named

    def reviews(self):
        return reviewed_labels(self.data, self.ledger) if self.ledger.exists() else {}

    def explain(self, part, needed):
        """Everyday words for a reviewer who doesn't know FastAPI. They stay with the questions.

        A text without any would stand out, so it's all or none.
        """
        path = self.home / "plain-words.json"
        words = load(path).get(part, {}) if path.exists() else {}
        if words and (missing := sum(not words.get(text, "").strip() for text in set(needed))):
            raise ValueError(f"{missing} {part} have no explanation in plain-words.json")
        return words


def open_sealed(dev, pages, path=SEALED):
    held, manifest = private_set(path), verify_manifest(dev)
    if split_record(dev, held) != manifest:
        raise ValueError("The sealed questions changed since the split was locked")
    held.verify(pages)
    return Sealed(held, path.resolve().parent, manifest["split_id"])


# The expected answers. A person has to check them before the app is measured against them.


class LabelDecision(Strict):
    id: Annotated[str, Field(pattern=r"^[DH][0-9]{2}$")]
    fingerprint: Digest
    accepted: bool


class LabelBatch(Strict):
    format: Literal["sourcebound-final-labels-v2"]
    split: Digest
    decisions: list[LabelDecision] = Field(min_length=QUESTIONS, max_length=QUESTIONS)
    planted: list[LabelDecision] = Field(min_length=len(WRONG_LABELS), max_length=len(WRONG_LABELS))


def label_row(case, pages, *, facts=None, missing=None, scope=None):
    """One expected answer with its evidence, or the pages to search when something is missing."""
    by_source = {p.source: p for p in pages}
    facts = [(f.claim, f) for f in case.facts] if facts is None else facts
    missing = case.missing if missing is None else missing
    searched = scope or case.scope or sorted(by_source)
    return {
        "id": case.id,
        "question": case.question,
        "facts": [
            {"text": text, "quotes": [fact_excerpt(by_source, fact, s) for s in fact.spans]}
            for text, fact in facts
        ],
        "missing": missing,
        "pages": [
            {"title": by_source[s].title, "text": by_source[s].article}
            for s in (searched if missing else [])
        ],
    }


def planted_labels(dev, pages):
    rows = []
    for case in (c for c in dev.cases if c.id in WRONG_LABELS):
        wrong = WRONG_LABELS[case.id]
        if isinstance(wrong, str):
            scope = [case.facts[0].source]
            row = label_row(case, pages, facts=[], missing=[wrong], scope=scope)
        else:
            row = label_row(case, pages, facts=list(zip(wrong, case.facts, strict=False)))
        rows.append({**row, "fingerprint": digest(row), "planted": True})
    return rows


def label_board(sealed, dev, pages):
    rows = [{**label_row(c, pages), "fingerprint": c.fingerprint} for c in sealed.data.cases]
    rows += planted_labels(dev, pages)
    quotes = [q["quote"].strip() for r in rows for fact in r["facts"] for q in fact["quotes"]]
    return write_page(
        sealed.home / "final-labels.html",
        rows,
        sealed.split,
        mode="labels",
        title="Check the expected answers",
        key="sourcebound-expected-" + sealed.split[:12],
        file="sourcebound-final-labels.json",
        head={"format": "sourcebound-final-labels-v2", "split": sealed.split},
        words=sealed.explain("questions", [r["id"] for r in rows])
        | sealed.explain("quotes", quotes),
    )


def import_labels(sealed, dev, pages, source, reviewer):
    if checked_by({reviewer.strip()} - {""}) != "person":
        raise ValueError("A person has to check the expected answers")
    if sealed.started:
        raise ValueError("The final test has started, so its expected answers are fixed")
    batch = LabelBatch.model_validate_json(source.read_bytes())
    cases = {c.id: c for c in sealed.data.cases}
    if batch.split != sealed.split or {d.id for d in batch.decisions} != set(cases):
        raise ValueError("This file belongs to a different set of questions")
    refuse_planted(batch.planted, planted_labels(dev, pages))
    records = {}
    for item in batch.decisions:
        if item.fingerprint != cases[item.id].fingerprint:
            raise ValueError(f"Stale decision for {item.id}")
        records[item.id] = Review(
            reviewer=reviewer.strip(),
            fingerprint=item.fingerprint,
            decision="approved" if item.accepted else "rejected",
        )
    save_reviews(sealed.ledger, records)
    return sum(r.decision == "approved" for r in records.values())


# The single run. Every rule below is fixed before the first question is asked.


def usable(sealed):
    reviews = sealed.reviews()
    if len(reviews) != QUESTIONS or checked_by({r.reviewer for r in reviews.values()}) != "person":
        raise ValueError("A person has to check all twenty expected answers first")
    cases = [c for c in sealed.data.cases if reviews[c.id].decision == "approved"]
    if len(cases) < MINIMUM:
        raise ValueError(
            f"Only {len(cases)} expected answers were approved, and {MINIMUM} are needed"
        )
    return cases


def recorded_run():
    return read_run(Summary.model_validate(load(SUMMARY)).run_id)[0]


def check_ready(sealed, dev):
    """Return the questions to ask, or explain what is missing. This changes nothing."""
    cases = usable(sealed)
    config = configuration(dev)
    if config != recorded_run().config:
        raise ValueError("The app changed since its answers were recorded. Record them again first")
    if sealed.started:
        run = Run.model_validate(load(sealed.folder / "run.json"))
        if run.stage != "heldout" or run.config != config:
            raise ValueError("The app changed since the final test started")
    elif git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("Commit your changes before the final test starts")
    return config, cases


def open_test(sealed, dev, *, owner=None):
    with writing(RUNS, owner):
        return _open_test(sealed, dev)


def _open_test(sealed, dev):
    config, cases = check_ready(sealed, dev)
    if not sealed.started:
        run = new_run("heldout", config)
        remember(sealed.folder, dev)
        attribution.freeze(sealed.folder, run, cases, sealed.reviews())
        write(sealed.folder / "run.json", run.model_dump(mode="json"))
    return Run.model_validate(load(sealed.folder / "run.json")), cases


async def ask(cfg, sealed, dev, pages, *, owner=None, **options):
    with writing(RUNS, owner) as lock:
        run, cases = open_test(sealed, dev, owner=lock)
        return await ask_each(lock, cfg, run, sealed.folder, cases, pages, **options)


# The answers, checked by a person and reported in full whatever they show.


class AnswerBatch(Strict):
    format: Literal["sourcebound-final-v1"]
    run: RunID
    decisions: list[Decision] = Field(min_length=1, max_length=QUESTIONS)
    planted: list[Decision] = Field(min_length=len(WRONG_ANSWERS), max_length=len(WRONG_ANSWERS))


def results(sealed, pages):
    if not sealed.started:
        raise ValueError("The final test has not been run yet")
    run, cases = Run.model_validate(load(sealed.folder / "run.json")), usable(sealed)
    if left := len(unfinished(sealed.folder, cases)):
        raise ValueError(f"{left} questions have not been asked yet")
    encoder = run.config.encoder
    return (
        run,
        cases,
        [
            checkpoint(sealed.folder / (c.id + ".json"), run, c, inputs(c, pages, encoder)[1])
            for c in cases
        ],
    )


def answer_board(sealed, dev, pages, *, owner=None):
    with writing(RUNS, owner):
        return _answer_board(sealed, dev, pages)


def _answer_board(sealed, dev, pages):
    run, cases, found = results(sealed, pages)
    rows = answer_rows(cases, found, pages) + planted_rows(dev, pages, WRONG_ANSWERS)
    cited = [q["quote"].strip() for r in rows for claim in r["claims"] for q in claim["quotes"]]
    return write_page(
        sealed.home / "final-answers.html",
        rows,
        run.id,
        mode="answers",
        title="Check the app’s answers",
        key="sourcebound-final-" + run.id,
        file="sourcebound-final-answers.json",
        head={"format": "sourcebound-final-v1", "run": run.id},
        words=sealed.explain("questions", [r["id"] for r in rows]) | sealed.explain("cited", cited),
    )


def import_answers(sealed, dev, pages, source, reviewer):
    if checked_by({reviewer.strip()} - {""}) != "person":
        raise ValueError("A person has to check the answers")
    run, cases, found = results(sealed, pages)
    batch = AnswerBatch.model_validate_json(source.read_bytes())
    refuse_planted(batch.planted, planted_rows(dev, pages, WRONG_ANSWERS))
    labels = {c.id for c in cases}
    save_audits(sealed.folder, run, cases, found, labels, batch, reviewer, release=False)


class Final(Strict):
    """Counts only. No question, answer or case ID leaves the private folder.

    Version 2 adds the fingerprint of the app that was tested.
    """

    schema_version: Literal[1, 2]
    evaluation: Evaluation | None = None
    run_id: RunID
    recording: RunID
    commit: Commit
    split_id: Digest
    writer: Literal["gemini-3.5-flash-lite"]
    grader: Literal["gemini-3.5-flash-lite"]
    encoder: Literal["gemini-embedding-2"]
    left_out: Annotated[int, Field(ge=0, le=QUESTIONS - MINIMUM)]
    answerable: Annotated[int, Field(ge=0)]
    answered: Annotated[int, Field(ge=0)]
    unanswerable: Annotated[int, Field(ge=0)]
    declined: Annotated[int, Field(ge=0)]
    errors: Annotated[int, Field(ge=0)]
    reasons: dict[str, Annotated[int, Field(ge=1)]]
    median_ms: Annotated[float, Field(ge=0)]
    answers_checked_by: Literal["person"]
    labels_checked_by: Literal["person"]
    labels_planted: Literal[4]
    labels_pointed_out: Annotated[int, Field(ge=0, le=4)]

    @model_validator(mode="after")
    def adds_up(self) -> Self:
        if (self.evaluation is None) != (self.schema_version == 1):
            raise ValueError("Only version 2 has a fingerprint, and it needs one")
        asked = self.answerable + self.unanswerable
        if (
            asked + self.left_out != QUESTIONS
            or self.answered > self.answerable
            or self.declined > self.unanswerable
            or self.answered + self.declined + self.errors > asked
            or sum(self.reasons.values()) != self.errors
        ):
            raise ValueError("The final counts do not add up")
        return self


def publish(sealed, pages):
    run, cases, found = results(sealed, pages)
    audits = review(sealed.folder, cases, found, ("B",), {c.id for c in cases})["B"]
    pairs = list(zip(cases, found, strict=True))
    if missing := sum(r.outcome != "error" and c.id not in audits for c, r in pairs):
        raise ValueError(f"{missing} answers still need a person's check")
    good = [c for c, r in pairs if c.id in audits and correct(c, r, audits[c.id])]
    notes = sealed.folder / "failures.json"
    reasons = load(notes) if notes.exists() else {}
    failed = [reasons[c.id] for c, r in pairs if r.outcome == "error"]
    final = Final(
        **remembered(sealed.folder),
        run_id=run.id,
        recording=recorded_run().id,
        commit=run.commit,
        split_id=sealed.split,
        writer=run.config.generator,
        grader=run.config.grader,
        encoder=run.config.encoder,
        left_out=QUESTIONS - len(cases),
        answerable=sum(c.expected == "answer" for c in cases),
        answered=sum(c.expected == "answer" for c in good),
        unanswerable=sum(c.expected != "answer" for c in cases),
        declined=sum(c.expected != "answer" for c in good),
        errors=len(failed),
        reasons=dict(Counter(r.get("grade_failure", r["code"]) for r in failed)),
        median_ms=round(median(r.terminal_ms for r in found)),
        answers_checked_by=checked_by({a.reviewer for a in audits.values()}),
        labels_checked_by=attribution.labels_checked_by(sealed.folder, run, cases),
        labels_planted=len(WRONG_LABELS),
        labels_pointed_out=len(sealed.pointed_out),
    )
    write(RESULT, final.model_dump(mode="json", exclude_none=True))
    return final


def validate_final():
    """CI cannot see the private folder, so report which app the public result describes.

    An older result stays valid for the version it tested. One that claims to describe today's app
    has to have used today's questions too.
    """
    if not RESULT.exists():
        return "missing"
    final = Final.model_validate(load(RESULT))
    attribution.check_result(final)
    state = standing(final.evaluation, current())
    if state == "current" and final.split_id != verify_manifest(load_development())["split_id"]:
        raise ValueError("The final result names today's app but used different questions")
    return state


def status(sealed):
    reviews = sealed.reviews()
    lines = [f"Expected answers checked: {len(reviews)} of {QUESTIONS}"]
    if len(reviews) == QUESTIONS:
        cases = usable(sealed)
        left = len(unfinished(sealed.folder, cases))
        lines += [
            f"Approved: {len(cases)}",
            f"Questions asked: {len(cases) - left} of {len(cases)}",
        ]
        notes = sealed.folder / "failures.json"
        reasons = load(notes) if notes.exists() else {}
        if failed := sum((sealed.folder / (name + ".json")).exists() for name in reasons):
            lines.append(f"Saved as failed: {failed}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--private", type=Path, default=SEALED, help="Path to heldout.json")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--labels", action="store_true", help="Write the expected answers page")
    action.add_argument("--import-labels", type=Path, metavar="FILE")
    action.add_argument("--answers", action="store_true", help="Write the final answers page")
    action.add_argument("--import-answers", type=Path, metavar="FILE")
    action.add_argument("--publish", action="store_true", help="Write the public counts")
    parser.add_argument("--reviewer")
    args = parser.parse_args()
    if bool(args.import_labels or args.import_answers) != bool(args.reviewer):
        parser.error("Use --reviewer with an import")
    dev, pages = load_development(), read_pages()
    try:
        sealed = open_sealed(dev, pages, args.private)
        if args.labels:
            print(label_board(sealed, dev, pages))
        elif args.import_labels:
            count = import_labels(sealed, dev, pages, args.import_labels, args.reviewer)
            print(f"Imported. {count} of {QUESTIONS} approved")
        elif args.answers:
            print(answer_board(sealed, dev, pages))
        elif args.import_answers:
            import_answers(sealed, dev, pages, args.import_answers, args.reviewer)
            print("Imported")
        elif args.publish:
            print(publish(sealed, pages))
        else:
            print(status(sealed))
    except (OSError, ValueError) as exc:
        parser.error(f"Nothing changed. {exc}")


if __name__ == "__main__":
    main()
