"""Build a normalized, auditable corpus from the pinned local FastAPI site."""

import hashlib
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
COMMIT = "a2041abbd9a840b67d3e0567852ac548303bbdde"
MANIFEST = json.loads((ROOT / "evals/fastapi-starter.json").read_text(encoding="utf-8"))
SETTINGS = {"extractor": 1, "tokenizer": "words-punctuation-v1", "max_tokens": 700, "overlap": 80}
TOKEN = re.compile(r"\w{1,10}|[^\w\s]")
SYMBOL = re.compile(
    r"(--[A-Za-z][A-Za-z0-9_-]*|[A-Za-z_][A-Za-z0-9_]*(?:-[A-Za-z0-9_]+)*)"
    r"(?:[ \t]*=[ \t]*([A-Za-z0-9_]+))?"
)


def digest(*parts):
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def symbols(text, *, query=False):
    """Match entire identifiers. An assignment in a query must match its value too."""
    found = set()
    for name, value in SYMBOL.findall(text):
        if value or re.search(r"[_-]|[a-z][A-Z]", name):
            if not value or not query:
                found.add(name.lower())
            if value:
                found.add(f"{name}={value}".lower())
    return sorted(found)


@dataclass(frozen=True)
class Passage:
    source: str
    heading: str
    anchor: str
    start: int
    end: int
    body: str

    @property
    def id(self):
        return digest(self.source, self.anchor, self.start, self.body)


@dataclass(frozen=True)
class Page:
    source: str
    title: str
    url: str
    article: str
    passages: list[Passage]

    @property
    def content_hash(self):
        return digest(self.url, self.title, self.article, [p.id for p in self.passages])


def chunks(text):
    """Prefer paragraph and line boundaries, then split oversized lines by token."""
    tokens = list(TOKEN.finditer(text))
    first = 0
    while first < len(tokens):
        limit = min(first + SETTINGS["max_tokens"], len(tokens))
        end = limit
        if end < len(tokens):
            for separator in ("\n\n", "\n"):
                for i in range(limit, first + 499, -1):
                    if separator in text[tokens[i - 1].end() : tokens[i].start()]:
                        end = i
                        break
                else:
                    continue
                break
        start_char = tokens[first].start()
        line_start = text.rfind("\n", 0, start_char) + 1
        if not text[line_start:start_char].strip():
            start_char = line_start
        yield start_char, tokens[end - 1].end()
        if end == len(tokens):
            break
        first = end - SETTINGS["overlap"]


def extract(source, html):
    article = BeautifulSoup(html, "html.parser").find("article")
    if article is None:
        raise ValueError(f"Missing article for {source['key']}")
    for tag in article.select("script, style, nav, a.headerlink, .linenos, .md-content__button"):
        tag.decompose()
    for summary in article.select("details > summary"):
        if summary.get_text(strip=True) == "AI coding agents":
            summary.parent.decompose()
    if re.search(r"\{\s*[*!].*?docs_src[/\\]", article.get_text()):
        raise ValueError(
            f"Unrendered include in {source['key']}. Rebuild from a clean LF checkout."
        )

    blocks = []
    sections = []
    anchors = set()
    for tag in article.find_all(
        ["h1", "h2", "h3", "h4", "h5", "h6", "p", "pre", "li", "tr", "dt", "dd", "summary"]
    ):
        if tag.name.startswith("h"):
            anchor = tag.get("id")
            if not anchor or anchor in anchors:
                raise ValueError(f"Invalid anchor in {source['key']}: {anchor}")
            anchors.add(anchor)
            heading = " ".join(tag.get_text().split())
            blocks = [heading]
            sections.append((heading, anchor, blocks))
        elif sections:
            if tag.name == "pre":
                value = tag.get_text().strip("\n")
            elif tag.name in ("li", "dd") and tag.find(["p", "pre", "li"]):
                value = " ".join(t.strip() for t in tag.find_all(string=True, recursive=False))
            elif tag.name == "tr":
                value = " | ".join(c.get_text(strip=True) for c in tag.find_all(["th", "td"]))
            else:
                value = " ".join(tag.get_text().split())
            if value.strip():
                blocks.append(value)

    if not sections:
        raise ValueError(f"Missing headings in {source['key']}")
    passages, texts = [], []
    offset = 0
    for heading, anchor, blocks in sections:
        text = "\n\n".join(blocks)
        texts.append(text)
        for start, end in chunks(text):
            passages.append(
                Passage(
                    source["key"], heading, anchor, offset + start, offset + end, text[start:end]
                )
            )
        offset += len(text) + 2
    return Page(source["key"], sections[0][0], source["url"], "\n\n".join(texts), passages)


def load_pages(checkout, *, full=False):
    actual = subprocess.check_output(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True
    ).strip()
    if actual != COMMIT:
        raise ValueError(f"Expected FastAPI {COMMIT}, found {actual}")
    subprocess.run(
        [
            "git",
            "-C",
            str(checkout),
            "diff",
            "--quiet",
            "HEAD",
            "--",
            "docs/en",
            "docs_src",
            "scripts/docs.py",
            "uv.lock",
        ],
        check=True,
    )
    pages = []
    for source in MANIFEST["sources"]:
        if not full and source["key"] not in MANIFEST["smoke_sources"]:
            continue
        url = urlsplit(source["url"])
        if url.netloc != "fastapi.tiangolo.com" or not re.fullmatch(
            r"/tutorial/[\w/-]+/", url.path
        ):
            raise ValueError("Unexpected document path")
        path = checkout / "site" / url.path.strip("/") / "index.html"
        pages.append(extract(source, path.read_text(encoding="utf-8")))
    if len({p.url for p in pages}) != (20 if full else 4):
        raise ValueError("Unexpected page count")
    check_evidence(pages)
    return pages


def check_evidence(pages):
    sections = {}
    examples = []
    for page in pages:
        for p in page.passages:
            if page.article[p.start : p.end] != p.body:
                raise ValueError(f"Bad source offsets for {p.id}")
            sections.setdefault((p.source, p.heading), []).append(p)
    for case in MANIFEST["cases"]:
        for evidence in case["evidence"] + case.get("partial_evidence", []):
            key = (evidence["source"], evidence["section"])
            matches = sections.get(key, [])
            after = 0
            for piece in evidence["contains"]:
                # Prefer adjacent ordered evidence. For example "no" also appears
                # inside "no-cache" before the X-Accel-Buffering example.
                occurrences = [
                    (p.start + m.start(), p)
                    for p in matches
                    for m in re.finditer(re.escape(piece), p.body)
                ]
                if not occurrences:
                    raise ValueError(f"Missing expected evidence for {case['id']}: {key}")
                start, p = min(occurrences, key=lambda hit: (hit[0] < after, hit[0]))
                after = start + len(piece)
                examples.append(
                    {
                        "case": case["id"],
                        "source": p.source,
                        "anchor": p.anchor,
                        "passage_id": p.id,
                        "quote": piece,
                        "start": start,
                        "end": start + len(piece),
                    }
                )
    return examples
