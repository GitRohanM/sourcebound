"""Tie each score to the exact app that earned it.

`evals/data/evaluation.json` describes today's app as hashes. A result keeps the hashes of the app
it tested. If the two differ, the result is still true, but of an earlier version.
"""

import argparse
from typing import Literal, Self

from pydantic import model_validator

from apps.api import grading, providers
from apps.api.budget import REPLY
from apps.api.contracts import Digest, Strict
from apps.api.providers import Settings
from apps.api.workflow import BETA_WORKFLOW_SECONDS
from ingestion.corpus import ROOT, digest
from retrieval.encoders import DIM, PREFERRED
from retrieval.indexes import INDEXES

from .compare.runs import load, write
from .dataset import DATA, load_development, verify_manifest

CURRENT = DATA / "evaluation.json"
SAVED = "evaluation.json"  # Written into a run's folder before its first question.
APP = ("apps/api/*.py", "apps/api/starters.json", "uv.lock")
SEARCH = ("retrieval/*.py", "supabase/migrations/*.sql")


class Parts(Strict):
    app: Digest
    prompts: Digest
    models: Digest
    search: Digest
    corpus: Digest
    questions: Digest
    policy: Digest


class Evaluation(Strict):
    """Hashes only. No path outside the project, date or setting value is included."""

    version: Literal[1] = 1
    parts: Parts
    digest: Digest

    @model_validator(mode="after")
    def adds_up(self) -> Self:
        if self.digest != digest(self.version, self.parts.model_dump()):
            raise ValueError("The fingerprint doesn't match its parts")
        return self


def sources(patterns, root):
    # Reading as text makes Windows and Linux line endings equal.
    return digest(
        {
            path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
            for pattern in patterns
            for path in sorted(root.glob(pattern))
        }
    )


def describe(dev, root=ROOT) -> Evaluation:
    defaults = {name: field.default for name, field in Settings.model_fields.items()}
    parts = Parts(
        app=sources(APP, root),
        prompts=digest(
            providers.SYSTEM,
            providers.REWRITE_INSTRUCTIONS,
            providers.WRITE_INSTRUCTIONS,
            providers.BRIEF,
            grading.LINE_INSTRUCTIONS,
            grading.REQUEST_INSTRUCTIONS,
        ),
        models=digest(providers.FAST, REPLY, PREFERRED, DIM),
        search=sources(SEARCH, root),
        corpus=digest(PREFERRED, INDEXES[PREFERRED]),
        questions=digest(verify_manifest(dev)["split_id"], dev.fingerprint),
        policy=digest(defaults["corrective"], defaults["grade_retry"], BETA_WORKFLOW_SECONDS),
    )
    return Evaluation(parts=parts, digest=digest(1, parts.model_dump()))


def remember(folder, dev):
    """Call this before the first question. Adding it later would describe the wrong app."""
    write(folder / SAVED, describe(dev).model_dump(mode="json"))


def remembered(folder) -> dict:
    """Return the fields for a published result. Runs from before this file existed stay version 1."""
    path = folder / SAVED
    if not path.exists():
        return {"schema_version": 1}
    return {"schema_version": 2, "evaluation": Evaluation.model_validate(load(path))}


def current() -> Evaluation:
    return Evaluation.model_validate(load(CURRENT))


def differences(old: Evaluation, new: Evaluation):
    after = new.parts.model_dump()
    return [name for name, value in old.parts.model_dump().items() if value != after[name]]


def standing(evaluation: Evaluation | None, now: Evaluation) -> Literal["current", "historical"]:
    """A result without a fingerprint is never assumed to describe today's app."""
    return "current" if evaluation and evaluation.digest == now.digest else "historical"


def check(dev):
    now = describe(dev)
    if not CURRENT.exists() or (changed := differences(current(), now)):
        detail = "it is missing" if not CURRENT.exists() else "changed: " + ", ".join(changed)
        raise ValueError(
            f"evaluation.json is out of date ({detail}). Run python -m evals.provenance"
        )
    return now


def main():
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args()
    now = describe(load_development())
    changed = differences(current(), now) if CURRENT.exists() else []
    write(CURRENT, now.model_dump(mode="json"))
    print("Saved", now.digest[:12], "changed: " + (", ".join(changed) or "nothing"))


if __name__ == "__main__":
    main()
