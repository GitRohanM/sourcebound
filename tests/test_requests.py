"""Explicit requests are found by the server, before any model sees the question."""

import pytest

from apps.api.requests import MAX_REQUESTS, Route, route, split_requests, unclear
from apps.api.starters import STARTERS
from evals.dataset import load_development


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
        # A named subject
        ("Which class streams? Is RequestError used here?", "Is RequestError used here?"),
        ("Which class streams? is streaming buffered?", "is streaming buffered?"),
        ("Which class streams; is `X` used here?", "is `X` used here?"),
        ("Which class streams and is `X` used here?", "is `X` used here?"),
        ("Which class streams? And the error class?", "the error class?"),
        ("What is `x`? In the tutorial, how do I set it?", "In the tutorial, how do I set it?"),
        ("Which class streams, how do I use it?", "how do I use it?"),
        # Another command
        ("Which class streams and explain the error.", "explain the error."),
        ("Which class streams, and please show me the error.", "please show me the error."),
        ("Explain streaming\nand describe the errors.", "describe the errors."),
        # Another action
        ("How do I copy a stored model and convert it to JSON?", "convert it to JSON?"),
        ("HOW DO I COPY A MODEL AND CONVERT THE RESULT?", "CONVERT THE RESULT?"),
        ("How can I require an ID and\ndeclare a query?", "declare a query?"),
        ("How do I check a body; cache the result?", "cache the result?"),
        ("Explain how to read a file and then close it.", "close it."),
        (
            "How do I read r\u00e9sum\u00e9 text and convert the \U0001f680?",
            "convert the \U0001f680?",
        ),
        ("How do I copy the model and copy the file?", "copy the file?"),
    ],
)
def test_explicit_second_requests_are_found(question, second):
    assert parts(question)[1:] == [second]


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What are the URLs for the docs and the schema?", ["the docs", "the schema?"]),
        ("What are the urls for swagger ui and the schema?", ["swagger ui", "the schema?"]),
        ("What are the defaults for `a and b` and `c`?", ["`a and b`", "`c`?"]),
        (
            "List the URLs for the docs, the schema, and ReDoc.",
            ["the docs", "the schema", "ReDoc."],
        ),
        (
            "How do I copy a model, convert it to JSON, and return it?",
            ["How do I copy a model", "convert it to JSON", "return it?"],
        ),
    ],
)
def test_targets_and_actions_keep_their_own_words(question, expected):
    assert parts(question) == expected


@pytest.mark.parametrize(
    "question",
    [
        # One request with a list, or two question words
        "What status and detail does the missing item produce?",
        "How and why does the dependency run once?",
        "Which headers can and should I send?",
        # Words that continue the same request
        "How do I declare a dependency that yields and is cached?",
        "Which field is required and is the primary key?",
        "What happens on a timeout and when the client disconnects?",
        "When both models exist, which one wins?",
        "I use Depends. How do I disable caching?",
        "How do I create, read, and update the model?",
        "How do I read and write files?",
        "How do I limit read and write timeouts?",
        "How do I share state between requests and across the app?",
        "How do I set the status code and headers the client sees?",
        "How do I log the request and data it contains?",
        "How do I title and describe a route?",
        "How can I change some fields and leave the rest untouched?",
        "How do I declare a path parameter and a query parameter?",
        "Which arguments name and describe a tag?",
        "Which field is required and is Optional by default?",
        "What are the names of the request and response models?",
        "What are the types of errors the client and the server raise?",
        "What are the rules for traffic between the client and the server?",
        "If I install two layers, how does it order them?",
        "How do I set the header, which is required?",
        "How do I set the header, which FastAPI adds by default?",
        "Which class streams events? Thanks!",
        # Code
        "What does `a; how do I b` print?",
        "What does `x and which y` do?",
        "Explain ```\nx = 1; what = 2? how = 3\n``` line by line",
    ],
)
def test_one_request_stays_whole(question):
    assert parts(question) == [question]
    assert unclear(question) is None


def test_known_questions_are_clear_and_split_only_where_two_things_are_asked():
    questions = STARTERS | {case.id: case.question for case in load_development().cases}
    assert len(questions) == 48
    assert not any(unclear(question) for question in questions.values())
    several = {key for key, question in questions.items() if len(split_requests(question)) > 1}
    assert several == {"dev-05", "dev-06", "dev-07"} | {f"D{n}" for n in range(24, 36)}
    assert all(len(split_requests(questions[key])) == 2 for key in several)


def test_an_uncertain_split_asks_the_person():
    # A second question, or a remark about the first one? Nobody can tell.
    assert "own sentence" in unclear("Which class streams, which exception handles bad bodies?")
    assert unclear("When both models exist, which one wins?") is None
    assert "backtick" in unclear("What does `Depends do, and how do I cache it?")
    assert unclear("What does `Depends do?") is None  # One request either way
    many = " and ".join(["what is a header"] * (MAX_REQUESTS + 1))
    assert str(MAX_REQUESTS) in unclear(many)
    assert unclear(many.removesuffix(" and what is a header")) is None


@pytest.mark.parametrize(
    "question",
    [
        "Is it possible to upload a file in FastAPI?",
        "IS IT POSSIBLE TO UPLOAD A FILE?",
        "Does it matter which order I declare routes in FastAPI?",
        "Does it make a difference whether middleware is added first?",
        "Is it safe to rely on Depends for caching?",
        "Is it better to use `Depends` or a global?",
        "Would it be possible to stream events over POST?",
        "Is it possible for a client to send two files?",
        "Is it worth using background tasks for email?",
        "Is it true that FastAPI validates response data?",
        # The pronoun refers to something in the same question.
        "Is it possible to upload a file and save it?",
        "Which class streams events and how do I use it?",
        "How do I copy a model and change it?",
        "What does `use it` print?",
    ],
)
def test_a_question_that_names_its_subject_stands_alone(question):
    assert route(question) is Route.STANDALONE


@pytest.mark.parametrize(
    "question",
    [
        "What about it?",
        "What about streaming and validation?",
        "And the header?",
        "Why?",
        "Can I use it?",
        "How do I disable it?",
        "Is it possible?",
        "Is it possible to use it with FastAPI?",
        "Is it possible to do that?",
        "Is it possible to disable that header in FastAPI?",
        "Is it safe to use in production?",
        "Is that possible to change?",
        "Does it matter?",
        "Does it matter which one I use?",
        "Does it matter which order I declare them?",
        "Does it matter whether FastAPI caches it?",
        # Here "it" is a real thing that was named earlier.
        "Is it able to handle large files?",
        "Is it cached by default?",
        "Does it work if I use Redis?",
        "Does it support files that arrive slowly?",
    ],
)
def test_a_question_without_its_own_subject_is_a_follow_up(question):
    assert route(question) is Route.FOLLOW_UP


def test_known_questions_stand_alone_and_unclear_ones_are_ambiguous():
    questions = [*STARTERS.values(), *(case.question for case in load_development().cases)]
    assert {route(question) for question in questions} == {Route.STANDALONE}
    assert route("What does `Depends do, and how do I cache it?") is Route.AMBIGUOUS


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("What is the Swagger UI URL", "is OpenAPI enabled by default?"),
        ("What is the Swagger UI URL", "is ReDoc enabled by default?"),
        ("What is the Swagger UI URL", "is `openapi_url` set by default?"),
        ("What is the Swagger UI URL", "is the schema public?"),
        ("what is the swagger ui url", "is openapi enabled by default?"),
        ("What does `is it` and `and is X on` print", "is OpenAPI enabled by default?"),
        ("Where are the docs", "are API keys needed?"),
        ("Is CORS enabled", "is Swagger UI served locally?"),
        ("How do I change the docs URL", "is OpenAPI enabled by default?"),
        ("What value does the header use", "is caching disabled?"),
    ],
)
@pytest.mark.parametrize("joint", [" and ", ", and ", "\nand ", " and also ", "; "])
def test_compound_coverage_does_not_depend_on_a_comma(first, second, joint):
    assert parts(first + joint + second) == [first, second]
    assert unclear(first + joint + second) is None


@pytest.mark.parametrize(
    "question",
    [
        "Which field is required and is Optional by default?",
        "Which field is required, and is Optional by default?",
        "Which field is required and is the primary key?",
        "How do I declare a dependency that yields and is cached?",
        "How do I declare a field that is required and is Optional by default?",
        "What is required and is cached automatically?",
        "What is the value and is cached?",
        "How and why is the header set and is cached?",
        "What does `URL and is OpenAPI enabled` print?",
        "Explain ```\nx is A and is B on\n``` line by line",
    ],
)
def test_compound_coverage_keeps_a_shared_subject_together(question):
    assert parts(question) == [question]
    assert unclear(question) is None


@pytest.mark.parametrize(
    "question",
    [
        # One field described twice, or a second question? The wording allows both.
        "Which setting is required and is OpenAPI enabled by default?",
        "What is the class that is used for streams and is OpenAPI enabled by default?",
    ],
)
def test_compound_coverage_asks_when_the_wording_allows_both(question):
    assert "own sentence" in unclear(question)
    assert unclear(question.replace(" and is", "? Is")) is None


@pytest.mark.parametrize(
    "question",
    [
        "Is it possible to upload one file in FastAPI?",
        "Is it possible to use one file?",
        "Is it possible to send one header twice?",
        "Does it matter which order I declare one route in?",
        # The question names what "it" is.
        "How do I copy a model and change it?",
        "I use Depends. How do I use it with FastAPI?",
        "When I have a model, how do I use it in a route?",
        "Which class streams events and can I use it with FastAPI?",
        "How do I call `it` with FastAPI?",
        "What does `use it with FastAPI` print?",
        "How do I use FastAPI with it installed?",
    ],
)
def test_route_context_is_not_needed_when_the_subject_is_named(question):
    assert route(question) is Route.STANDALONE


@pytest.mark.parametrize(
    "question",
    [
        "Can I use it with FastAPI?",
        "CAN I USE IT WITH FASTAPI?",
        "How do I use it with FastAPI?",
        "How do I use that in FastAPI?",
        "What is the best way to configure it for production?",
        "In FastAPI, how do I pass it to a route?",
        "Can I use it with FastAPI and which class streams events?",
        "Is it possible to use one?",
        "Is it possible to use one of them?",
        "Is it possible to upload one in FastAPI?",
        "Does it matter which one I use?",
        "Does it matter which one works with FastAPI?",
    ],
)
def test_route_context_is_needed_when_the_subject_is_missing(question):
    assert route(question) is Route.FOLLOW_UP


@pytest.mark.parametrize(
    "question", [";", ";,", "?", "...", ", ;\n?", "\u2026", "\u2014 !", "\x60", "\x60 \x60"]
)
def test_route_context_punctuation_alone_asks_for_words(question):
    assert "in words" in unclear(question)
    assert route(question) is Route.AMBIGUOUS


@pytest.mark.parametrize(
    "question", ["->", "@", "*", "C++", "\U0001f642", "\u4f60\u597d", "\x60;\x60", "\x60->\x60"]
)
def test_route_context_symbols_and_code_are_not_empty(question):
    assert unclear(question) is None and len(split_requests(question)) == 1


@pytest.mark.parametrize(
    "joint",
    [
        "\n",
        "\n\n",
        "\r\n",
        ". ",
        "! ",
        " & ",
        " + ",
        " plus ",
        " / ",
        " as well as ",
        " - ",
        " -- ",
        "?",
        "?\n- ",
    ],
)
@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("What is Depends", "What is yield"),
        ("How do I add CORS", "How do I add middleware?"),
        ("Explain Depends", "Explain yield."),
        ("In FastAPI, what is Depends", "Can I cache it?"),
        ("Whats a dependency", "Whats a sub-dependency?"),
    ],
)
def test_separators_never_hide_a_question(first, second, joint):
    found = [part.rstrip("?.!") for part in parts(first + joint + second)]
    assert found == [first, second.rstrip("?.!")]
    assert unclear(first + joint + second) is None


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("1. What is Depends 2. What is yield", ["What is Depends", "What is yield"]),
        ("1) What is Depends\n2) What is yield", ["What is Depends", "What is yield"]),
        ("- What is Depends\n- What is yield", ["What is Depends", "What is yield"]),
        ("Two things:\n* What is Depends\n* Explain yield", ["What is Depends", "Explain yield"]),
        # The opening belongs to every item, like the subject of a plural question.
        ("How do I:\n- upload a file\n- set a header", ["upload a file", "set a header"]),
        ("What do these do?\n1. Depends\n2. yield", ["Depends", "yield"]),
        (
            "What is `a`?\n- What is `b`?\n- What is `c`?",
            ["What is `a`?", "What is `b`?", "What is `c`?"],
        ),
        ("Whats a model and whats a schema?", ["Whats a model", "whats a schema?"]),
        (
            "What's the URL and is OpenAPI on by default?",
            ["What's the URL", "is OpenAPI on by default?"],
        ),
        (
            "How do I upload a file, set a header, and return JSON?",
            ["How do I upload a file", "set a header", "return JSON?"],
        ),
        # The app's own advice for a question that can be read both ways
        (
            "Which setting is required. Is OpenAPI enabled by default.",
            ["Which setting is required.", "Is OpenAPI enabled by default."],
        ),
    ],
)
def test_separators_in_lists_keep_each_item(question, expected):
    assert parts(question) == expected
    assert unclear(question) is None


@pytest.mark.parametrize(
    "question",
    [
        # Background, then one question
        "I use Depends. How do I disable caching?",
        "My upload fails\nHow do I fix it?",
        "My upload fails with 422. Why?",
        "I have a model. It has a field. How do I hide it?",
        "I have:\n- a model\n- a route\nHow do I connect them?",
        "How do I send this body:\n- name\n- price",
        "I read the docs. What is Depends. It confuses me.",
        "Hi. What is Depends?",
        # A sentence that only wraps onto the next line
        "Can you tell me\nhow to upload a file?",
        "What happens\nwhen the client disconnects?",
        "How do I upload a file\nin the background?",
        "What does the page say about\nhow requests are validated?",
        # Not separators
        "How & why does it run once in FastAPI?",
        "What is the limit, e.g. is 1 GB fine?",
        "What does Python 3.12. mean here?",
        "How do I set read/write timeouts?",
        "How do I annotate arguments and return types?",
        "What does `a / how do I` print?",
        "Explain ```\n- what is a\n- what is b\n``` line by line",
    ],
)
def test_separators_leave_one_question_whole(question):
    assert parts(question) == [question]
    assert unclear(question) is None


@pytest.mark.parametrize(
    "question",
    [
        "How does it work?",
        "how does that work",
        "What does it do?",
        "What does this mean?",
        "What is it?",
        "What are they?",
        "Why is it needed?",
        "Why does it fail?",
        "Should it be async?",
        "How does it work with nginx?",
        "How long does it take?",
        "Where do I put it?",
        "Which one is better?",
        "Show me an example",
        "Show me an example of it",
        "Can you explain that again?",
        "Explain more, please.",
        "Tell me more",
        "more",
        "Help!",
        "Thanks!",
        "ok",
        "Hello",
        "How does it work? And why?",
    ],
)
def test_vague_questions_need_their_subject(question):
    assert route(question) is Route.FOLLOW_UP


@pytest.mark.parametrize(
    "question",
    [
        "Is it bad to use global variables?",
        "Is it dangerous to expose the docs?",
        "Is it wrong to raise HTTPException in a dependency?",
        "Is it OK to block in an async route?",
        "Why is it important to validate input?",
        "When does it make sense to cache a dependency?",
        "How long does it take to start FastAPI?",
        "Why does it matter which order I declare routes in?",
        # Short, but they name something.
        "middleware",
        "CORS?",
        "`Depends`",
        "How does FastAPI work?",
        "How does yield work?",
        "Show me an example of middleware",
        "What does `it` mean?",
        "Tell me more about background tasks",
        "What is a dependency?",
        "What is one way to upload a file?",
        # The first sentence says what "it" is.
        "My upload fails with 422. Why does it fail?",
        "I use Depends. How does it work?",
        "What is Depends and how does it work?",
        "ファイル",
        # The question shows what "this" is.
        "What does this do?\n\n```\napp = FastAPI()\n```",
        "What is this error: 422 Unprocessable Entity?",
        "What does -> mean?",
    ],
)
def test_vague_words_are_fine_when_the_subject_is_named(question):
    assert route(question) is Route.STANDALONE


@pytest.mark.parametrize(
    "question",
    [
        "Is it able to handle large files?",
        "Is it used to validate data?",
        "Is it going to change?",
        "Is it bad?",
        "Is it bad to use it?",
        "Is it possible to do so?",
    ],
)
def test_vague_openings_with_a_real_subject_still_need_it(question):
    assert route(question) is Route.FOLLOW_UP


ORDINARY = """
How do I install FastAPI?
What is a path parameter?
What is Pydantic used for?
How do I return a list of items?
What is the use of response_model?
How do I use a list as a query parameter?
What is async?
What does status_code do?
What is the difference between async def and def?
When should I use async def?
How do I test my API?
What is an example of a dependency?
How do I make a field optional?
What does 422 mean?
What does the `...` mean in Query?
Why do I get a 422 error?
Does order matter?
How do I use enums?
What is the right way to raise errors?
How do I get the client IP?
What are tags for?
Is there a way to hide a route?
Are query parameters validated?
Is async required?
How do I say a header is required?
What happens when validation fails?
How to deploy?
How to upload multiple files
Path vs Query
Explain middleware
Show me how to stream events
Can a dependency be a class?
What is this framework's default port?
What's yield for?
Which is faster, def or async def?
How do I put a file in S3?
How do I see the docs?
Is it possible for two routes to share a path?
Does it take long to validate large bodies?
Is it more efficient to use yield?
What's the best way to share a database session?
Give me the steps to add CORS.
I want to know how to add CORS
Need help with CORS
Can you help me with uploads?
How can I make it so that uploads are limited?
Is it because of CORS that my request fails?
Will it be faster if I use async def?
"""


@pytest.mark.parametrize("question", ORDINARY.strip().splitlines())
def test_vague_and_separator_rules_leave_ordinary_questions_alone(question):
    assert route(question) is Route.STANDALONE and parts(question) == [question]


def test_vague_this_needs_to_say_which_one():
    assert route("What does this header do?") is Route.FOLLOW_UP
    assert route("How does that class work?") is Route.FOLLOW_UP


URL = "What is the Swagger UI URL"


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        (f"{URL}, is OpenAPI enabled by default?", [URL, "is OpenAPI enabled by default?"]),
        (f"{URL} and is OpenAPI enabled by default?", [URL, "is OpenAPI enabled by default?"]),
        (f"{URL}, and is OpenAPI enabled by default?", [URL, "is OpenAPI enabled by default?"]),
        (f"{URL}, is it public?", [URL, "is it public?"]),
        (f"{URL}?is OpenAPI enabled?", [f"{URL}?", "is OpenAPI enabled?"]),
        (
            f"{URL}, can you show me how to disable OpenAPI?",
            [URL, "can you show me how to disable OpenAPI?"],
        ),
        (
            f"{URL}, could you explain how to disable the docs?",
            [URL, "could you explain how to disable the docs?"],
        ),
        (
            "Which URL serves the docs and is authentication required?",
            ["Which URL serves the docs", "is authentication required?"],
        ),
        (f"{URL}, does fastapi set it?", [URL, "does fastapi set it?"]),
        ("How do I add CORS, are cookies allowed?", ["How do I add CORS", "are cookies allowed?"]),
        # Capital letters don't decide.
        (
            f"{URL} and does fastapi enable OpenAPI by default?",
            [URL, "does fastapi enable OpenAPI by default?"],
        ),
        (
            f"{URL.lower()} and does fastapi enable openapi?",
            [URL.lower(), "does fastapi enable openapi?"],
        ),
        (
            "How do I add CORS and can dependencies use it?",
            ["How do I add CORS", "can dependencies use it?"],
        ),
        # The second verb can be any word.
        (
            "How do I stream a file, does nginx buffer it?",
            ["How do I stream a file", "does nginx buffer it?"],
        ),
        (
            "Do tasks run after the response, and do errors in them matter?",
            ["Do tasks run after the response", "do errors in them matter?"],
        ),
        # A place belongs to the second question.
        (
            f"{URL} and is OpenAPI in the default installation?",
            [URL, "is OpenAPI in the default installation?"],
        ),
        (f"{URL} and is openapi on every route?", [URL, "is openapi on every route?"]),
    ],
)
def test_boundary_cases_find_the_second_question(question, expected):
    assert parts(question) == expected
    assert unclear(question) is None


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("marks", [("1. ", "2. "), ("- ", "- "), ("* ", "* "), ("1) ", "2) ")])
@pytest.mark.parametrize(
    ("first", "second"),
    [
        (f"{URL}?", "Is OpenAPI enabled\n   by default?"),
        ("What is the Swagger UI\n   URL?", "Is OpenAPI enabled by default?"),
        ("What happens\n   when a client disconnects?", "Tell me\n   how to upload a file."),
        ("What is na\u00efve \U0001f680\n   mode?", "What does `- a\n- b` print\n   here?"),
    ],
)
def test_boundary_cases_keep_wrapped_items_whole(first, second, marks, newline):
    first, second = first.replace("\n", newline), second.replace("\n", newline)
    question = f"{marks[0]}{first}{newline}{marks[1]}{second}"
    assert parts(question) == [first, second]
    # A real third question after the list still counts, and a closing remark doesn't.
    assert parts(f"{question}{newline}What is yield?") == [first, second, "What is yield?"]
    assert len(parts(f"{question}{newline}{newline}I use Windows.")) == 2


def test_boundary_cases_keep_the_opening_with_a_wrapped_list():
    question = "How do I:\n- upload a file\n  in the background\n- set a header"
    assert parts(question) == ["upload a file\n  in the background", "set a header"]
    assert parts(question + "\nWhat is yield?")[-1] == "What is yield?"
    assert parts(question + "\n\nAlso what is yield?")[-1] == "what is yield?"


@pytest.mark.parametrize(
    "question",
    [
        "Which field is required and is Optional by default?",
        "Which class is async and can run background tasks?",
        "What is the value and is cached in Redis?",
        "How do I declare a dependency that yields and is cached?",
        "How do I write a route that streams and does not buffer?",
        "If I use a proxy, is OpenAPI still enabled?",
        "When both models exist, does one win?",
        "In production, is OpenAPI enabled?",
        "What does `a, is B on` print?",
        "What if I use a proxy, is OpenAPI still enabled?",
        "What does it mean when a field is required and can be null?",
        "What happens if a route is async and does blocking work?",
        "How do I write tests that call the app and can run in parallel?",
        "How do I upload a file, is it possible?",
        "Which URL serves the docs, do you know?",
        "Which URL serves the docs, could you tell me please?",
        "Which field is public and is also required?",
        "Which field is public and is usually enabled?",
        "Which header sets the origin and is now required?",
        "Which parameter sets the default and is often required?",
        "Which argument sets the status and is sometimes optional?",
        "Which argument sets the alias and is both required?",
    ],
)
def test_boundary_cases_leave_one_question_whole(question):
    assert parts(question) == [question]
    assert unclear(question) is None


@pytest.mark.parametrize(
    "question",
    [
        "Which class streams events and does fastapi enable OpenAPI?",
        "Which setting is required and is OpenAPI in the default installation?",
        "Which setting is required and is authentication enabled?",
    ],
)
def test_boundary_cases_ask_when_both_readings_fit(question):
    assert "own sentence" in unclear(question)


@pytest.mark.parametrize(
    "question",
    [
        "What is GET?",
        "GET?",
        "PUT",
        "WHAT IS GET?",
        "WHAT DOES PUT DO?",
        "HOW DO I USE GET?",
        "What does PUT do?",
        "How do I use GET?",
        "What is `GET`?",
        "What does `put` do?",
        "Is GET better than PUT?",
        "Is it possible to use GET with FastAPI?",
        "What does GET mean, and when do I use PUT?",
        "Can I use one `UploadFile` with FastAPI?",
        "Is it possible to upload one `UploadFile` with FastAPI?",
        "Is it possible to upload two files with FastAPI?",
        "Can I use one file with FastAPI?",
        "If I have a dependency, can I use one with yield?",
        "What does this do: x = 1",
        "What does this mean: 422 Unprocessable Entity",
        "What does this do: `it`",
    ],
)
def test_technical_subject_stands_alone(question):
    assert route(question) is Route.STANDALONE


@pytest.mark.parametrize(
    "question",
    [
        "Where do I put it?",
        "Where do I PUT it?",
        "How do I get one?",
        "What does it get?",
        "HOW DO I GET IT?",
        "WHAT DO I GET?",
        "WHERE DO I PUT IT?",
        "WHERE DO WE PUT THIS?",
        "HOW DO I GET ONE?",
        "Can I use one with FastAPI?",
        "Can I use one in production?",
        "Can I use one of them with FastAPI?",
        "How do I use another one with `Depends`?",
        "Is it possible to upload one with `Depends`?",
        "What does this do: it?",
        "What is this: ?",
        "Can I use this: with FastAPI?",
        "How do I use it on http://localhost:8000?",
    ],
)
def test_technical_subject_that_is_missing_makes_a_follow_up(question):
    assert route(question) is Route.FOLLOW_UP


@pytest.mark.parametrize(
    "question",
    [
        "How do I:\n- ;\n- ,",
        "How do I:\n- ,\n- ;",
        "How do I:\r\n1. ;\r\n2. ...",
        "How do I:\n- upload a file\n- ;",
        "How do I:\n- ;\n- upload a file",
        "- What is yield?\n- ,\n- What is Depends?",
        "1. ;",
        "1. What is the Swagger UI URL?\n2.",
        "- What is the Swagger UI URL?\n- ",
        "* What is the Swagger UI URL?\r\n  *",
        "1)\n2) What is yield?",
        "How do I:\n- upload a file\n-\n- save it",
    ],
)
def test_empty_items_need_words(question):
    assert "every item" in unclear(question)
    assert route(question) is Route.AMBIGUOUS


@pytest.mark.parametrize(
    "question",
    ["How do I:\n- upload a file\n- use `;`", "What do these do?\n- `;`\n- `,`"],
)
def test_empty_items_do_not_include_code(question):
    assert unclear(question) is None


ENDINGS = (
    "can you show me an example?",
    "could you please explain it simply?",
    "can you explain step by step?",
    "can you show me the code?",
    "can you help me with this?",
    "could you give me a short example, please?",
    "please show me an example",
    "give me an example.",
)


@pytest.mark.parametrize("ending", ENDINGS)
@pytest.mark.parametrize("joint", [", ", "? ", " and ", ", and ", "?\n", "; "])
def test_polite_endings_belong_to_the_question(joint, ending):
    question = "How do I upload a file" + joint + ending
    assert parts(question) == [question]
    assert unclear(question) is None and route(question) is Route.STANDALONE


@pytest.mark.parametrize("joint", [", ", "? ", " and "])
@pytest.mark.parametrize(
    "ending",
    [
        "can you show me how to disable OpenAPI?",
        "can you show me, step by step, how to disable OpenAPI?",
        "can you show me an example of middleware?",
        "can you show me an example.py file?",
        "can you explain `yield`?",
        "can you give me the status code?",
        "can you explain how it works?",
    ],
)
def test_polite_endings_with_a_subject_are_still_requests(joint, ending):
    first = "How do I upload a file"
    assert parts(first + joint + ending) == [first + joint.strip(" ,and"), ending]


def test_polite_endings_never_swallow_the_next_question():
    first = "How do I upload a file? Can you show me an example?"
    assert parts(first + " What is yield?") == [first, "What is yield?"]
    assert parts(first + "\nWhat is yield?") == [first, "What is yield?"]


@pytest.mark.parametrize(
    "question",
    [
        "What happens with /items?is active=true in FastAPI?",
        "What does /items?is active return?",
        "Why does http://127.0.0.1:8000/items?show all=1 return a 422?",
        "What does https://example.com/items?can edit=true send?",
        "How do I read a query like ?show all=true in FastAPI?",
        "What does /items?skip=0 do?",
    ],
)
def test_an_address_keeps_its_question_mark(question):
    assert parts(question) == [question]
    assert unclear(question) is None and route(question) is Route.STANDALONE


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("What is at /docs?", "is it public?"),
        ("What is at /docs?", "is OpenAPI enabled?"),
        ("What is at /docs?", "is authentication required?"),
        ("What is at /docs?", "how do I disable it?"),
        ("What does /items return?", "is it async?"),
        ("Can I use GET and/or POST?", "is there a default?"),
        ("What does /items?skip=0 do?", "is it public?"),
    ],
)
def test_a_question_right_after_an_address_still_counts(first, second):
    assert parts(first + second) == [first, second]
    assert parts(first + " " + second) == [first, second]
