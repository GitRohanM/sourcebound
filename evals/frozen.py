"""Freeze raw articles and model inputs. Never persist database rankings here."""

import gzip
import json
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from ingestion.corpus import (
    COMMIT,
    MANIFEST,
    ROOT,
    SETTINGS,
    check_evidence,
    digest,
    extract,
    load_pages,
)
from ingestion.store import prepare
from retrieval.encoders import DIM, FIXTURE, Encoder, unit_vector

from .dataset import REVISION, load_development

FIXTURES = ROOT / "fixtures"


def metadata():
    return {
        "format": 1,
        "encoder": FIXTURE,
        "dimensions": DIM,
        "settings": SETTINGS,
        "encoder_code": digest((ROOT / "retrieval/encoders.py").read_text(encoding="utf8")),
        "commit": COMMIT,
        "revision": REVISION,
    }


def write_gzip(path: Path, obj):
    payload = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    path.write_bytes(gzip.compress(payload, mtime=0))


def read_gzip(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def inputs(dev, pages, encoder):
    index = prepare(pages, encoder)
    if index.revision != REVISION:
        raise ValueError("Pinned corpus has changed. Revalidate labels before freezing.")
    return {
        **{digest("document", t): t for t in index.inputs.values()},
        **{
            digest("query", encoder.query(c.question)): encoder.query(c.question) for c in dev.cases
        },
    }


def refresh():
    """Explicit trusted command. The only supported CI encoder is the offline fixture."""
    checkout = ROOT / "data/pinned"
    pages = load_pages(checkout, full=True)
    dev = load_development()
    dev.verify(pages)
    encoder = Encoder(FIXTURE)
    values = inputs(dev, pages, encoder)
    articles = {}
    for source in MANIFEST["sources"]:
        path = checkout / "site" / urlsplit(source["url"]).path.strip("/") / "index.html"
        article = BeautifulSoup(path.read_text(encoding="utf8"), "html.parser").find("article")
        articles[source["key"]] = str(article)
    if unpack_articles(articles) != pages:
        raise ValueError("Article serialization changed the corpus")
    vectors = {key: encoder.embed([value])[0] for key, value in sorted(values.items())}
    FIXTURES.mkdir(exist_ok=True)
    write_gzip(FIXTURES / "articles.json.gz", articles)
    write_gzip(
        FIXTURES / "vectors.json.gz",
        {"metadata": metadata(), "vectors": vectors, "checksum": digest(vectors)},
    )
    print(f"Frozen {len(pages)} articles and {len(vectors)} distinct inputs")


def unpack_articles(articles):
    return [extract(s, articles[s["key"]]) for s in MANIFEST["sources"]]


def read_pages():
    pages = unpack_articles(read_gzip(FIXTURES / "articles.json.gz"))
    check_evidence(pages)
    if prepare(pages, Encoder()).revision != REVISION:
        raise ValueError("Frozen pages or tokenizer no longer match the corpus")
    return pages


class FrozenEncoder(Encoder):
    def __init__(self, bundle, expected):
        super().__init__(FIXTURE)
        self.vectors = bundle["vectors"]
        if (
            bundle["metadata"] != metadata()
            or set(self.vectors) != set(expected)
            or digest(self.vectors) != bundle["checksum"]
        ):
            raise ValueError("Stale frozen vectors. Run the trusted refresh after review.")
        for vector in self.vectors.values():
            unit_vector(vector)

    def embed(self, texts, *, query=False):
        self.calls += 1
        return [self.vectors[digest("query" if query else "document", t)] for t in texts]


def load_encoder(dev, pages):
    bundle = read_gzip(FIXTURES / "vectors.json.gz")
    return FrozenEncoder(bundle, inputs(dev, pages, Encoder()))
