"""Score keyword, Gemini vector and hybrid search on the reviewed questions.

Saved vectors make the scores reproducible. Only embed() contacts Gemini.
"""

import argparse
import base64
import json
import os
from array import array
from itertools import batched

from ingestion.corpus import digest
from ingestion.store import connect, prepare
from retrieval.encoders import BATCH, PREFERRED, Encoder, unit_vector
from retrieval.indexes import INDEXES

from .__main__ import report, run, save
from .dataset import DATA, approved, load_development, verify_manifest
from .frozen import FIXTURES, read_gzip, read_pages, write_gzip
from .scoring import METHODS, validate_baseline

BUNDLE = FIXTURES / "semantic-vectors.json.gz"
SCORES = DATA / "semantic.json"


def pack(values):
    """PostgreSQL stores 32-bit floats, so nothing is lost by saving that precision."""
    return base64.b64encode(array("f", unit_vector(values)).tobytes()).decode()


def unpack(text):
    return unit_vector(array("f", base64.b64decode(text, validate=True)).tolist())


def inputs(dev, pages):
    encoder = Encoder(PREFERRED)
    index = prepare(pages, encoder)
    if index.revision != INDEXES[PREFERRED]:
        raise ValueError("The saved pages do not match the Gemini index")
    documents = {digest("document", t): t for t in index.inputs.values()}
    queries = {
        digest("query", text): text for text in (encoder.query(c.question) for c in dev.cases)
    }
    return documents, queries


class SavedEncoder(Encoder):
    def __init__(self, bundle, expected):
        super().__init__(PREFERRED)
        if (
            bundle["encoder"] != PREFERRED
            or bundle["revision"] != INDEXES[PREFERRED]
            or set(bundle["vectors"]) != set(expected)
            or digest(bundle["vectors"]) != bundle["checksum"]
        ):
            raise ValueError("The saved Gemini vectors do not match the pages and questions")
        self.checksum = bundle["checksum"]
        self.vectors = {key: unpack(text) for key, text in bundle["vectors"].items()}

    def embed(self, texts, *, query=False):
        return [self.vectors[digest("query" if query else "document", t)] for t in texts]


def load_saved(dev, pages):
    documents, queries = inputs(dev, pages)
    return SavedEncoder(read_gzip(BUNDLE), documents.keys() | queries.keys())


def embed(dev, pages):
    """Embed every passage and question again. Write nothing unless every vector is valid."""
    documents, queries = inputs(dev, pages)
    jobs = [(documents, keys, False) for keys in batched(documents, BATCH)]
    jobs += [(queries, keys, True) for keys in batched(queries, BATCH)]
    encoder, vectors = Encoder(PREFERRED, call_limit=len(jobs)), {}
    for texts, keys, query in jobs:
        found = encoder.embed([texts[key] for key in keys], query=query)
        vectors.update(zip(keys, map(pack, found), strict=True))
    vectors = dict(sorted(vectors.items()))
    write_gzip(
        BUNDLE,
        {
            "encoder": PREFERRED,
            "revision": INDEXES[PREFERRED],
            "checksum": digest(vectors),
            "vectors": vectors,
        },
    )
    return len(jobs)


def score(db, dev, pages, encoder):
    reviewed = approved(dev, DATA / "reviews.json")
    traces = run(db, dev, pages, encoder, expected=INDEXES[PREFERRED])
    current = report(dev, verify_manifest(dev), reviewed, traces, encoder=PREFERRED)
    validate_baseline(current)
    return {**current, "vectors": encoder.checksum}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Compare with the published scores")
    args = parser.parse_args()
    if not os.getenv("SOURCEBOUND_TEST_DATABASE_URL"):
        parser.error("Set SOURCEBOUND_TEST_DATABASE_URL to a migrated test database")
    os.environ["SOURCEBOUND_DATABASE_URL"] = os.environ["SOURCEBOUND_TEST_DATABASE_URL"]
    dev, pages = load_development(), read_pages()
    dev.verify(pages)
    encoder = load_saved(dev, pages)
    with connect() as db, db.transaction(force_rollback=True):
        current = score(db, dev, pages, encoder)
    if args.check:
        # JSON has no tuples, so compare what would be written.
        if json.loads(SCORES.read_text(encoding="utf8")) != json.loads(json.dumps(current)):
            parser.error("The published search scores differ from this run")
    else:
        save(SCORES, current)
    for method in METHODS:
        print(method, current["methods"][method]["overall"])


if __name__ == "__main__":
    main()
