"""Local review packets. Held-out labels never enter the development runner."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

from ingestion.corpus import ROOT

from .dataset import (
    HERE,
    Dataset,
    Review,
    approved,
    load_development,
    split_record,
    verify_manifest,
)
from .frozen import read_pages
from .review_board import render_board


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
    parser.add_argument("--record", nargs=2, metavar=("CASE", "FINGERPRINT"))
    parser.add_argument("--decision", choices=["approved", "rejected"])
    parser.add_argument("--reviewer")
    args = parser.parse_args()
    pages = read_pages()
    dev = load_development()
    dev.verify(pages)
    dataset = dev
    folder = HERE
    output = ROOT / "data/development-review.md"
    manifest = HERE / "split.json"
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
    if args.record:
        key, fingerprint = args.record
        reviewer = (args.reviewer or "").strip()
        if not args.decision or not reviewer or reviewer == "YOUR_REVIEWER_ID":
            parser.error("Record a human decision with a reviewer identifier")
        if (key, fingerprint) not in {(c.id, c.fingerprint) for c in dataset.cases}:
            parser.error("Case or fingerprint does not match the current packet")
        records = json.loads(ledger.read_text(encoding="utf8"))
        records[key] = Review(
            reviewer=reviewer, decision=args.decision, fingerprint=fingerprint
        ).model_dump()
        ledger.write_text(json.dumps(records, indent=2, sort_keys=True) + "\n", encoding="utf8")
    packet(dataset, pages, output)
    print(f"{dataset.split}: {len(approved(dataset, ledger))} of {len(dataset.cases)} approved")
    print(output)
    if not args.private:
        board = output.with_suffix(".html")
        board.write_text(render_board(dev, pages, ledger), encoding="utf8")
        print(board)


if __name__ == "__main__":
    main()
