"""Prepare reviewed vectors locally. Without a confirmed free quota this only reports gaps."""

import argparse
import os
import sys
from itertools import batched
from pathlib import Path
from tempfile import TemporaryDirectory

from evals.dataset import load_development
from evals.frozen import read_gzip, read_pages, write_gzip
from evals.semantic import BUNDLE, SavedEncoder, inputs, pack, unpack
from retrieval.corpus import digest
from retrieval.encoders import BATCH, PREFERRED, Encoder
from retrieval.indexes import INDEXES

MAX_CALLS = 12


def prepare_bundle(bundle, documents, queries, encoder, *, free_verified=False):
    existing = bundle["vectors"]
    if bundle["encoder"] != PREFERRED or bundle["checksum"] != digest(existing):
        raise ValueError("Untrusted prior bundle")
    expected = documents.keys() | queries.keys()
    vectors = {key: existing[key] for key in sorted(expected & existing.keys())}
    for value in vectors.values():
        unpack(value)
    jobs = [
        (texts, keys, query)
        for texts, query in ((documents, False), (queries, True))
        for keys in batched(sorted(texts.keys() - vectors.keys()), BATCH)
    ]
    print(f"Reused {len(vectors)} vectors. Missing batches: {len(jobs)}.")
    if jobs and (
        not free_verified
        or encoder.name != PREFERRED
        or not len(jobs) <= encoder.call_limit <= MAX_CALLS
        or encoder.calls
    ):
        raise ValueError("Missing inputs exceed the confirmed free allowance")
    for texts, keys, query in jobs:
        values = encoder.embed([texts[key] for key in keys], query=query)
        vectors.update(zip(keys, map(pack, values), strict=True))
    result = {
        "encoder": PREFERRED,
        "revision": INDEXES[PREFERRED],
        "vectors": vectors,
        "checksum": digest(vectors),
    }
    SavedEncoder(result, expected)
    return result


def refresh(path: Path, *, limit=0, confirmed=False):
    if os.getenv("CI") or os.getenv("GITHUB_ACTIONS"):
        raise ValueError("Only prepare candidate vectors locally")
    if not 0 <= limit <= MAX_CALLS or (limit and not confirmed):
        raise ValueError("Confirm a separate unbilled project and its remaining quota")
    dev, pages = load_development(), read_pages()
    dev.verify(pages)
    before = read_gzip(path)
    after = prepare_bundle(
        before, *inputs(dev, pages), Encoder(PREFERRED, call_limit=limit), free_verified=confirmed
    )
    if before != after and confirmed:
        with TemporaryDirectory(dir=path.parent) as folder:
            temp = Path(folder) / path.name
            write_gzip(temp, after)
            if read_gzip(temp) != after or read_gzip(path) != before:
                raise ValueError("Bundle changed while preparing vectors")
            temp.replace(path)
        print("Candidate saved locally. Review the vector and score changes before merging.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remaining-free-calls", type=int, default=0)
    parser.add_argument("--confirm-unbilled-project", action="store_true")
    args = parser.parse_args()
    try:
        refresh(
            BUNDLE,
            limit=args.remaining_free_calls,
            confirmed=args.confirm_unbilled_project,
        )
    except Exception as exc:  # noqa: BLE001 - provider errors can contain request details
        sys.exit(f"Stopped ({type(exc).__name__}). Check inputs and free quota before retrying.")
