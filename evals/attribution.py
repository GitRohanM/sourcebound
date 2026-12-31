"""Say who checked a result, and keep that true after later reviews.

Two published results are older than this record, so `evals/data/attribution.json` pins what each
said about its reviewers. Later runs save it in their private folder before the first question.
Only the kind of reviewer is ever published, never a name.
"""

from typing import Literal

from apps.api.contracts import Digest, Strict
from ingestion.corpus import digest

from .compare.report import RunID
from .compare.runs import load, write
from .dataset import DATA, reviewed_labels
from .review import AI_REVIEWER

PUBLIC = DATA / "attribution.json"
SAVED = "labels.json"

Reviewer = Literal["ai", "person", "mixed"]


def checked_by(reviewers) -> Reviewer:
    kinds = {"ai" if name == AI_REVIEWER else "person" for name in reviewers}
    return "mixed" if len(kinds) > 1 else kinds.pop() if kinds else "ai"


class Run(Strict):
    answers: Reviewer
    labels: Reviewer


class Attribution(Strict):
    """`search_labels` describes today's review list. `runs` describes the past and stays as it is."""

    runs: dict[RunID, Run]
    search_labels: Reviewer


class Label(Strict):
    fingerprint: Digest
    checked_by: Literal["ai", "person"]


class Labels(Strict):
    run: RunID
    labels: dict[str, Label]
    checksum: Digest


def published() -> Attribution:
    return Attribution.model_validate(load(PUBLIC))


def freeze(folder, run, cases, reviews):
    """Call this before the first question, once every expected answer is approved."""
    labels = {
        c.id: {"fingerprint": c.fingerprint, "checked_by": checked_by({reviews[c.id].reviewer})}
        for c in cases
    }
    write(folder / SAVED, {"run": run.id, "labels": labels, "checksum": digest(run.id, labels)})


def labels_checked_by(folder, run, cases) -> Reviewer:
    path = folder / SAVED
    if not path.exists():
        if run.id in (runs := published().runs):
            return runs[run.id].labels
        raise ValueError("This run did not save who checked its expected answers")
    raw = load(path)
    saved = Labels.model_validate(raw)
    if (
        saved.run != run.id
        or saved.checksum != digest(run.id, raw["labels"])
        or {key: label.fingerprint for key, label in saved.labels.items()}
        != {c.id: c.fingerprint for c in cases}
    ):
        raise ValueError("The saved record of who checked the expected answers doesn't match")
    kinds = {label.checked_by for label in saved.labels.values()}
    return kinds.pop() if len(kinds) == 1 else "mixed"


def check_result(result):
    """A published result keeps the reviewers it was published with."""
    pinned = published().runs.get(result.run_id)
    if pinned is None:
        if result.schema_version == 1:
            raise ValueError("An older result needs a pinned record of its reviewers")
        return
    if (result.answers_checked_by, result.labels_checked_by) != (pinned.answers, pinned.labels):
        raise ValueError("A published result names the wrong reviewer")


def check_search(dev):
    """The search scores are measured again on every change, so they follow today's reviews."""
    answerable = {c.id for c in dev.cases if c.expected == "answer"}
    reviews = reviewed_labels(dev, DATA / "reviews.json")
    now = checked_by({r.reviewer for key, r in reviews.items() if key in answerable})
    if published().search_labels != now:
        raise ValueError(
            f'The search test names the wrong reviewer. Set search_labels to "{now}" in '
            "evals/data/attribution.json"
        )
