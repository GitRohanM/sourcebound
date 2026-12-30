"""Find the separate requests in a question, without a model.

This only recognizes explicit ones, such as "which … and how …". A list inside one request,
such as "which status and detail", stays together and is left to the grader.
"""

import re
from dataclasses import dataclass

MAX_REQUESTS = 8
IS = r"is|are|was|were"
DO = r"can|could|do|does|did|should|will|would"
PRONOUN = r"i|we|you|it|they|this|that|these|those|there"
# Joined clauses often continue the same request: "yields and is the default", "on a timeout
# and when the client disconnects". Only word order that asks something starts a new one.
CLAUSE = rf"""(?:
    (?:which|what|who|why|how)\b
  | (?:when|where)\s+(?:{IS}|{DO})\b
  | (?:{IS})\s+(?:{PRONOUN})\b
  | (?:{DO})\s+(?:(?:{PRONOUN}|the|an?|my|our|your)\b|(?-i:[A-Z])|\ufffc)
)"""
TELL = r"(?:please\s+)?(?:explain|describe|show|list|name|give|tell)\b"
BREAK = re.compile(
    rf"""
    [,;]?\s+(?:and|or|but)\s+(?:also\s+)?(?={CLAUSE})
  | (?:(?<=[?;])|;)\s+(?:(?:and|or|but|also)\s+)*(?={CLAUSE}|{TELL})
    """,
    re.IGNORECASE | re.VERBOSE,
)
# "How and why" and "can and should" are one request with two question words.
# "What does it do and how" is two, because a verb and a question word don't pair up.
PAIRED = tuple(
    re.compile(rf"\b(?:{words})\s+(?:and|or|but)\s+(?:{words})\b", re.IGNORECASE)
    for words in ("which|what|when|where|who|why|how", "can|could|should|will|would|is|are")
)
CODE = re.compile(r"\x60{3}.*?\x60{3}|\x60[^\x60]*\x60", re.DOTALL)
EDGE = " \t\r\n,;"


@dataclass(frozen=True)
class Request:
    id: int
    start: int
    end: int
    text: str


def mask(question):
    """Hide code while keeping every offset, so its punctuation can't split a question."""
    return CODE.sub(lambda m: "\ufffc" * len(m.group()), question)


def split_requests(question: str) -> list[Request]:
    text = mask(question)
    cuts, start = [], 0
    for match in BREAK.finditer(text):
        word = re.search(r"\w*$", text[: match.start()]).start()
        if any(pair.match(text, word) for pair in PAIRED):
            continue
        cuts.append((start, match.start()))
        start = match.end()
    cuts.append((start, len(text)))
    found = []
    for start, end in cuts:
        while start < end and question[start] in EDGE:
            start += 1
        while end > start and question[end - 1] in EDGE:
            end -= 1
        if start < end:
            found.append(Request(len(found) + 1, start, end, question[start:end]))
    return found


def unclear(question: str) -> str | None:
    """Explain what to change when the separate requests can't be told apart reliably."""
    code, _, rest = mask(question).partition("\x60")
    if rest and len(split_requests(code + rest)) > len(split_requests(code)):
        # Without the closing mark, nobody can say where the code ends and the question goes on.
        return "Please close the code in your question with a backtick, then ask again."
    if len(split_requests(question)) > MAX_REQUESTS:
        return f"Please ask at most {MAX_REQUESTS} things in one question."
    return None
