"""Find the docs' own code for someone who asks for an example. No model writes or changes it."""

import ast
import re

from .contracts import MAX_CODE, Example, Passage

CODE_NAME = re.compile(r"[A-Za-z_]\w*")
DEFINITIONS = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


def parse(text):
    """Read text as a program, or return None. A word or a sentence is not a program."""
    try:
        body = ast.parse(text).body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    # "Tip" and "3" are valid Python too, but they do nothing.
    if any(isinstance(n, ast.Expr) and not isinstance(n.value, ast.Call | ast.Await) for n in body):
        return None
    return body


def code_blocks(text):
    """Yield the start and end of each complete Python block. Passages keep no code markers."""
    edges = [0, *(m.end() for m in re.finditer(r"\n{2,}", text))]
    ends = [*(m.start() for m in re.finditer(r"\n{2,}", text)), len(text)]
    i = 0
    while i < len(edges):
        # Blank lines also separate the parts of one program, so take the longest one.
        # A page's prose ends it, because it doesn't parse.
        last = None
        for j in range(i, len(edges)):
            if ends[j] - edges[i] > MAX_CODE:
                break
            if parse(text[edges[i] : ends[j]]) is not None:
                last = j
        if last is None:
            i += 1
            continue
        after = text[edges[last + 1] :] if last + 1 < len(edges) else ""
        # An indented line goes on with a function that was cut off here.
        if not after[:1].isspace():
            yield edges[i], ends[last]
        i = last + 1


def names(text):
    """Code names stand out from ordinary words: EventSourceResponse, response_model, GET."""
    found = {w for w in CODE_NAME.findall(text) if "_" in w.strip("_") or re.search("[A-Z]", w[1:])}
    # Nearly every example in these docs has this one, so it says nothing about the topic.
    return found - {"FastAPI"}


def find_example(question: str, claims: list, passages: list[Passage]) -> Example | None:
    """Pick one block from the cited passages: most shared names first, then a quoted one."""
    cited = [ref for _, refs in claims for ref in refs]
    wanted = names(
        " ".join([question, *(text for text, _ in claims), *(ref.quote for ref in cited)])
    )
    best = None
    for order, p in enumerate(passages):
        quotes = [ref for ref in cited if ref.passage_id == p.id]
        if not quotes:
            continue
        for start, end in code_blocks(p.text):
            code = p.text[start:end]
            if not any(isinstance(node, DEFINITIONS) for node in parse(code)):
                continue
            shared = len(wanted & set(CODE_NAME.findall(code)))
            quoted = any(ref.start < end and ref.end > start for ref in quotes)
            # Without a shared name, a cited section's own code still shows what it describes.
            key = (-shared, not quoted, order, end - start, start)
            if best is None or key < best[0]:
                best = key, Example(passage_id=p.id, start=start, end=end, code=code)
    return best and best[1]
