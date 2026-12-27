"""Source and query normalization shared by offline indexing and online search."""

import hashlib
import json
import re

SETTINGS = {"extractor": 1, "tokenizer": "words-punctuation-v1", "max_tokens": 700, "overlap": 80}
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
