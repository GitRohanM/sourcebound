"""Qualify a reviewed semantic snapshot using saved vectors only."""

from dataclasses import dataclass

from evals.dataset import load_development
from evals.frozen import read_pages
from evals.semantic import SavedEncoder, load_saved
from ingestion.store import Index, candidates, prepare, stage
from retrieval.corpus import digest
from retrieval.encoders import PREFERRED
from retrieval.indexes import INDEXES


@dataclass(frozen=True)
class Snapshot:
    pages: list
    encoder: SavedEncoder
    index: Index
    question: str

    @classmethod
    def load(cls):
        pages = read_pages()
        dev = load_development()
        dev.verify(pages)
        encoder = load_saved(dev, pages)
        index = prepare(pages, encoder)
        if index.revision != INDEXES[PREFERRED]:
            raise ValueError("Unreviewed index revision")
        return cls(pages, encoder, index, dev.cases[0].question)

    def stage_and_check(self, db):
        revision = self.index.revision
        if stage(db, self.pages, self.encoder) != revision:
            raise ValueError("Unexpected staged revision")
        # stage() can reuse a revision or cached embeddings. Validate those too.
        docs = db.execute(
            """select source, title, url, content_hash, article from documents
               where revision=%s order by source""",
            (revision,),
        ).fetchall()
        if [tuple(d.values()) for d in docs] != sorted(
            (p.source, p.title, p.url, p.content_hash, p.article) for p in self.pages
        ):
            raise ValueError("Staged documents differ from the reviewed pages")
        chunks = db.execute(
            """select id,source,heading,anchor,start_offset,end_offset,body,
                      content_hash,symbols,encoder,input_hash
               from passages where revision=%s order by id""",
            (revision,),
        ).fetchall()
        if [tuple(p.values()) for p in chunks] != sorted(self.index.rows):
            raise ValueError("Staged passage mismatch")
        vectors = db.execute(
            """select input_hash, embedding from embeddings
               where encoder=%s and input_hash=any(%s)""",
            (PREFERRED, list(self.index.inputs)),
        ).fetchall()
        if len(vectors) != len(self.index.inputs):
            raise ValueError("Missing staged vectors")
        for row in vectors:
            text = self.index.inputs[row["input_hash"]]
            if row["embedding"].to_list() != self.encoder.vectors[digest("document", text)]:
                raise ValueError("Stored vectors differ from the reviewed bundle")
        hits = candidates(db, self.question, self.encoder, candidate=revision, method="vector")
        if not hits or any(h["revision"] != revision for h in hits) or self.encoder.calls:
            raise ValueError("Semantic smoke check failed")

    def check_catalog(self, db, revision):
        db.execute("select set_config('sourcebound.revision', %s, true)", (revision,))
        rows = db.execute(
            "select id, chunks, revision, encoder from ready_documents order by id"
        ).fetchall()
        if not rows or any(r["revision"] != revision for r in rows):
            raise ValueError("Missing serving revision")
        if revision == self.index.revision and (
            [(r["id"], r["chunks"]) for r in rows]
            != sorted((p.source, len(p.passages)) for p in self.pages)
            or any(r["encoder"] != PREFERRED for r in rows)
        ):
            raise ValueError("Incomplete serving catalog")
