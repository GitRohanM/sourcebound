"""Two opt-in Gemini encoders and a deterministic, non-semantic fixture."""

import hashlib
import math
import os
import re
from collections import Counter

from .corpus import SETTINGS, digest

DIM = 768
BATCH = 16
FIXTURE = "fixture-words-v3"
PREFERRED = "gemini-embedding-2"
COMPARATOR = "gemini-embedding-001"
MODELS = (FIXTURE, PREFERRED, COMPARATOR)


def unit_vector(values, *, normalize=False):
    if len(values) != DIM or not all(math.isfinite(x) for x in values):
        raise ValueError("Malformed embedding")
    norm = math.hypot(*values)
    if not math.isfinite(norm) or norm == 0:
        raise ValueError("Invalid embedding norm")
    if normalize:
        return [x / norm for x in values]
    if abs(norm - 1) >= 0.001:
        raise ValueError("Expected a unit embedding")
    return list(values)


def fixture(text):
    # Stable feature hashing exercises the vector path without reading case labels.
    stop = {
        "this",
        "that",
        "there",
        "they",
        "their",
        "would",
        "could",
        "with",
        "when",
        "what",
        "which",
        "from",
        "will",
        "have",
        "does",
        "your",
        "than",
        "into",
        "then",
        "title",
        "text",
    }
    words = re.findall(r"[a-z0-9]+", text.lower())
    terms = Counter(re.sub(r"(ing|ed|s)$", "", w) for w in words if len(w) > 3 and w not in stop)
    # Small, explicit synonym set calibrated on the starter vocabulary. This is
    # a regression fixture, never a substitute for a semantic model evaluation.
    for term, equivalent in {
        "restrict": "filter",
        "extra": "additional",
        "reuse": "cache",
        "exception": "error",
        "argument": "parameter",
    }.items():
        if term in terms:
            terms[equivalent] += terms.pop(term)
    vec = [0.0] * DIM
    for word, n in terms.items():
        slot = int.from_bytes(hashlib.blake2s(word.encode(), digest_size=4).digest(), "big")
        vec[slot % DIM] += (1 if slot % 2**16 < 32768 else -1) * (1 + math.log(n))
    if not any(vec):
        vec[0] = 1
    return unit_vector(vec, normalize=True)


class Encoder:
    def __init__(self, name=FIXTURE, *, call_limit=0):
        if name not in MODELS:
            raise ValueError("Unknown encoder")
        self.name = name
        self.call_limit = call_limit
        self.calls = 0
        self.client = None

    def document(self, title, text):
        if self.name == COMPARATOR:
            return text
        return f"title: {title} | text: {text}"

    def query(self, text):
        return f"task: search result | query: {text}" if self.name == PREFERRED else text

    def key(self, text):
        return digest(self.name, DIM, SETTINGS, "document", text)

    def embed(self, texts, *, query=False):
        if not 1 <= len(texts) <= BATCH:
            raise ValueError("Invalid batch size")
        if self.name == FIXTURE:
            self.calls += 1
            return [fixture(t) for t in texts]
        if self.calls >= self.call_limit:
            raise RuntimeError("Live request budget unavailable or exhausted")
        self.calls += 1
        vectors = self._gemini(texts, query)
        if len(vectors) != len(texts):
            raise ValueError("Embedding count mismatch")
        return [unit_vector(v, normalize=self.name == COMPARATOR) for v in vectors]

    def _gemini(self, texts, query):
        from google import genai
        from google.genai import types

        if self.client is None:
            self.client = genai.Client(
                api_key=os.environ["GEMINI_API_KEY"],
                http_options=types.HttpOptions(
                    timeout=30000, retry_options=types.HttpRetryOptions(attempts=1)
                ),
            )
        task = "RETRIEVAL_QUERY" if query else "RETRIEVAL_DOCUMENT"
        config = types.EmbedContentConfig(
            output_dimensionality=DIM, task_type=task if self.name == COMPARATOR else None
        )
        # A flat list of parts could pool the batch into a single vector.
        contents = [types.Content(parts=[types.Part.from_text(text=t)]) for t in texts]
        result = self.client.models.embed_content(model=self.name, contents=contents, config=config)
        return [item.values for item in result.embeddings or []]
