"""Explicit requests are found by the server, before any model sees the question."""

import pytest

from apps.api.requests import MAX_REQUESTS, split_requests, unclear
from apps.api.starters import STARTERS


def parts(question):
    found = split_requests(question)
    assert [r.id for r in found] == list(range(1, len(found) + 1))
    assert all(question[r.start : r.end] == r.text for r in found)
    return [r.text for r in found]


STREAM = "Which response class streams events"
INVALID = "which exception handles invalid request bodies?"


@pytest.mark.parametrize(
    "joint", [", and ", " and ", "\nand ", "; ", "? ", ", and also ", "? And ", " or ", ", but "]
)
def test_punctuation_does_not_change_the_requests(joint):
    first, second = parts(STREAM + joint + INVALID)
    assert first.rstrip("?") == STREAM and second == INVALID


@pytest.mark.parametrize(
    ("question", "second"),
    [
        ("Which class streams events and how do I use it?", "how do I use it?"),
        ("What value is set for the header, and why?", "why?"),
        ("How is the header set, and is it cached?", "is it cached?"),
        ("How do I upload files and can OpenAPI describe them?", "can OpenAPI describe them?"),
        ("How do I upload files and does `File` read them?", "does `File` read them?"),
        ("Which class streams events? Explain the exception too.", "Explain the exception too."),
        ("What is stored and where is it kept?", "where is it kept?"),
        ("What does Depends do, and how do I cache it?", "how do I cache it?"),
        ("What does Depends do and does it cache results?", "does it cache results?"),
    ],
)
def test_explicit_second_requests_are_found(question, second):
    assert parts(question)[1:] == [second]


@pytest.mark.parametrize(
    "question",
    [
        # One request with a list, or two question words
        "What status and detail does the missing item produce?",
        "How do I copy a stored model and convert it to JSON?",
        "How and why does the dependency run once?",
        "Which headers can and should I send?",
        # Words that continue the same request
        "How do I declare a dependency that yields and is cached?",
        "Which field is required and is the primary key?",
        "What happens on a timeout and when the client disconnects?",
        "When both models exist, which one wins?",
        "I use Depends. How do I disable caching?",
        # Code
        "What does `a; how do I b` print?",
        "What does `x and which y` do?",
        "Explain ```\nx = 1; what = 2? how = 3\n``` line by line",
    ],
)
def test_one_request_stays_whole(question):
    assert parts(question) == [question]
    assert unclear(question) is None


def test_starters_are_clear():
    assert not any(unclear(question) for question in STARTERS.values())
    assert len(split_requests(STARTERS["dev-06"])) == 2


def test_an_uncertain_split_asks_the_person():
    assert "backtick" in unclear("What does `Depends do, and how do I cache it?")
    assert unclear("What does `Depends do?") is None  # One request either way
    many = " and ".join(["what is a header"] * (MAX_REQUESTS + 1))
    assert str(MAX_REQUESTS) in unclear(many)
    assert unclear(many.removesuffix(" and what is a header")) is None
