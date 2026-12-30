"""Local review packets. Held-out labels never enter the development runner."""

import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, ValidationError

from ingestion.corpus import ROOT

from .dataset import (
    DATA,
    Dataset,
    Record,
    Review,
    approved,
    load_development,
    reviewed_labels,
    split_record,
    verify_manifest,
)
from .frozen import read_pages
from .review_board import render_board

# Name an AI check honestly in the ledger. It is a first pass, not a person's review.
AI_REVIEWER = "claude (AI)"


class Decision(Record):
    id: str
    fingerprint: str
    decision: Literal["approved", "rejected"]


class Batch(Record):
    format: Literal["sourcebound-development-v1"]
    dataset: str
    decisions: list[Decision] = Field(min_length=1, max_length=40)


def save_reviews(ledger, records):
    # Never truncate the ledger if writing an updated set of decisions fails.
    with NamedTemporaryFile(dir=ledger.parent, delete=False) as tmp:
        staged = Path(tmp.name)
    try:
        data = {key: value.model_dump() for key, value in records.items()}
        staged.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf8")
        staged.replace(ledger)
    finally:
        staged.unlink(missing_ok=True)


def import_decisions(dev, ledger, source, reviewer):
    if dev.split != "development":
        raise ValueError("Only development decisions can be imported")
    verify_manifest(dev)
    if not reviewer.strip() or reviewer.strip() == "YOUR_REVIEWER_ID":
        raise ValueError("A reviewer identifier is required")
    if source.stat().st_size > 65536:
        raise ValueError("Expected a small development export")
    batch = Batch.model_validate_json(source.read_bytes())
    if batch.dataset != dev.fingerprint:
        raise ValueError("This export belongs to a different development set")
    earlier = reviewed_labels(dev, ledger)
    # A person's decision replaces an AI check, but never another person's decision.
    records = {key: r for key, r in earlier.items() if r.reviewer != AI_REVIEWER}
    fingerprints = {c.id: c.fingerprint for c in dev.cases}
    for item in batch.decisions:
        if fingerprints.get(item.id) != item.fingerprint:
            raise ValueError("Unknown case or stale label in export")
        if item.id in records:
            raise ValueError(f"Duplicate or previously reviewed case {item.id}")
        records[item.id] = Review(
            reviewer=reviewer.strip(), decision=item.decision, fingerprint=item.fingerprint
        )
    save_reviews(ledger, {**earlier, **records})


def packet(dataset, pages, path):
    links = {
        p.source: (
            ROOT / "data/pinned/site" / urlsplit(p.url).path.strip("/") / "index.html"
        ).as_uri()
        for p in pages
    }
    lines = [
        "# Sourcebound label review",
        "",
        f"Split `{dataset.split}` · {len(dataset.cases)} cases",
        "",
        (
            "Check facts, scope, missing evidence and overlap with other questions. "
            "Compare each excerpt with the full pinned page before approving the label."
        ),
        "",
        f"Corpus `{dataset.revision}`",
    ]
    for case in dataset.cases:
        scope = (
            ", ".join(f"[{s}]({links[s]})" for s in case.scope)
            if case.scope
            else "all indexed pages"
        )
        lines.extend(
            [
                "",
                f"## {case.id} · {case.kind} · {case.family}",
                "",
                case.question,
                "",
                f"Expected **{case.expected}** · Pages {scope}",
            ]
        )
        for fact in case.facts:
            local = links[fact.source]
            lines.extend(["", f"- {fact.claim} [Pinned section]({local}#{fact.anchor})"])
            for span in fact.spans:
                lines.extend(
                    [
                        "",
                        f"  Offsets `[{span.start}, {span.end})`",
                        "",
                        "  > " + span.quote.replace("\n", "\n  > "),
                    ]
                )
        lines.extend(f"- Missing evidence — {gap}" for gap in case.missing)
        lines.extend(["", f"Label fingerprint `{case.fingerprint}`"])
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf8")


def private_set(path):
    path = path.resolve()
    if path.is_relative_to(ROOT) or path.name != "heldout.json":
        raise ValueError("Keep heldout.json outside the Git checkout")
    data = Dataset.model_validate_json(path.read_bytes())
    if data.split != "heldout":
        raise ValueError("Expected a held-out file")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private", type=Path, help="Path to heldout.json outside the checkout")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--record", nargs=2, metavar=("CASE", "FINGERPRINT"))
    action.add_argument("--import-decisions", type=Path, metavar="FILE")
    parser.add_argument("--decision", choices=["approved", "rejected"])
    parser.add_argument("--reviewer")
    args = parser.parse_args()
    reviewer = (args.reviewer or "").strip()
    if args.import_decisions and (args.private or args.decision):
        parser.error("Imports accept only development exports with their own decisions")
    if (args.record or args.import_decisions) and (not reviewer or reviewer == "YOUR_REVIEWER_ID"):
        parser.error("Record a human decision with a reviewer identifier")
    pages = read_pages()
    dev = load_development()
    dev.verify(pages)
    dataset = dev
    folder = DATA
    output = ROOT / "data/development-review.md"
    manifest = DATA / "split.json"
    if args.private:
        dataset = private_set(args.private)
        dataset.verify(pages)
        folder = args.private.resolve().parent
        output = folder / "heldout-review.md"
        record = split_record(dev, dataset)
        if manifest.exists() and json.loads(manifest.read_text()) != record:
            raise ValueError(
                "The split is locked. Version and independently review any replacement."
            )
        if not manifest.exists():
            manifest.write_text(json.dumps(record, indent=2) + "\n", encoding="utf8")
    verify_manifest(dev)
    ledger = folder / "reviews.json"
    if not ledger.exists():
        ledger.write_text("{}\n", encoding="utf8")
    if args.import_decisions:
        try:
            import_decisions(dev, ledger, args.import_decisions, reviewer)
        except ValidationError:
            parser.error("No decisions imported. Check the batch format and review ledger.")
        except (OSError, ValueError) as exc:
            parser.error(f"No decisions imported. {exc}")
    elif args.record:
        key, fingerprint = args.record
        if not args.decision:
            parser.error("Choose approved or rejected")
        if (key, fingerprint) not in {(c.id, c.fingerprint) for c in dataset.cases}:
            parser.error("Case or fingerprint does not match the current packet")
        records = reviewed_labels(dataset, ledger)
        records[key] = Review(reviewer=reviewer, decision=args.decision, fingerprint=fingerprint)
        save_reviews(ledger, records)
    packet(dataset, pages, output)
    print(f"{dataset.split}: {len(approved(dataset, ledger))} of {len(dataset.cases)} approved")
    print(output)
    if not args.private:
        board = output.with_suffix(".html")
        board.write_text(render_board(dev, pages, ledger), encoding="utf8")
        print(board)
        session = output.with_name("review-session.html")
        session.write_text(render_board(dev, pages, ledger, interactive=True), encoding="utf8")
        print(session)


if __name__ == "__main__":
    main()
