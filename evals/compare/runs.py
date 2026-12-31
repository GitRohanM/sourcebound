"""Versioned inputs, case checkpoints, and local human review packets."""

import json
import os
import subprocess
from pathlib import Path
from uuid import uuid4

from pydantic import TypeAdapter

from apps.api.contracts import Query
from apps.api.database import Scope, Store
from evals.dataset import DATA, approved, load_development, verify_manifest
from evals.frozen import read_pages
from ingestion.corpus import ROOT, digest
from retrieval.encoders import FIXTURE
from retrieval.indexes import INDEXES

from .report import Audit, Config, Report, Run, RunID, summarize
from .trial import VARIANTS, Pair, Result, compare

RUNS = ROOT / "data/comparisons"
PUBLIC = ROOT / "apps/web/public/benchmarks"
SCORED = ("heldout", "recording")  # Each question counts once, whatever happens.
PILOT = ("D01", "D14", "D24", "D31", "D36")
# Chosen before any live run. Eight answerable questions, then four with missing evidence.
RECORDED = tuple(f"D{i:02}" for i in (1, 5, 8, 11, 14, 22, 25, 29, 31, 34, 36, 37))
VERSIONED = (
    "apps/api/*.py",
    "ingestion/*.py",
    "retrieval/*.py",
    "retrieval/indexes.json",
    "apps/api/starters.json",
    "evals/compare/*.py",
    "evals/dataset.py",
    "supabase/migrations/*.sql",
    "uv.lock",
)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def write(path: Path, payload):
    path.parent.mkdir(exist_ok=True, parents=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8"
    )
    temp.replace(path)


def write_once(path: Path, payload):
    """Save a scored result that nothing may replace. Raise FileExistsError if there is one."""
    path.parent.mkdir(exist_ok=True, parents=True)
    temp = path.with_name(f"{path.stem}.{uuid4().hex}.tmp")
    try:
        with temp.open("x", encoding="utf-8", newline="\n") as file:
            json.dump(payload, file, indent=2, ensure_ascii=False, sort_keys=True)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        # A link appears complete or not at all. Unlike a rename, it never replaces a file.
        os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def code_hash():
    return digest(
        {
            p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8")
            for pattern in VERSIONED
            for p in sorted(ROOT.glob(pattern))
        }
    )


def configuration(dev, cfg, live, cold, limits):
    encoder = cfg.live_encoder if live else FIXTURE
    return Config(
        corpus=INDEXES[encoder],
        split_id=verify_manifest(dev)["split_id"],
        dataset=dev.fingerprint,
        code=code_hash(),
        encoder=encoder,
        generator="gemini-helium" if live else "extractive-v1",
        grader="gemini-3.5-flash-lite" if live else "overlap-v1",
        max_output_tokens=3072 if live else None,
        prompt=digest((ROOT / "apps/api/providers.py").read_text(encoding="utf-8")),
        timing="cold" if cold else "warm",
        timeout_seconds=cfg.timeout,
        limits=limits,
    )


def new_run(stage, config):
    return Run(
        id=uuid4().hex,
        commit=git("rev-parse", "HEAD"),
        dirty=bool(git("status", "--porcelain", "--", *VERSIONED)),
        stage=stage,
        config=config,
    )


def read_run(run_id):
    folder = RUNS / TypeAdapter(RunID).validate_python(run_id)
    run = Run.model_validate(load(folder / "run.json"))
    if run.id != run_id or run.stage == "heldout":
        raise ValueError("Unexpected run")
    return run, folder


def choose(dev, stage):
    if stage in ("pilot", "recording"):
        by_id = {c.id: c for c in dev.cases}
        return [by_id[i] for i in (PILOT if stage == "pilot" else RECORDED)]
    return dev.cases


def inputs(case, pages, encoder=FIXTURE):
    ids = {p.source for p in pages}
    selected = set(case.scope) if case.scope is not None else ids
    if not selected <= ids:
        raise ValueError("Unknown source")
    revision = INDEXES[encoder]
    return (
        Query(question=case.question, document_ids=case.scope, expected_revision=revision),
        Scope(revision, tuple(sorted(selected)), encoder),
    )


def binding(run, case, scope):
    return digest(run.model_dump(), case.fingerprint, scope.pages)


def checkpoint(path, run, case, scope, raw=None):
    bound = binding(run, case, scope)
    if raw is not None:
        save = write_once if run.stage in SCORED else write
        save(path, {"binding": bound, "result": raw, "checksum": digest(bound, raw)})
    obj = load(path)
    if obj["binding"] != bound or obj["checksum"] != digest(bound, obj["result"]):
        raise ValueError(f"Stale or damaged checkpoint for {case.id}")
    if run.stage in SCORED:
        result = Result.model_validate(obj["result"])
    else:
        result = Pair.model_validate(obj["result"])
    result.check(scope)
    return result


async def execute(folder, run, cases, pages, cfg):
    if not cfg.database_url:
        raise ValueError("Set SOURCEBOUND_API_DATABASE_URL to the migrated API database")
    if run.config.live and cfg.live_encoder != run.config.encoder:
        raise ValueError("Configured encoder differs from this live run")
    if run.config.live and not (
        cfg.gemini_free_verified and cfg.gemini_key and cfg.daily_calls > 0 and cfg.daily_tokens > 0
    ):
        raise ValueError("Verified free access and positive caps are required")
    if run.config.code != code_hash() or run.config.timeout_seconds != cfg.timeout:
        raise ValueError("Run configuration changed")
    store = Store(cfg.database_url.get_secret_value(), cache_queries=False)
    await store.pool.open()
    try:
        docs, encoder = await store.catalog()
        if (docs.revision, encoder) != (run.config.corpus, run.config.encoder) or {
            d.id: d.chunks for d in docs.documents
        } != {p.source: len(p.passages) for p in pages}:
            raise ValueError("Publish the matching frozen index for " + run.config.encoder)
        for i, case in enumerate(cases):
            path = folder / (case.id + ".json")
            query, scope = inputs(case, pages, encoder)
            if path.exists():
                checkpoint(path, run, case, scope)
                continue
            cold = run.config.timing == "cold"
            result = await compare(store, cfg, run.config.live, query, scope, i, cold=cold)
            checkpoint(path, run, case, scope, result.model_dump(mode="json"))
            print(f"Checkpoint {i + 1}/{len(cases)}", flush=True)
    finally:
        await store.pool.close()


def blank_audit(case, result):
    return {
        "fingerprint": digest(case.fingerprint, result.fingerprint),
        "reviewer": "",
        "supported": [None] * len(result.claims),
        "facts": [None] * len(case.facts),
        "correct_refusal": None,
        "release_replay": False,
    }


def review(folder, cases, results, variants, approved_ids):
    """Create the audit worksheet once. Review decisions are never inferred from matching text."""
    path = folder / "audits.json"
    records = load(path) if path.exists() else {}
    template = {}
    audits = {v: {} for v in variants}
    lines = [
        "# Local answer audit",
        "",
        (
            "Check each claim against its exact quote and the surrounding passage. "
            "Mark each required fact separately. A matching quote alone cannot establish truth."
        ),
        "",
        "Use audits.json for decisions. Leave release_replay false unless publication is approved.",
    ]
    for case, result in zip(cases, results, strict=True):
        lines.extend(["", f"## {case.id}", case.question, "", f"Expected {case.expected}"])
        lines.extend(f"- {f.claim}" for f in case.facts)
        lines.extend(f"- Gap — {gap}" for gap in case.missing)
        outcomes = result.outcomes() if isinstance(result, Pair) else {variants[0]: result}
        for v, r in outcomes.items():
            key = case.id + "-" + v
            template[key] = blank_audit(case, r)
            lines.extend(["", f"### {key} · {r.outcome}", getattr(r.events[-1], "message", "")])
            for claim in r.claims:
                lines.extend(["", claim.text])
                lines.extend(
                    f"- {ref.passage_id[:10]} [{ref.start}, {ref.end}) — {ref.quote}"
                    for ref in claim.citations
                )
            if key in records:
                if records[key].get("fingerprint") != template[key]["fingerprint"]:
                    raise ValueError("Stale decision in " + key)
                if records[key].get("reviewer"):
                    if case.id not in approved_ids:
                        raise ValueError("First obtain human label approval for " + case.id)
                    audit = Audit.model_validate(records[key])
                    audit.check(case, r)
                    audits[v][case.id] = audit
        if (
            isinstance(result, Pair)
            and result.b.fingerprint == result.c.fingerprint
            and audits["B"].get(case.id) != audits["C"].get(case.id)
        ):
            raise ValueError("The shared B/C outcome must have the same audit")
    if not path.exists():
        write(path, template)
    elif set(template) != set(records):
        raise ValueError("Unexpected audit keys")
    (folder / "audit.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return audits


def development_pairs(run, folder):
    if run.stage in SCORED:
        raise ValueError("Only development checkpoints can be reviewed here")
    dev = load_development()
    if (
        run.config.dataset != dev.fingerprint
        or verify_manifest(dev)["split_id"] != run.config.split_id
    ):
        raise ValueError("Dataset version changed")
    cases = choose(dev, run.stage)
    pages = read_pages()
    dev.verify(pages)
    pairs = [
        checkpoint(folder / (c.id + ".json"), run, c, inputs(c, pages, run.config.encoder)[1])
        for c in cases
    ]
    return dev, cases, pairs


def development_report(run, folder):
    dev, cases, pairs = development_pairs(run, folder)
    labels = approved(dev, DATA / "reviews.json")
    audits = review(folder, cases, pairs, VARIANTS, labels)
    report = summarize(run, cases, pairs, labels, audits)
    write(folder / "report.json", report.model_dump(mode="json"))
    return report


def publish(report: Report):
    path = PUBLIC / "development.json"
    if path.exists() and report.run.stage == "pilot" and load(path)["run"]["stage"] != "pilot":
        raise ValueError("Cannot replace a complete comparison with a pilot")
    write(path, report.model_dump(mode="json"))
    print("Published", path)


def approved_replay(run, folder, case_id, variant):
    if run.stage == "heldout":
        raise ValueError("Private replays are forbidden")
    dev = load_development()
    if variant not in (("B",) if run.stage == "recording" else VARIANTS):
        raise ValueError("Unknown variant")
    case = next((c for c in choose(dev, run.stage) if c.id == case_id), None)
    if not case:
        raise ValueError("Unknown development case")
    if case.id not in approved(dev, DATA / "reviews.json"):
        raise ValueError("Unapproved label")
    query, scope = inputs(case, read_pages(), run.config.encoder)
    result = checkpoint(folder / (case.id + ".json"), run, case, scope)
    if isinstance(result, Pair):
        result = result.outcomes()[variant]
    audit = Audit.model_validate(load(folder / "audits.json")[case_id + "-" + variant])
    audit.check(case, result)
    if not audit.release_replay or not (
        audit.correct_refusal or (case.expected == "answer" and audit.complete)
    ):
        raise ValueError(
            "Replay requires a supported answer or correct refusal and release approval"
        )
    return {
        "version": 1,
        "mode": "replay",
        "run_id": run.id,
        "case_id": case_id,
        "variant": variant,
        "question": query.question,
        "document_ids": list(scope.pages),
        "revision": scope.revision,
        "events": [e.model_dump(mode="json") for e in result.events],
    }


def replay(run, folder, case_id, variant):
    payload = approved_replay(run, folder, case_id, variant)
    write(PUBLIC.parent / "replays" / f"{case_id}-{variant}.json", payload)
