"""Find the separate requests in a question, without a model.

This recognizes four explicit forms: another question, another command ("and explain …"),
another action ("how do I copy … and convert …") and another target of a plural question
("what are the URLs for … and …"). Any other list, such as "which status and detail", stays
together and is left to the grader.
"""

import re
from dataclasses import dataclass

MAX_REQUESTS = 8
FLAGS = re.IGNORECASE | re.VERBOSE
IS = r"is|are|was|were"
DO = r"can|could|do|does|did|should|will|would"
PRONOUN = r"i|we|you|it|they|this|that|these|those|there"
DET = r"the|an?|my|our|your"
# A name is capitalized or code. Code is already hidden behind this placeholder.
NAME = r"(?:(?-i:[A-Z])|\ufffc)"
# Joined clauses often continue the same request: "yields and is the default", "on a timeout
# and when the client disconnects". Only word order that asks something starts a new one.
CLAUSE = rf"""(?:
    (?:which|what|who|why|how)\b
  | (?:when|where)\s+(?:{IS}|{DO})\b
  | (?:{IS})\s+(?:{PRONOUN})\b
  | (?:{DO})\s+(?:(?:{PRONOUN}|{DET})\b|{NAME})
)"""
TELL = r"(?:please\s+)?(?:explain|describe|show|list|name|give|tell)\b"
# "Name", "list" and "show" are also nouns, so inside a sentence they need an object.
COMMAND = rf"""(?:please\s+)?(?:
    (?:explain|describe)\s+\S
  | (?:show|list|name|give|tell)\s+(?:me|us|all|every|each|how|why|what|which|when|where|{DET})\b
)"""
BREAK = re.compile(
    rf"""
    [,;]?\s+(?:and|or|but)\s+(?:also\s+)?(?={CLAUSE})
  | (?:(?<=[?;])|;)\s+(?:(?:and|or|but|also)\s+)*(?={CLAUSE}|{TELL}|(?:{IS}|{DO})\s+\S)
    # After a question mark, anything that ends in another one is a question too.
  | (?<=\?)\s+(?:(?:and|or|but|also)\s+)*(?=[^?]*[\w\ufffc][^?]*\?)
  | [,;]?\s+and\s+(?:(?:also|then)\s+)*(?P<command>(?={COMMAND}))
  | (?P<comma>,)?\s+and\s+(?:also\s+)?(?P<named>(?=(?:{IS})\s+{NAME}\S*\s+\w))
    # "Which class streams events, how do I use it?"
  | (?P<splice>,)\s+(?=(?:what|who|why|how|when|where)\s+(?:{IS}|{DO})\s+
        (?:(?:{PRONOUN}|{DET})\b|{NAME}))
    """,
    FLAGS,
)
# "How and why" and "can and should" are one request with two question words.
# "What does it do and how" is two, because a verb and a question word don't pair up.
PAIRED = tuple(
    re.compile(rf"\b(?:{words})\s+(?:and|or|but)\s+(?:{words})\b", re.IGNORECASE)
    for words in (
        "which|what|when|where|who|why|how",
        "can|could|should|will|would|is|are",
        "explain|describe|show|list|name|give|tell",
    )
)
ASKS = re.compile(
    rf"\W*(?:(?:which|what|who|why|how|{IS}|{DO})\b|(?:when|where)\s+(?:{IS}|{DO})\b)", FLAGS
)
# "…, which exception handles …" is a second question or a remark about the first one.
EITHER = re.compile(
    rf",\s+which\s+(?!(?:{IS}|{DO}|has|have|{PRONOUN}|{DET})\b|{NAME})\w+\s+(?!(?:{DET}|it)\b)\w",
    FLAGS,
)

# "How do I copy a model and convert the result": two actions, so two things to answer.
STEPS = re.compile(
    rf"""\bhow\s+to\s+
  | \bhow\s+(?:{DO})\s+(?:(?:{DET})\s+)?\S+\s+
  | ^\W*(?:{DO})\s+(?:i|we|you)\s+
    """,
    FLAGS,
)
# Words that are verbs when they follow "and". Others also need an article or "it" after them:
# "and cache the response" is an action, but "read and write timeouts" is a list.
VERBS = r"""(?:add|allow|apply|attach|catch|choose|configure|connect|convert|copy|create|customize
  |declare|define|delete|deploy|disable|enable|ensure|exclude|extract|fetch|generate|get|handle
  |hide|ignore|include|inject|install|make|merge|modify|omit|override|parse|pass|prevent|protect
  |provide|put|raise|receive|register|remove|rename|render|replace|require|restrict|retrieve
  |reuse|send|serialize|serve|set|skip|specify|transform|turn|validate|verify|wrap)"""
NOT_VERBS = rf"""(?:{DET}|{PRONOUN}|{IS}|{DO}|has|have|had|be|not|no|only|also|then|both|either
  |all|any|each|every|some|in|on|at|by|for|from|to|with|without|of|as|into|onto|across|between
  |under|over|inside|outside|before|after|during|within|through|via|per|against|around|until
  |since|like|than|plus|if|when|while|where|because|so|keep|leave
  |\w+ing|\w*[^\We]ed|\w*[^\Ws]s|\w+ly)\b"""
ACTION = rf"""(?:
    {VERBS}\s+(?!(?:and|or)\b)[\w\ufffc"'\u201c\u2018]
  | (?!{NOT_VERBS})[a-z]+\s+(?:(?:{DET}|its|their|them)\b|it\b(?!\s+\w{{2,}}s\b))
)"""
NEXT_ACTION = re.compile(
    rf"""
    (?:,?\s+and|;)\s+(?:(?:also|then|\w+ly)\s+)*(?={ACTION})
  | ,\s+(?:then\s+)?(?={ACTION}[^?;]*\sand\s+(?:(?:also|then)\s+)*{ACTION})
    """,
    FLAGS,
)
BARE_VERBS = re.compile(r"\w+(?:\s*,\s*\w+)*")

# "What are the URLs for the docs and the schema": one subject with two targets.
TARGETS = re.compile(
    rf"""\b(?:(?:what|which)\s+(?:are|were)|{TELL}(?:\s+(?:me|us))?)\s+
    (?:[^\s,;?]+\s+){{0,5}}?\w+s\s+(?:for|of)\s+(?=\S)""",
    FLAGS,
)
NEXT_TARGET = re.compile(
    rf",?\s+and\s+|,\s+(?=(?:(?:{DET})\b|{NAME})[^?;]*\sand\s+(?:(?:{DET})\b|{NAME}))", FLAGS
)
NAMED = re.compile(NAME, FLAGS)
ARTICLE = re.compile(rf"\b(?:{DET})\b", FLAGS)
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


def clauses(text):
    """Separate questions and commands."""
    start = 0
    for match in BREAK.finditer(text):
        piece = text[start : match.start()]
        word = re.search(r"\w*$", text[: match.start()]).start()
        if any(pair.match(text, word) for pair in PAIRED):
            continue
        # "How do I title and describe a route" has one object for both verbs.
        if match["command"] is not None and not has_object(piece):
            continue
        # "Which field is required and is Optional" continues the same request.
        joined = match["named"] is not None and not match["comma"]
        if joined and re.search(rf"\b(?:{IS})\b", piece, re.IGNORECASE):
            continue
        # "If I install two layers, how does it …" needs its first half.
        if match["splice"] and not ASKS.match(piece):
            continue
        yield start, match.start()
        start = match.end()
    yield start, len(text)


def has_object(piece):
    lead = STEPS.search(piece)
    return not lead or not BARE_VERBS.fullmatch(piece[lead.end() :].strip())


def actions(text, start, end):
    """Separate the actions of one "how do I" question."""
    lead = STEPS.search(text[start:end])
    if lead:
        for match in NEXT_ACTION.finditer(text, start + lead.end(), end):
            if has_object(text[start : match.start()]):
                yield start, match.start()
                start = match.end()
    yield start, end


def targets(text, start, end):
    """Separate the targets of one plural question. Its shared subject belongs to none of them."""
    lead = TARGETS.search(text[start:end])
    found = []
    if lead:
        first = start + lead.end()
        for match in NEXT_TARGET.finditer(text, first, end):
            left, right = text[first : match.start()], match.end()
            article = ARTICLE.search(left)
            if re.search(r"\b(?:between|both)\b", left, re.IGNORECASE):
                continue
            # "The request and response models" shares its last word, so it stays whole.
            # So does "errors the client and the server raise".
            if not NAMED.match(left) and (
                (article and article.start())
                or not (NAMED.match(text, right) or ARTICLE.match(text, right))
            ):
                continue
            found.append((first, match.start()))
            first = right
        if found:
            return [*found, (first, end)]
    return [(start, end)]


def split_requests(question: str) -> list[Request]:
    text = mask(question)
    found = []
    for clause in clauses(text):
        for step in actions(text, *clause):
            for start, end in targets(text, *step):
                while start < end and question[start] in EDGE:
                    start += 1
                while end > start and question[end - 1] in EDGE:
                    end -= 1
                if start < end:
                    found.append(Request(len(found) + 1, start, end, question[start:end]))
    return found


def unclear(question: str) -> str | None:
    """Explain what to change when the separate requests can't be told apart reliably."""
    text = mask(question)
    code, _, rest = text.partition("\x60")
    if rest and len(split_requests(code + rest)) > len(split_requests(code)):
        # Without the closing mark, nobody can say where the code ends and the question goes on.
        return "Please close the code in your question with a backtick, then ask again."
    requests = split_requests(question)
    if len(requests) > MAX_REQUESTS:
        return f"Please ask at most {MAX_REQUESTS} things in one question."
    for request in requests:
        piece = text[request.start : request.end]
        if ASKS.match(piece) and EITHER.search(piece):
            return "Please write each question as its own sentence, then ask again."
    return None
