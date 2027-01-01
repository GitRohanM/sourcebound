"""The code shown for "show me an example" comes from the docs, never from a model."""

import asyncio

import pytest
from bs4 import BeautifulSoup

from apps.api.contracts import Citation, Passage, Query
from apps.api.database import Scope
from apps.api.evidence import Answer, Draft, Grade, Part
from apps.api.examples import code_blocks, find_example, parse
from apps.api.main import create_app
from apps.api.providers import Fixture, Settings
from apps.api.requests import wants_code, without_sample
from apps.api.workflow import NO_CODE, Workflow
from evals.frozen import FIXTURES, read_gzip, read_pages
from retrieval.encoders import FIXTURE

REVISION = "b" * 64
QUESTION = "Which response class streams events"
ASK = QUESTION + ", can you show me an example?"
IMPORTS = [
    "from fastapi import FastAPI",
    "from fastapi.sse import EventSourceResponse",
    "from pydantic import BaseModel",
]


@pytest.fixture(scope="module")
def pages():
    return read_pages()


def passage(page, anchor):
    p = next(p for p in page.passages if p.anchor == anchor)
    return Passage(
        id=p.id,
        revision=REVISION,
        source=p.source,
        heading=p.heading,
        anchor=p.anchor,
        url=page.url,
        text=p.body,
        attempt=1,
        rank=1,
        dense_rank=1,
        lexical_rank=None,
        symbol_rank=None,
        score=0.5,
        matched=[],
    )


@pytest.fixture(scope="module")
def streaming(pages):
    page = next(p for p in pages if p.source == "server-sent-events")
    return passage(page, "stream-sse-with-fastapi")


def cite(p, quote, number=1):
    start = p.text.index(quote)
    return Citation(
        id=f"c{number}", passage_id=p.id, start=start, end=start + len(quote), quote=quote
    )


def test_every_python_block_in_the_docs_is_found_whole(pages):
    articles = read_gzip(FIXTURES / "articles.json.gz")
    real, found = set(), set()
    for page in pages:
        tags = BeautifulSoup(articles[page.source], "html.parser").select("article pre")
        blocks = [tag.get_text().strip("\n") for tag in tags]
        programs = {b for b in blocks if parse(b) is not None and ("def " in b or "class " in b)}
        real |= {(page.source, block) for block in programs}
        for p in page.passages:
            for start, end in code_blocks(p.body):
                code = p.body[start:end]
                if "def " in code or "class " in code:
                    # A long section can be cut in two, so its code may start partway.
                    assert any(block.endswith(code) for block in blocks), code
                    found.add((page.source, code))
    assert len(real) > 100
    assert real <= found


@pytest.mark.parametrize(
    "text",
    [
        "Tip\n\nYou can read more about it.",
        "uvx library-skills",
        "def cut():\n    first = 1\n\n    return first +",
        "def cut():\n    first = 1\n\n    if first:",
    ],
)
def test_words_commands_and_cut_off_functions_are_not_code(text):
    assert not list(code_blocks(text))


def test_picks_the_short_block_that_shares_names_with_the_answer(streaming):
    quotes = [cite(streaming, quote, i) for i, quote in enumerate(IMPORTS, 1)]
    example = find_example(QUESTION, [("Use EventSourceResponse.", quotes)], [streaming])
    assert streaming.text[example.start : example.end] == example.code
    assert '@app.get("/items/stream", response_class=EventSourceResponse)' in example.code
    assert example.code.count("@app.") == 1


def test_uses_only_cited_passages_with_a_real_definition(streaming):
    other = streaming.model_copy(update={"id": "c" * 64, "text": "Only words, and\n\nx = 1"})
    refs = [cite(other, "Only words")]
    assert find_example(QUESTION, [("Use EventSourceResponse.", refs)], [streaming, other]) is None


@pytest.mark.parametrize(
    "question,core",
    [
        (ASK, QUESTION),
        (QUESTION + "? Can you show me an example?", QUESTION + "?"),
        (QUESTION + " and show me an example", QUESTION),
        (QUESTION + "? Show me some code please.", QUESTION + "?"),
        (QUESTION + " with a short code example?", QUESTION),
        (
            "How do I name a route and describe it, with examples?",
            "How do I name a route and describe it",
        ),
        # Nothing is left without these endings, or the wish isn't at the end.
        ("Can you show me an example?", None),
        ("Show me an example of streaming events", None),
        ("Give me the code for a file upload", None),
        ("How do I use yield and can you give an example and explain the steps?", None),
    ],
)
def test_notices_a_wish_for_code(question, core):
    assert wants_code(question)
    assert without_sample(question) == (core or question)


@pytest.mark.parametrize(
    "question",
    [
        QUESTION + "?",
        "In FastAPI's POST chat stream example, which response class streams events?",
        "How do I set a header, for example X-Token?",
        "Show me the status code for created",
        "How do I see the response code?",
        "Explain middleware. Please explain it simply.",
        "What does `show me an example` do?",
    ],
)
def test_leaves_other_questions_alone(question):
    assert not wants_code(question)


class Search:
    def __init__(self, rows):
        self.rows = rows
        self.texts = []

    async def retrieve(self, scope, query, text, attempt, model):
        self.texts.append(text)
        return self.rows, "hybrid"


class Writer(Fixture):
    async def grade(self, question, rows, gaps):
        self.question = question
        quote = rows[0].text.split("\n\n")[0]
        span = cite(rows[0], quote).model_dump(exclude={"id"})
        return Grade(parts=[Part(topic=QUESTION, evidence=[span])])

    async def generate(self, question, grade, *, fallback=False):
        return Answer(claims=[Draft(text="Use EventSourceResponse.", references=[0])])


def run(question, p, **options):
    scope = Scope(REVISION, (p.source,), FIXTURE)
    query = Query(question=question, expected_revision=REVISION, document_ids=[p.source])
    search, model = Search([p]), Writer()

    async def collect():
        stream = Workflow(search, model).events(query, scope, "a" * 32, **options)
        return [event async for event in stream]

    return asyncio.run(collect())[-1], search, model


def test_answer_brings_the_docs_code_and_spares_the_model(streaming):
    done, search, model = run(ASK, streaming, examples=True)
    assert done.outcome == "answered" and done.message == ""
    assert "async def sse_items()" in done.example.code
    # The search still sees everything that was asked.
    assert model.question == QUESTION and search.texts == [ASK]


def test_says_so_when_the_cited_passage_has_no_code(streaming):
    words = streaming.model_copy(update={"text": "Use EventSourceResponse to stream events."})
    done, *_ = run(ASK, words, examples=True)
    assert done.outcome == "answered" and done.message == NO_CODE
    assert "example" not in done.model_dump()


@pytest.mark.parametrize("question,options", [(ASK, {}), (QUESTION + "?", {"examples": True})])
def test_nothing_changes_for_older_clients_or_other_questions(question, options, streaming):
    done, _, model = run(question, streaming, **options)
    assert done.message == "" and "example" not in done.model_dump()
    assert model.question == question


def test_endpoint_passes_the_choice_on():
    app = create_app(Settings())
    parameters = app.openapi()["paths"]["/api/v1/query/stream"]["post"]["parameters"]
    assert {"name": "examples", "in": "query"}.items() <= next(
        p for p in parameters if p["name"] == "examples"
    ).items()
