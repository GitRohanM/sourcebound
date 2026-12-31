"""Exercise the real grading and streaming code with frozen pages and a simulated SDK."""

import asyncio
import json
import logging
from collections import Counter
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from google.genai import types
from google.genai.errors import APIError
from psycopg import OperationalError
from psycopg_pool import PoolTimeout
from pydantic import ValidationError

from apps.api.budget import Room, path
from apps.api.contracts import Passage, Query, Span, Turn
from apps.api.database import Scope, Store, cache_key
from apps.api.evidence import validate_span
from apps.api.failures import ProviderIssue, classify
from apps.api.grading import (
    LINE_INSTRUCTIONS,
    GradeIssue,
    GradeRepair,
    GradingError,
    LineAssessment,
    RequestAssessment,
    find_topic,
    grading_task,
    numbered_lines,
)
from apps.api.providers import (
    RULES,
    STREAM,
    VALIDATION,
    Assessment,
    Live,
    Quota,
    Settings,
    StorageFailure,
)
from apps.api.starters import STARTERS
from apps.api.workflow import Workflow
from evals.frozen import read_pages
from retrieval.encoders import PREFERRED, Encoder, fixture
from retrieval.indexes import INDEXES
from scripts.validate_beta import audit, pinned_passages

QUESTION = STARTERS["dev-06"]
TOPICS = ("which response class streams events", "which exception should I handle")
SCOPE = Scope(INDEXES[PREFERRED], ("server-sent-events", "handling-errors"), PREFERRED)
RID = "a" * 32
PRIVATE = "private test payload"


@pytest.fixture(scope="module")
def pinned():
    return pinned_passages(SCOPE)


@pytest.fixture(scope="module")
def passages(pinned):
    rows = []
    for rank, target in enumerate(("sse-with-post", "override-request-validation-exceptions"), 1):
        ((key, (src, heading, anchor, url, text)),) = [
            item for item in pinned.items() if item[1][2] == target
        ]
        rows.append(
            Passage(
                id=key,
                revision=SCOPE.revision,
                source=src,
                heading=heading,
                anchor=anchor,
                url=url,
                text=text,
                attempt=1,
                rank=rank,
                dense_rank=rank,
                lexical_rank=None,
                symbol_rank=None,
                score=0.5,
                matched=[],
            )
        )
    return rows


def test_every_frozen_line_fits_the_citation_limit():
    rows = [
        SimpleNamespace(id="a" * 64, text=p.body) for page in read_pages() for p in page.passages
    ]
    grouped, spans = numbered_lines(rows)
    assert len(grouped) == len(rows)
    for group, row in zip(grouped, rows, strict=True):
        assert [line for _, line in group] == [
            line.strip() for line in row.text.splitlines() if line.strip()
        ]
        for key, line in group:
            ref = spans[key]
            assert row.text[ref.start : ref.end] == line == ref.quote


def test_repeated_unicode_lines_map_to_their_own_offsets(passages):
    text = "  🚀 résumé\r\n \n  hello()  \r\n\thello()"
    p = passages[0].model_copy(update={"text": text})
    groups, choices = numbered_lines([p])
    assert groups == [[(1, "🚀 résumé"), (2, "hello()"), (3, "hello()")]]
    assert choices[2].start == text.index("hello()")
    assert choices[3].start == text.rindex("hello()")
    for span in choices.values():
        validate_span(span, [p], SCOPE)
    with pytest.raises(GradingError, match="invalid_evidence"):
        numbered_lines([p.model_copy(update={"text": "x" * 601})])


def decision(topic=TOPICS[0], ids=None):
    request = 2 if topic == TOPICS[1] else 1
    return {"request": request, "topic": topic, "evidence": [1] if ids is None else ids}


CHOICES = {
    key: Span(passage_id="a" * 64, start=key, end=key + 4, quote=f"q{key:03}")
    for key in range(1, 21)
}


def resolve(*parts):
    repairs = Counter()
    raw = json.dumps({"parts": [{"topic": topic, "evidence": ids} for topic, ids in parts]})
    grade = LineAssessment.model_validate_json(raw).resolve(QUESTION, CHOICES, repairs)
    return [(p.topic, [span.start for span in p.evidence]) for p in grade.parts], dict(+repairs)


@pytest.mark.parametrize(
    ("topic", "expected"),
    [
        ("Which response class streams events", TOPICS[0]),
        ("which response class streams events.", TOPICS[0]),
        ("which  response class\nstreams events", TOPICS[0]),
        (
            "FastAPI's POST chat stream example, which response class",
            "FastAPI\u2019s POST chat stream example, which response class",
        ),
    ],
)
def test_harmless_topic_differences_keep_the_wording_of_the_question(topic, expected):
    assert expected in QUESTION
    parts, repairs = resolve((topic, [1]), (TOPICS[1], [2]))
    assert parts == [(expected, [1]), (TOPICS[1], [2])]
    assert repairs == {GradeRepair.TOPIC: 1}


@pytest.mark.parametrize(
    ("ids", "kept", "repairs"),
    [
        ([1], [1], {}),
        ([3, 3, 1, 3], [3, 1], {GradeRepair.REPEATED: 2}),
        ([7, 1, 2, 3, 4, 5, 6], [7, 1, 2, 3, 4], {GradeRepair.EXTRA: 2}),
        ([1, 99, 0, -1], [1], {GradeRepair.UNKNOWN: 3}),
        ([], [], {}),
    ],
)
def test_small_line_mistakes_keep_only_verified_lines(ids, kept, repairs):
    assert resolve((TOPICS[0], ids), (TOPICS[1], [8])) == (
        [(TOPICS[0], kept), (TOPICS[1], [8])],
        repairs,
    )


@pytest.mark.parametrize(
    ("parts", "reason"),
    [
        ([("the class that streams events", [1]), (TOPICS[1], [2])], GradeIssue.TOPIC),
        ([(TOPICS[0] + " and secrets", [1]), (TOPICS[1], [2])], GradeIssue.TOPIC),
        ([("?!", [1]), (TOPICS[1], [2])], GradeIssue.TOPIC),
        ([(TOPICS[0], [1]), (TOPICS[0].upper(), [2])], GradeIssue.DUPLICATE_TOPIC),
        ([(TOPICS[0], [1])], GradeIssue.OMITTED),
        ([(TOPICS[0], [1]), ("Which", [2])], GradeIssue.OMITTED),
        ([(TOPICS[0], [99]), (TOPICS[1], [2])], GradeIssue.REFERENCE),
        ([(TOPICS[0], [1]), (TOPICS[1], [0, -1, 99])], GradeIssue.REFERENCE),
    ],
)
def test_reworded_repeated_or_omitted_topics_still_stop_the_grade(parts, reason):
    with pytest.raises(GradingError) as err:
        resolve(*parts)
    assert err.value.reason == reason


def test_shared_words_cannot_cover_a_clause_through_capitalization():
    question = "Which package do I install, and which encoding carries files?"
    assessment = LineAssessment.model_validate(
        {"parts": [{"topic": "package", "evidence": [1]}, {"topic": "which", "evidence": [2]}]}
    )
    with pytest.raises(GradingError, match="omitted_topic"):
        assessment.resolve(question, CHOICES, Counter())


def test_a_shared_subject_cannot_stand_for_one_of_its_targets():
    question = PAIRS["two-urls"][0]

    def grade(first, second):
        parts = [
            {"request": 1, "topic": first, "evidence": [1]},
            {"request": 2, "topic": second, "evidence": [2]},
        ]
        assessment = RequestAssessment.model_validate({"parts": parts})
        return assessment.resolve(question, CHOICES, Counter())

    # The shared words may come along, but one target has to be named.
    kept = grade("local URLs for Swagger UI", "raw OpenAPI document")
    assert [p.request for p in kept.parts] == kept.required == [1, 2]
    for first in ("local URLs", "Swagger UI and the raw OpenAPI document"):
        with pytest.raises(GradingError, match="invalid_topic"):
            grade(first, "raw OpenAPI document")


def test_one_request_can_have_several_topics():
    parts = [
        {"request": 1, "topic": "response class", "evidence": [1]},
        {"request": 1, "topic": "streams events", "evidence": [2]},
        {"request": 2, "topic": TOPICS[1], "evidence": [3]},
    ]
    grade = RequestAssessment.model_validate({"parts": parts}).resolve(QUESTION, CHOICES, Counter())
    assert [p.request for p in grade.parts] == [1, 1, 2] and grade.required == [1, 2]


def test_topic_offsets_survive_characters_that_grow_when_folded():
    question = "Does stra\u00dfe work, and how is \u201cQuery\u201d declared?"
    assert find_topic('HOW IS "QUERY" DECLARED', question) == "how is \u201cQuery\u201d declared"
    assert find_topic("STRASSE WORK", question) == "stra\u00dfe work"
    assert find_topic("query declared", question) is None


def test_schema_still_asks_for_at_most_five_positive_lines():
    evidence = LineAssessment.model_json_schema()["$defs"]["Selection"]["properties"]["evidence"]
    assert evidence["maxItems"] == 5 and evidence["items"]["minimum"] == 1


def sdk_reply(value, finish=types.FinishReason.STOP):
    return SimpleNamespace(
        text=value, usage_metadata=None, candidates=[SimpleNamespace(finish_reason=finish)]
    )


def simulate(
    rows,
    reply,
    caplog,
    *,
    beta=True,
    question=QUESTION,
    history=(),
    turns=None,
    calls=3,
    tokens=37_500,
    shared=False,
    saved=None,
    pages=None,
    retry=False,
    admit_error=None,
    charge_error=None,
    release_error=None,
):
    """`charge_error` is the number of a charge and the error it raises."""
    caplog.set_level(logging.INFO, logger="uvicorn.error.sourcebound")
    scope = Scope(
        SCOPE.revision, tuple(row.source for row in rows) if pages is None else pages, PREFERRED
    )
    query = Query(
        question=question,
        document_ids=list(scope.pages),
        expected_revision=scope.revision,
        history=turns
        or [
            Turn(question=q, document_ids=list(scope.pages), revision=scope.revision)
            for q in history
        ],
    )
    store = AsyncMock()
    granted, denied = [], []

    async def admit(_tester, request_id, _caps, need_calls, want_calls, need, want, _seconds):
        assert request_id == RID
        if admit_error:
            raise admit_error
        if shared or calls < need_calls or tokens < need:
            return None
        return {"held_calls": min(want_calls, calls), "held_tokens": min(want, tokens)}

    async def charge(_tester, request_id, attempt, _caps, cost):
        assert request_id == RID and attempt == len(granted) + 1
        if charge_error and attempt == charge_error[0]:
            raise charge_error[1]
        return await reserve(cost)

    async def reserve(cost):
        allowed = len(granted) < calls and sum(granted) + cost <= tokens
        (granted if allowed else denied).append(cost)
        return allowed

    async def retrieve(sc, query, text, attempt, model, vector=None):
        if vector is None:
            await model.embed(PREFERRED, Encoder(PREFERRED).query(text))
        return rows, "hybrid"

    async def reserve_shared(calls, tokens, cost):
        return await reserve(cost)

    store.admit.side_effect = admit
    store.charge.side_effect = charge
    store.release.side_effect = release_error
    store.reserve.side_effect = reserve_shared
    store.retrieve.side_effect = retrieve
    store.saved_vector = MagicMock(return_value=saved)
    sdk = MagicMock()
    sdk.__aenter__.return_value = sdk
    sdk.models.embed_content = AsyncMock(
        return_value=types.EmbedContentResponse(
            embeddings=[types.ContentEmbedding(values=fixture(QUESTION))]
        )
    )
    sdk.models.generate_content = AsyncMock(side_effect=reply)
    model = Live(
        Settings(
            beta=beta,
            gemini_free_verified=True,
            gemini_key=PRIVATE,
            daily_calls=12,
            daily_tokens=150000,
            groq_free_verified=False,
            grade_retry=retry,
        ),
        store,
        tester="tester" if beta else None,
        request_id=RID,
        guided=True,
    )
    model.google = MagicMock(return_value=sdk)
    flow = Workflow(store, model, corrective=False)

    async def collect():
        return [
            event
            async for event in flow.events(
                query, scope, RID, tester="tester" if beta else None, timeout_evidence=beta
            )
        ]

    events = asyncio.run(collect())
    lines = [r.message for r in caplog.records if r.name == "uvicorn.error.sourcebound"]
    [log] = [json.loads(line) for line in lines if line.startswith("{")]
    assert all(v not in caplog.text for v in (PRIVATE, question, TOPICS[0], RULES[STREAM][0]))
    assert all(PRIVATE not in event.model_dump_json() for event in events)
    assert store.record.await_count == beta
    assert (store.reserve if beta else store.charge).await_count == 0
    # One admission at most, and every hold is released before the terminal event.
    assert store.admit.await_count <= beta and not model.held
    # An admission without a clear reply may have set capacity aside, so it is released too.
    assert store.release.await_count == bool(admit_error or model.room and model.room.calls)
    assert log["attempts"] == 1
    # A denied reservation is not a call. Every granted one reaches the provider exactly once.
    assert sum(granted) == log["usage"]["reserved"] <= tokens
    sent = sdk.models.generate_content.await_count + sdk.models.embed_content.await_count
    assert len(granted) == log["usage"]["calls"] == sent
    log["denied"] = len(denied)
    log["admissions"] = store.admit.await_count
    log["searches"] = [call.args[2] for call in store.retrieve.await_args_list]
    prompts = [c.kwargs["contents"] for c in sdk.models.generate_content.await_args_list]
    log["rewrites"] = sum("history" in json.loads(prompt) for prompt in prompts)
    return events, log, scope


@pytest.mark.parametrize("case", ["both", "streaming"])
def test_repeated_identifiers_in_real_pages_give_exact_answer_or_safe_refusal(
    case, passages, pinned, caplog
):
    rows = passages if case == "both" else passages[:1]

    def model_reply(*, model, contents, config):
        payload = json.loads(contents)
        assert model == "gemini-3.5-flash-lite"
        if "passages" in payload:
            assert config.response_json_schema == RequestAssessment.model_json_schema()
            assert [n for n, _ in payload["requests"]] == [1, 2]
            assert payload["question"] == QUESTION
            refs = []
            for i, k in enumerate([STREAM, VALIDATION]):
                if i >= len(rows):
                    refs.append(decision(TOPICS[i], []))
                    continue
                term = ("EventSourceResponse", "RequestValidationError")[i]
                assert rows[i].text.count(term) > 1
                [key] = [key for key, line in payload["passages"][i] if line == RULES[k][0]]
                refs.append(decision(TOPICS[i], [key]))
            return sdk_reply(json.dumps({"parts": refs}))
        assert case == "both"
        assert [r["quote"] for r in payload["references"]] == [
            RULES[k][0] for k in (STREAM, VALIDATION)
        ]
        return sdk_reply(
            json.dumps(
                {
                    "claims": [
                        {"text": RULES[k][1], "references": [i]}
                        for i, k in enumerate((STREAM, VALIDATION))
                    ]
                }
            )
        )

    events, log, scope = simulate(rows, model_reply, caplog)
    assert log["failed_stage"] is None
    assert not {"grade_failure", "grade_repairs", "error_types", "provider_failures"} & log.keys()
    result = audit(events, RID, scope, pinned, case)
    if case == "both":
        assert result == {"outcome": "answered", "claims": 2, "citations": 2}
        assert log["usage"]["calls"] == 3
    else:
        assert result == {"outcome": "abstained", "claims": 0, "citations": 0}
        assert log["usage"]["calls"] == 2


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (sdk_reply(None), "empty_response"),
        (sdk_reply(" "), "empty_response"),
        (sdk_reply('{"parts":', types.FinishReason.MAX_TOKENS), "output_limit"),
        (
            sdk_reply(
                json.dumps({"parts": [decision(), decision(TOPICS[1])]}),
                types.FinishReason.SAFETY,
            ),
            "incomplete_response",
        ),
        (sdk_reply('{"parts":'), "invalid_json"),
        (sdk_reply('{"parts":[],"unexpected":"private test payload"}'), "invalid_schema"),
        ([decision(ids=["1"])], "invalid_schema"),
        ([decision(ids=[True])], "invalid_schema"),
        ([decision(ids=[{"passage": 0, "quote": "invented"}])], "invalid_schema"),
        ([decision(topic=PRIVATE)], "invalid_topic"),
        ([decision(topic="streaming response class")], "invalid_topic"),
        ([decision(), decision()], "duplicate_topic"),
        ([decision()], "omitted_topic"),
        ([decision(), decision("which")], "omitted_topic"),
        ([decision(), {**decision("which"), "request": 2}], "omitted_topic"),
        ([decision(ids=[9999]), decision(TOPICS[1])], "invalid_reference"),
        ([decision(), {**decision(TOPICS[1]), "request": 1}], "invalid_topic"),
        ([decision(), {**decision(TOPICS[1]), "request": 3}], "invalid_topic"),
        ([{"topic": TOPICS[0], "evidence": [1]}], "invalid_schema"),
        (APIError(503, {"message": PRIVATE}), "provider_error"),
        (httpx.ConnectError(PRIVATE), "provider_error"),
        (RuntimeError(PRIVATE), "unexpected"),
        (APIError(429, {"message": PRIVATE}), "quota"),
        (httpx.ReadTimeout(PRIVATE), "timeout"),
    ],
)
def test_bad_grades_are_private_single_attempt_errors(reply, reason, passages, caplog):
    if isinstance(reply, list):
        reply = sdk_reply(json.dumps({"parts": reply}))
    events, log, _ = simulate(passages, [reply], caplog)
    code = reason if reason in ("timeout", "quota") else "grader"
    assert log["outcome"] == code and log["failed_stage"] == "1.grade"
    assert log.get("grade_failure") == (reason if code == "grader" else None)
    assert log["usage"]["calls"] == 2 and log["claims"] == 0
    assert events[-2].type == "retrieval" and events[-2].passages == passages
    assert events[-1].code == code and not events[-1].incomplete and not events[-1].excerpts
    assert not {"grade_failure", "error_types"} & events[-1].model_dump().keys()
    assert (
        log["error_types"][0]
        in {
            "grader": ("GradingError", "RuntimeError"),
            "quota": ("ProviderLimit",),
            "timeout": ("Retryable",),
        }[code]
    )
    assert all(e.type != "claim" and getattr(e, "stage", None) != "generate" for e in events)


@pytest.mark.parametrize("beta", [True, False])
def test_imperfect_selection_still_streams_a_cited_answer(beta, passages, caplog):
    """The guided grader also works outside the beta, for recordings without an invitation."""

    def model_reply(*, model, contents, config):
        payload = json.loads(contents)
        assert model == "gemini-3.5-flash-lite"
        if "passages" in payload:
            assert config.response_json_schema == RequestAssessment.model_json_schema()
            assert [n for n, _ in payload["requests"]] == [1, 2]
            ids = [
                next(key for key, line in payload["passages"][i] if line == RULES[k][0])
                for i, k in enumerate((STREAM, VALIDATION))
            ]
            return sdk_reply(
                json.dumps(
                    {
                        "parts": [
                            decision("Which response class streams events.", [ids[0], ids[0]]),
                            decision(TOPICS[1], [9999, ids[1]]),
                        ]
                    }
                )
            )
        assert config.thinking_config.thinking_level == types.ThinkingLevel.MINIMAL
        claims = [
            {"text": RULES[k][1], "references": [i]} for i, k in enumerate((STREAM, VALIDATION))
        ]
        return sdk_reply(json.dumps({"claims": claims}))

    events, log, _ = simulate(passages, model_reply, caplog, beta=beta)
    assert events[-1].type == "done" and events[-1].outcome == "answered"
    quotes = [c.quote for e in events if e.type == "claim" for c in e.citations]
    assert quotes == [RULES[STREAM][0], RULES[VALIDATION][0]]
    assert log["grade_repairs"] == {"topic_text": 1, "repeated_line": 1, "unknown_line": 1}
    assert "error_types" not in log


def test_failures_after_grading_log_error_types_without_their_messages(passages, caplog):
    grade = {"parts": [decision(TOPICS[0], [1]), decision(TOPICS[1], [1])]}
    replies = [sdk_reply(json.dumps(grade)), APIError(503, {"message": PRIVATE})]
    events, log, _ = simulate(passages, replies, caplog)
    assert events[-1].code == log["outcome"] == "generation"
    assert log["failed_stage"] == "1.generate"
    assert log["error_types"] == ["RuntimeError", "APIError"]


@pytest.mark.parametrize(
    ("index", "quote", "reason"),
    [
        (0, "EventSourceResponse", GradeIssue.AMBIGUOUS),
        (0, "invented text", GradeIssue.MISSING),
        (1, RULES[STREAM][0], GradeIssue.MISSING),
        (7, RULES[STREAM][0], GradeIssue.REFERENCE),
    ],
)
def test_comparison_grading_still_rejects_ambiguous_or_wrong_quotes(index, quote, reason, passages):
    assessment = Assessment.model_validate(
        {"parts": [{"topic": TOPICS[0], "evidence": [{"passage": index, "quote": quote}]}]}
    )
    with pytest.raises(GradingError) as err:
        assessment.resolve(QUESTION, passages)
    assert err.value.reason == reason


def model_replies(rows, *, supported=True, rewrite=None):
    """Answer each stage by its schema, so a test does not depend on the number of calls."""

    def reply(*, model, contents, config):
        payload = json.loads(contents)
        if "history" in payload:
            return sdk_reply(json.dumps({"standalone": rewrite}))
        if "passages" in payload:
            ids = [
                next(key for key, line in payload["passages"][i] if line == RULES[k][0])
                for i, k in enumerate((STREAM, VALIDATION))
            ]
            return sdk_reply(
                json.dumps(
                    {
                        "parts": [
                            decision(TOPICS[0], [ids[0]]),
                            decision(TOPICS[1], [ids[1]] if supported else []),
                        ]
                    }
                )
            )
        claims = [
            {"text": RULES[k][1], "references": [i]} for i, k in enumerate((STREAM, VALIDATION))
        ]
        return sdk_reply(json.dumps({"claims": claims}))

    return reply


def test_a_follow_up_that_cannot_finish_asks_for_a_full_question_first(passages, caplog):
    """Rewrite, embed, grade and write need four calls. The invitation has three."""
    events, log, _ = simulate(
        passages,
        model_replies(passages, rewrite=QUESTION),
        caplog,
        question="What about streaming and validation?",
        history=[QUESTION],
    )
    assert (events[-1].type, log["outcome"]) == ("done", "clarification")
    assert "complete question" in events[-1].message
    assert log["usage"]["calls"] == log["denied"] == 0


def test_a_follow_up_still_runs_when_a_larger_allowance_covers_it(passages, caplog):
    events, log, _ = simulate(
        passages,
        model_replies(passages, rewrite=QUESTION),
        caplog,
        question="What about streaming and validation?",
        history=[QUESTION],
        calls=4,
    )
    assert log["outcome"] == "answered" and log["usage"]["calls"] == 4
    assert len([e for e in events if e.type == "claim"]) == 2


@pytest.mark.parametrize(
    ("changes", "calls", "outcome"),
    [
        ({}, 3, "answered"),
        ({"saved": "vector"}, 2, "answered"),
        ({"saved": "vector", "calls": 2}, 2, "answered"),
        ({"saved": "vector", "calls": 1}, 0, "quota"),
        # Two calls would only pay for a search and a grade.
        ({"calls": 2}, 0, "quota"),
        ({"calls": 1}, 0, "quota"),
        ({"calls": 0}, 0, "quota"),
        ({"shared": True}, 0, "quota"),
        ({"tokens": 8_000}, 0, "quota"),
        # Enough for the prompts alone. The passages do not fit once they are known.
        ({"tokens": 14_500}, 1, "quota"),
    ],
)
def test_a_question_starts_only_when_a_full_answer_fits(changes, calls, outcome, passages, caplog):
    events, log, _ = simulate(passages, model_replies(passages), caplog, **changes)
    assert (log["outcome"], log["usage"]["calls"], log["denied"]) == (outcome, calls, 0)
    assert (events[-1].type == "error") == (outcome == "quota")
    if not calls:
        assert [e.type for e in events] == ["status", "error"]


def test_a_refusal_costs_two_calls_and_an_empty_selection_costs_none(passages, caplog):
    _, log, _ = simulate(passages, model_replies(passages, supported=False), caplog)
    assert log["outcome"] == "abstained" and log["usage"]["calls"] == 2
    caplog.clear()
    _, log, _ = simulate(passages, model_replies(passages), caplog, pages=())
    assert log["outcome"] == "abstained" and log["usage"]["calls"] == 0


def test_the_plan_does_not_apply_outside_invitations(passages, caplog):
    """Recordings use a session budget, so their calls and prompts stay as they were."""
    _, log, _ = simulate(passages, model_replies(passages), caplog, beta=False)
    assert log["outcome"] == "answered" and log["usage"]["calls"] == 3


def test_a_saved_vector_needs_the_same_question_scope_and_an_unexpired_entry():
    store = Store("postgresql://unused")
    query = Query(question=QUESTION, expected_revision=SCOPE.revision)
    asked = Query(
        question=QUESTION,
        expected_revision=SCOPE.revision,
        history=[Turn(question="Earlier", document_ids=[], revision=SCOPE.revision)],
    )
    store.cache[cache_key(SCOPE, QUESTION)] = monotonic() + 60, "saved"
    assert store.saved_vector(SCOPE, query, QUESTION) == "saved"
    narrower = Scope(SCOPE.revision, SCOPE.pages[:1], SCOPE.encoder)
    assert store.saved_vector(narrower, query, QUESTION) is None
    assert store.saved_vector(SCOPE, asked, QUESTION) is None
    assert store.saved_vector(SCOPE, query, "A private question") is None
    store.cache[cache_key(SCOPE, QUESTION)] = monotonic() - 1, "saved"
    assert store.saved_vector(SCOPE, query, QUESTION) is None


def test_the_planner_counts_every_call_of_a_supported_answer():
    assert path() == ("embed", "grade", "write")
    assert path(cached=True) == ("grade", "write")
    assert path(rewrite=True, cached=True) == ("rewrite", "embed", "grade", "write")
    assert not Room(3, 10).fits(4, 10) and not Room(3, 10).fits(3, 11) and Room(3, 10).fits(3, 10)


def test_a_disconnect_returns_the_capacity_a_turn_did_not_use():
    async def check():
        started, released = asyncio.Event(), asyncio.Event()
        store = AsyncMock()
        store.admit.return_value = {"held_calls": 3, "held_tokens": 37_500}
        store.saved_vector = MagicMock(return_value=None)

        async def wait(*_args, **_kwargs):
            started.set()
            await asyncio.Event().wait()

        async def release(tester, request_id):
            await asyncio.sleep(0)  # Cancelling the request must not cancel this write.
            assert (tester, request_id) == ("tester", RID)
            released.set()

        store.retrieve.side_effect = wait
        store.release.side_effect = release
        settings = Settings(beta=True, gemini_free_verified=True, gemini_key=PRIVATE)
        model = Live(settings, store, tester="tester", request_id=RID)
        query = Query(question=QUESTION, expected_revision=SCOPE.revision)

        async def collect():
            flow = Workflow(store, model, corrective=False)
            return [e async for e in flow.events(query, SCOPE, RID, tester="tester")]

        task = asyncio.create_task(collect())
        await asyncio.wait_for(started.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(released.wait(), 5)
        store.release.assert_awaited_once()
        store.charge.assert_not_awaited()

    asyncio.run(check())


def test_a_live_call_without_a_hold_is_refused():
    store = AsyncMock()
    settings = Settings(beta=True, gemini_free_verified=True, gemini_key=PRIVATE)
    model = Live(settings, store, tester="tester")
    with pytest.raises(Quota):
        asyncio.run(model.reserve(100))
    with pytest.raises(Quota):
        asyncio.run(model.admit(QUESTION, PREFERRED))
    store.charge.assert_not_awaited()
    store.admit.assert_not_awaited()


@pytest.mark.parametrize(
    ("error", "issue"),
    [
        (APIError(429, {}), "throttled"),
        (TimeoutError(), "timeout"),
        (httpx.ReadTimeout(PRIVATE), "timeout"),
        (httpx.ConnectError(PRIVATE), "transport"),
        (APIError(502, {}), "temporary"),
        (APIError(503, {}), "temporary"),
        (APIError(504, {}), "temporary"),
        (APIError(400, {}), "rejected"),
        (APIError(403, {}), "rejected"),
        (APIError(500, {}), "unknown"),
        (RuntimeError(PRIVATE), "unknown"),
    ],
)
def test_provider_failures_map_to_a_closed_set(error, issue):
    assert classify(error) is ProviderIssue(issue)


@pytest.fixture
def no_wait(monkeypatch):
    monkeypatch.setattr("apps.api.providers.RETRY_DELAY", 0)


def failing_grades(rows, *errors):
    """Fail the first grades in order, then reply normally."""
    left, reply = list(errors), model_replies(rows)

    def respond(**call):
        if left and "passages" in json.loads(call["contents"]):
            raise left.pop(0)
        return reply(**call)

    return respond


OUTAGE = 503, {"message": PRIVATE}


@pytest.mark.usefixtures("no_wait")
def test_one_temporary_failure_recovers_within_three_calls(passages, caplog):
    replies = failing_grades(passages, APIError(*OUTAGE))
    events, log, _ = simulate(passages, replies, caplog, saved="vector", retry=True)
    assert (log["outcome"], log["usage"]["calls"], log["grade_retries"]) == ("answered", 3, 1)
    assert log["provider_failures"] == ["temporary"] and "error_types" not in log
    assert sum(e.type in ("done", "error") for e in events) == 1
    assert [e.stage for e in events if e.type == "status"] == [
        "prepare",
        "retrieve",
        "grade",
        "generate",
    ]


@pytest.mark.usefixtures("no_wait")
@pytest.mark.parametrize(
    ("errors", "options", "calls", "outcome"),
    [
        # Off by default.
        ([APIError(*OUTAGE)], {"saved": "vector", "retry": False}, 1, "grader"),
        # The search used a call, so a second grade would leave none for writing.
        ([APIError(*OUTAGE)], {}, 2, "grader"),
        ([APIError(*OUTAGE)], {"saved": "vector", "calls": 2}, 1, "grader"),
        ([APIError(*OUTAGE)], {"saved": "vector", "tokens": 18_000}, 1, "grader"),
        # Never a third grade.
        ([APIError(*OUTAGE)] * 2, {"saved": "vector"}, 2, "grader"),
        ([APIError(*OUTAGE)] * 2, {"saved": "vector", "calls": 9, "tokens": 90_000}, 2, "grader"),
        ([APIError(*OUTAGE), APIError(429, {})], {"saved": "vector"}, 2, "quota"),
        ([APIError(429, {})], {"saved": "vector"}, 1, "quota"),
        ([APIError(403, {})], {"saved": "vector"}, 1, "grader"),
        ([APIError(500, {})], {"saved": "vector"}, 1, "grader"),
        ([httpx.ConnectError(PRIVATE)], {"saved": "vector"}, 1, "grader"),
        ([httpx.ReadTimeout(PRIVATE)], {"saved": "vector"}, 1, "timeout"),
    ],
)
def test_every_other_failure_stops(errors, options, calls, outcome, passages, caplog):
    options = {"retry": True, **options}
    events, log, _ = simulate(passages, failing_grades(passages, *errors), caplog, **options)
    assert (log["outcome"], log["usage"]["calls"], log["denied"]) == (outcome, calls, 0)
    assert events[-1].type == "error" and not any(e.type == "claim" for e in events)
    assert log.get("grade_retries", 0) == (len(errors) if len(errors) > 1 else 0) // 2
    if outcome == "grader":
        assert log["grade_failure"] == "provider_error"


@pytest.mark.usefixtures("no_wait")
def test_an_invalid_reply_is_never_graded_again(passages, caplog):
    replies = [sdk_reply('{"parts":')]
    _, log, _ = simulate(passages, replies, caplog, saved="vector", retry=True)
    assert (log["grade_failure"], log["usage"]["calls"]) == ("invalid_json", 1)
    assert "provider_failures" not in log


@pytest.mark.usefixtures("no_wait")
@pytest.mark.parametrize("problem", ["denied", "late", "cancelled"])
def test_a_second_grade_needs_a_charge_and_enough_time(problem, passages, monkeypatch):
    async def check():
        store = AsyncMock()
        store.charge.side_effect = [True, False]
        settings = Settings(
            beta=True, gemini_free_verified=True, gemini_key=PRIVATE, grade_retry=True
        )
        model = Live(settings, store, tester="tester", request_id=RID)
        model.held, model.room = True, Room(3, 37_500)
        # One second short of a delay, a second grade and an answer.
        model.deadline = asyncio.get_running_loop().time() + (39 if problem == "late" else 75)
        sdk = MagicMock()
        sdk.__aenter__.return_value = sdk
        sdk.models.generate_content = AsyncMock(side_effect=APIError(*OUTAGE))
        model.google = MagicMock(return_value=sdk)
        if problem == "cancelled":
            monkeypatch.setattr("apps.api.providers.RETRY_DELAY", 30)
            task = asyncio.create_task(model.grade(QUESTION, passages, []))
            async with asyncio.timeout(5):
                while not model.failures:
                    await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(GradingError) as failure:
                await model.grade(QUESTION, passages, [])
            assert failure.value.reason is GradeIssue.PROVIDER
        assert sdk.models.generate_content.await_count == 1
        assert store.charge.await_count == (2 if problem == "denied" else 1)
        assert model.grade_retries == 0

    asyncio.run(check())


@pytest.mark.parametrize("joint", [", and ", " and ", "? "], ids=["comma", "no-comma", "sentences"])
@pytest.mark.parametrize("reply", ["complete", "omitted", "unsupported"])
def test_punctuation_never_turns_a_missing_part_into_a_partial_answer(
    joint, reply, passages, caplog
):
    first, second = "Which response class streams events", "which exception handles invalid bodies"
    grade = {
        "complete": [decision(first), {**decision(second), "request": 2}],
        "omitted": [decision(first)],
        "unsupported": [decision(first), {**decision(second, []), "request": 2}],
    }[reply]
    answer = {"claims": [{"text": "Both facts.", "references": [0, 1]}]}
    replies = [sdk_reply(json.dumps({"parts": grade})), sdk_reply(json.dumps(answer))]
    events, log, _ = simulate(passages, replies, caplog, question=first + joint + second + "?")
    outcome, calls = {
        "complete": ("answered", 3),
        "omitted": ("grader", 2),
        "unsupported": ("abstained", 2),
    }[reply]
    assert (log["outcome"], log["usage"]["calls"]) == (outcome, calls)
    assert any(e.type == "claim" for e in events) == (reply == "complete")
    if reply == "unsupported":
        assert second in events[-1].message and first not in events[-1].message


def test_one_request_keeps_the_prompt_that_was_evaluated():
    question = "What status and detail does the missing item produce?"
    instruction, data, schema = grading_task(question, [])
    assert (instruction, schema) == (LINE_INSTRUCTIONS, LineAssessment)
    assert data == {"question": question, "passages": []}
    assessment = LineAssessment.model_validate(
        {"parts": [{"topic": "status", "evidence": [1]}, {"topic": "detail", "evidence": []}]}
    )
    grade = assessment.resolve(question, CHOICES, Counter())
    assert [(p.topic, len(p.evidence)) for p in grade.parts] == [("status", 1), ("detail", 0)]


def test_an_unclear_question_costs_nothing(passages, caplog):
    question = "What does `Depends do, and how do I cache it?"
    events, log, _ = simulate(passages, [], caplog, question=question)
    assert log["outcome"] == "clarification" and log["usage"]["calls"] == 0
    assert "backtick" in events[-1].message


# Two requested facts each. The grader once could leave out the second one unnoticed.
# Each fact has the wording that asks for it, then the frozen passage and quote that settle it.
STREAMS = "streams events", "server-sent-events", "sse-with-post", RULES[STREAM][0]
HANDLES = "handling-errors", "override-request-validation-exceptions", RULES[VALIDATION][0]
PAIRS = {
    "two-urls": (
        "What are the local URLs for Swagger UI and the raw OpenAPI document in the first example?",
        ("Swagger UI", "first-steps", "interactive-api-docs", "http://127.0.0.1:8000/docs"),
        (
            "raw OpenAPI document",
            "first-steps",
            "check-the-openapi-json",
            "http://127.0.0.1:8000/openapi.json",
        ),
    ),
    "two-actions": (
        (
            "How do I copy a stored model with updated data and convert the resulting object to a "
            "JSON-compatible representation?"
        ),
        (
            "copy a stored model with updated data",
            "body-updates",
            "using-pydantics-update-parameter",
            "stored_item_model.model_copy(update=update_data)",
        ),
        (
            "convert the resulting object",
            "encoder",
            "using-the-jsonable-encoder",
            "You can use jsonable_encoder for that.",
        ),
    ),
    "two-constraints": (
        (
            "How can I require a path ID of at least one and declare a query parameter matching "
            "exactly fixedquery?"
        ),
        (
            "require a path ID of at least one",
            "path-params-numeric-validations",
            "number-validations-greater-than-or-equal",
            "with ge=1",
        ),
        (
            "matching exactly fixedquery",
            "query-params-str-validations",
            "add-regular-expressions",
            'pattern="^fixedquery$"',
        ),
    ),
    "named-subject": (
        "Which response class streams events? Is RequestValidationError used for invalid bodies?",
        STREAMS,
        ("RequestValidationError used for invalid bodies", *HANDLES),
    ),
    "second-command": (
        "Which response class streams events and explain how to handle invalid bodies.",
        STREAMS,
        ("explain how to handle invalid bodies", *HANDLES),
    ),
}
# No frozen page says whether OpenAPI is on by default, so only this invented passage does.
INVENTED = "Invented for a test. OpenAPI is enabled by default."
for pair, asked in (
    ("with-comma", "What is the Swagger UI URL, and is OpenAPI enabled by default?"),
    ("without-comma", "What is the Swagger UI URL and is OpenAPI enabled by default?"),
    ("comma-only", "What is the Swagger UI URL, is OpenAPI enabled by default?"),
    ("no-space", "What is the Swagger UI URL?is OpenAPI enabled by default?"),
    ("wrapped", "1. What is the Swagger UI URL?\n2. Is OpenAPI enabled by\n   default?"),
):
    PAIRS[pair] = (
        asked,
        ("the Swagger UI URL", "first-steps", "interactive-api-docs", "http://127.0.0.1:8000/docs"),
        ("OpenAPI enabled by", "first-steps", "invented", INVENTED),
    )
for pair, asked, topic in (
    ("lowercase", "and does fastapi enable OpenAPI by default?", "enable OpenAPI by default"),
    ("place", "and is OpenAPI in the default installation?", "OpenAPI in the default installation"),
):
    PAIRS[pair] = (
        f"What is the Swagger UI URL {asked}",
        PAIRS["with-comma"][1],
        (topic, "first-steps", "invented", INVENTED),
    )


@pytest.fixture(scope="module")
def library():
    found = {(page.source, p.anchor): (page.url, p) for page in read_pages() for p in page.passages}
    assert not any(INVENTED in p.body for _, p in found.values())
    url = found["first-steps", "interactive-api-docs"][0]
    invented = SimpleNamespace(id="f" * 64, heading="Invented", body=INVENTED)
    return found | {("first-steps", "invented"): (url, invented)}


def ask_pair(name, library, caplog, change, *, cite=(0, 1), **options):
    """Grade both facts correctly, apply one change to the grade, then write an answer."""
    question, *facts = PAIRS[name]
    rows = []
    for rank, (_, source, anchor, _) in enumerate(facts, 1):
        url, p = library[source, anchor]
        rows.append(
            Passage(
                id=p.id,
                revision=SCOPE.revision,
                source=source,
                heading=p.heading,
                anchor=anchor,
                url=url,
                text=p.body,
                attempt=1,
                rank=rank,
                dense_rank=rank,
                lexical_rank=None,
                symbol_rank=None,
                score=0.5,
                matched=[],
            )
        )

    def reply(*, model, contents, config):
        payload = json.loads(contents)
        if "references" in payload:
            given = [i for i in cite if i < len(payload["references"])]
            claim = {"text": "Everything asked.", "references": given}
            return sdk_reply(json.dumps({"claims": [claim]}))
        grades = []
        for number, (topic, _, _, quote) in enumerate(facts, 1):
            lines = payload["passages"][number - 1]
            line = next(key for key, text in lines if quote in text)
            grades.append({"request": number, "topic": topic, "evidence": [line]})
        grades = change(grades)
        if "requests" not in payload:
            grades = [{k: v for k, v in g.items() if k != "request"} for g in grades]
        return sdk_reply(json.dumps({"parts": grades}))

    pages = tuple(dict.fromkeys(row.source for row in rows))
    return simulate(rows, reply, caplog, question=question, pages=pages, **options)


def swap(grades):
    first, second = grades
    return [{**first, "request": 2}, {**second, "request": 1}]


@pytest.mark.parametrize("name", PAIRS)
@pytest.mark.parametrize(
    ("change", "outcome", "failure"),
    [
        (lambda g: g[:1], "grader", "omitted_topic"),
        (lambda g: g[1:], "grader", "omitted_topic"),
        (lambda g: [g[0], {**g[1], "evidence": []}], "abstained", None),
        (lambda g: [{**g[0], "evidence": []}, g[1]], "abstained", None),
        (lambda g: [g[0], {**g[1], "evidence": [9999]}], "grader", "invalid_reference"),
        (swap, "grader", "invalid_topic"),
        (lambda g: [g[0], {**g[0], "request": 2}], "grader", "duplicate_topic"),
        (lambda g: g, "answered", None),
        (lambda g: g[::-1], "answered", None),
    ],
    ids=[
        "second-omitted",
        "first-omitted",
        "second-unsupported",
        "first-unsupported",
        "unknown-lines",
        "swapped",
        "repeated",
        "complete",
        "reversed",
    ],
)
def test_every_requested_fact_is_graded_before_writing(
    name, change, outcome, failure, library, caplog
):
    events, log, _ = ask_pair(name, library, caplog, change)
    assert (log["outcome"], log.get("grade_failure")) == (outcome, failure)
    answered = outcome == "answered"
    assert log["usage"]["calls"] == (3 if answered else 2)
    assert sum(e.type == "claim" for e in events) == answered
    assert any(getattr(e, "stage", None) == "generate" for e in events) == answered
    assert [e.type for e in events if e.type in ("done", "error")] == [events[-1].type]
    if answered:
        [claim] = [e for e in events if e.type == "claim"]
        quotes = " ".join(c.quote for c in claim.citations)
        assert all(quote in quotes for *_, quote in PAIRS[name][1:])


@pytest.mark.parametrize("name", PAIRS)
@pytest.mark.parametrize("cite", [(0,), (1,)])
def test_an_answer_that_skips_a_request_shows_nothing(name, cite, library, caplog):
    events, log, _ = ask_pair(name, library, caplog, lambda g: g, cite=cite)
    assert (log["outcome"], log["usage"]["calls"]) == ("citation", 3)
    assert not any(e.type == "claim" for e in events)
    assert events[-1].type == "error" and not events[-1].incomplete


def earlier(*, revision=SCOPE.revision, pages=SCOPE.pages):
    return [Turn(question=QUESTION, document_ids=list(pages), revision=revision)]


HISTORIES = {
    "none": None,
    "usable": earlier(),
    "stale": earlier(revision="0" * 64),
    "removed-page": earlier(pages=(*SCOPE.pages, "request-files")),
    "no-pages": earlier(pages=()),
}


@pytest.mark.parametrize("turns", HISTORIES)
@pytest.mark.parametrize(
    "question",
    [
        "Is it possible to stream events in FastAPI?",
        "Is it possible to stream one event in FastAPI?",
        "Does it matter which order I declare routes in FastAPI?",
    ],
)
def test_a_complete_question_is_searched_as_written(question, turns, passages, caplog):
    def reply(*, model, contents, config):
        payload = json.loads(contents)
        if "references" in payload:
            claims = [{"text": "Yes.", "references": [0]}]
            return sdk_reply(json.dumps({"claims": claims}))
        part = {"topic": question.rstrip("?"), "evidence": [1]}
        return sdk_reply(json.dumps({"parts": [part]}))

    events, log, _ = simulate(passages, reply, caplog, question=question, turns=HISTORIES[turns])
    assert (log["outcome"], log["usage"]["calls"]) == ("answered", 3)
    assert log["searches"] == [question]
    assert (log["admissions"], log["rewrites"]) == (1, 0)
    assert events[-1].type == "done"


@pytest.mark.parametrize("turns", HISTORIES)
@pytest.mark.parametrize(
    "question",
    ["What about it?", "Can I use it?", "Can I use it with FastAPI?", "Is it safe to use it?"],
)
def test_a_follow_up_uses_only_history_that_still_applies(question, turns, passages, caplog):
    usable = turns == "usable"
    replies = model_replies(passages, rewrite=QUESTION)
    options = {"question": question, "turns": HISTORIES[turns]}
    # The invitation has three calls, and a rewritten question needs four.
    events, log, _ = simulate(passages, replies, caplog, **options)
    assert log["outcome"] == "clarification" and events[-1].type == "done"
    assert (log["usage"]["calls"], log["rewrites"], log["searches"]) == (0, 0, [])
    assert log["admissions"] == usable
    caplog.clear()
    _, log, _ = simulate(passages, replies, caplog, calls=4, **options)
    assert log["outcome"] == ("answered" if usable else "clarification")
    assert (log["usage"]["calls"], log["rewrites"]) == ((4, 1) if usable else (0, 0))
    assert log["searches"] == ([QUESTION] if usable else [])


@pytest.mark.parametrize(
    ("question", "rewrite"),
    [
        # The rewrite has to keep every identifier and be clear itself.
        ("What about `use_cache`?", "How do I turn off dependency caching?"),
        ("What about it?", "Which class streams events, which exception handles bad bodies?"),
        ("What about it?", None),
    ],
)
def test_a_poor_rewrite_asks_the_person_instead_of_searching(question, rewrite, passages, caplog):
    replies = model_replies(passages, rewrite=rewrite)
    options = {"question": question, "history": [QUESTION], "calls": 4}
    _, log, _ = simulate(passages, replies, caplog, **options)
    assert log["outcome"] == "clarification" and log["searches"] == []
    assert (log["usage"]["calls"], log["rewrites"]) == (1, 1)


def test_nothing_is_routed_without_a_selected_page(passages, caplog):
    for question in ("Is it possible to upload a file in FastAPI?", "What about it?"):
        caplog.clear()
        events, log, _ = simulate([], [], caplog, question=question, turns=earlier(), pages=())
        assert log["outcome"] == "abstained" and "No pages" in events[-1].message
        assert (log["admissions"], log["usage"]["calls"]) == (0, 0)


OUTAGES = [OperationalError, PoolTimeout, TimeoutError]


@pytest.mark.parametrize("error", OUTAGES)
def test_an_outage_while_reserving_is_not_an_empty_allowance(error, passages, caplog):
    events, log, _ = simulate(passages, [], caplog, admit_error=error(PRIVATE))
    assert events[-1].type == "error" and events[-1].code == log["outcome"] == "unavailable"
    assert (log["usage"]["calls"], log["denied"], log["searches"]) == (0, 0, [])
    assert log["failed_stage"] == "1.prepare"
    assert log["error_types"] == ["StorageFailure", error.__name__]
    assert [e.type for e in events] == ["status", "error"]


@pytest.mark.parametrize("error", OUTAGES)
@pytest.mark.parametrize(("charge", "stage"), [(1, "retrieve"), (2, "grade"), (3, "generate")])
def test_an_outage_while_charging_stops_every_later_call(charge, stage, error, passages, caplog):
    replies = model_replies(passages)
    events, log, _ = simulate(passages, replies, caplog, charge_error=(charge, error(PRIVATE)))
    assert events[-1].code == log["outcome"] == "unavailable"
    # Confirmed calls stay counted. The search never falls back to keywords alone.
    assert (log["usage"]["calls"], log["denied"]) == (charge - 1, 0)
    assert log["failed_stage"] == f"1.{stage}" and "grade_failure" not in log
    assert log["error_types"] == ["StorageFailure", error.__name__]
    assert "provider_failures" not in log and not events[-1].excerpts
    assert sum(e.type in ("done", "error") for e in events) == 1
    assert not any(e.type == "claim" for e in events)


@pytest.mark.usefixtures("no_wait")
def test_an_outage_before_a_second_grade_is_reported_as_one(passages, caplog):
    replies = failing_grades(passages, APIError(*OUTAGE))
    options = {"saved": "vector", "retry": True, "charge_error": (2, PoolTimeout(PRIVATE))}
    _, log, _ = simulate(passages, replies, caplog, **options)
    assert (log["outcome"], log["usage"]["calls"]) == ("unavailable", 1)
    assert "grade_retries" not in log and log["provider_failures"] == ["temporary"]


@pytest.mark.parametrize("error", OUTAGES)
def test_a_failed_release_keeps_the_answer_and_waits_for_the_hold_to_expire(
    error, passages, caplog
):
    replies = model_replies(passages)
    events, log, _ = simulate(passages, replies, caplog, release_error=error(PRIVATE))
    assert events[-1].type == "done" and log["outcome"] == "answered"
    assert "stays held until it expires" in caplog.text


def test_a_real_denial_still_reads_as_one(passages, caplog):
    for options, calls in (({"calls": 0}, 0), ({"tokens": 14_500}, 1)):
        caplog.clear()
        events, log, _ = simulate(passages, model_replies(passages), caplog, **options)
        assert (events[-1].code, log["usage"]["calls"]) == ("quota", calls)
        assert log["error_types"][0] == "Quota"


def test_a_cancelled_charge_leaves_nothing_to_spend():
    async def check():
        store = AsyncMock()
        waiting = asyncio.Event()

        async def charge(*_args):
            waiting.set()
            await asyncio.Event().wait()

        store.charge.side_effect = charge
        settings = Settings(beta=True, gemini_free_verified=True, gemini_key=PRIVATE)
        model = Live(settings, store, tester="tester", request_id=RID)
        model.held, model.room = True, Room(3, 37_500)
        task = asyncio.create_task(model.reserve(100))
        await asyncio.wait_for(waiting.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        # Nobody knows whether it was charged, so a second one is never tried.
        with pytest.raises(StorageFailure):
            await asyncio.wait_for(model.reserve(100), 5)
        assert store.charge.await_count == 1 and model.usage.calls == 0

    asyncio.run(check())


def test_an_outage_is_no_other_kind_of_failure():
    """Search and writing have fallbacks for these. A storage failure must reach neither."""
    assert not issubclass(StorageFailure, (Quota, RuntimeError, ValueError, TimeoutError))


def test_compound_coverage_is_the_same_with_and_without_a_comma(library, caplog):
    for name in ("with-comma", "without-comma"):
        instruction, data, schema = grading_task(PAIRS[name][0], [])
        assert schema is RequestAssessment and "EVERY request number" in instruction
        assert data["requests"] == [
            (1, "What is the Swagger UI URL"),
            (2, "is OpenAPI enabled by default?"),
        ]
        caplog.clear()
        events, log, _ = ask_pair(name, library, caplog, lambda g: g)
        assert (log["outcome"], log["usage"]["calls"], log["rewrites"]) == ("answered", 3, 0)
        [claim] = [e for e in events if e.type == "claim"]
        for (*_, quote), citation in zip(PAIRS[name][1:], claim.citations, strict=True):
            assert quote in citation.quote


def test_compound_coverage_declines_when_the_real_pages_say_nothing(library, caplog):
    """The frozen pages give the address, but not the default."""
    unsupported = lambda g: [g[0], {**g[1], "evidence": []}]
    events, log, _ = ask_pair("without-comma", library, caplog, unsupported)
    assert (log["outcome"], log["usage"]["calls"]) == ("abstained", 2)
    assert "OpenAPI enabled by" in events[-1].message


def test_compound_coverage_an_ambiguous_question_costs_nothing(passages, caplog):
    question = "Which setting is required and is OpenAPI enabled by default?"
    events, log, _ = simulate(passages, [], caplog, question=question)
    assert log["outcome"] == "clarification" and "own sentence" in events[-1].message
    assert (log["usage"]["calls"], log["admissions"], log["searches"]) == (0, 0, [])


@pytest.mark.parametrize("question", [";", ";,", "?"])
@pytest.mark.parametrize("turns", ["none", "usable"])
def test_route_context_an_empty_question_ends_with_one_explanation(
    question, turns, passages, caplog
):
    events, log, _ = simulate(passages, [], caplog, question=question, turns=HISTORIES[turns])
    assert [e.type for e in events if e.type in ("done", "error")] == ["done"]
    assert log["outcome"] == "clarification" and "in words" in events[-1].message
    assert (log["usage"]["calls"], log["admissions"], log["searches"]) == (0, 0, [])
    assert "error_types" not in log and not any(e.type == "claim" for e in events)


def test_route_context_an_empty_selection_is_still_named_first(caplog):
    events, log, _ = simulate([], [], caplog, question=";", pages=())
    assert log["outcome"] == "abstained" and "No pages" in events[-1].message


@pytest.mark.parametrize("question", ["", "   ", "x" * 1201])
def test_route_context_blank_and_oversized_questions_never_reach_the_workflow(question):
    with pytest.raises(ValidationError):
        Query(question=question, expected_revision=SCOPE.revision)


@pytest.mark.parametrize("joint", ["\n", ". ", " & ", "\n2. "])
@pytest.mark.parametrize("reply", ["complete", "omitted"])
def test_separators_never_turn_half_an_answer_into_a_whole_one(joint, reply, passages, caplog):
    first, second = "Which response class streams events", "Which exception handles invalid bodies"
    lead = "1. " if "2." in joint else ""
    grade = [decision(first), {**decision(second), "request": 2}][: 2 if reply == "complete" else 1]
    answer = {"claims": [{"text": "Both facts.", "references": [0, 1]}]}
    replies = [sdk_reply(json.dumps({"parts": grade})), sdk_reply(json.dumps(answer))]
    events, log, _ = simulate(passages, replies, caplog, question=lead + first + joint + second)
    wanted = ("answered", 3) if reply == "complete" else ("grader", 2)
    assert (log["outcome"], log["usage"]["calls"]) == wanted
    assert any(e.type == "claim" for e in events) == (reply == "complete")


@pytest.mark.parametrize(
    ("first", "rest"),
    [
        ("What is the Swagger UI URL", ", can you show me how to disable OpenAPI?"),
        ("What is the Swagger UI URL", ", could you explain how to disable the docs?"),
        ("Which URL serves the docs", " and is authentication required?"),
    ],
)
def test_answering_only_the_first_question_fails_grading(first, rest, passages, caplog):
    replies = [sdk_reply(json.dumps({"parts": [decision(first)]}))]
    events, log, _ = simulate(passages, replies, caplog, question=first + rest)
    assert (log["outcome"], log["grade_failure"], log["usage"]["calls"]) == (
        "grader",
        "omitted_topic",
        2,
    )
    assert not any(e.type == "claim" for e in events)


@pytest.mark.parametrize("ending", [", can you show me an example?", "? Please explain it simply."])
def test_a_polite_ending_never_costs_the_answer(ending, passages, caplog):
    first = "Which response class streams events"
    part = {"topic": first, "evidence": [1]}
    answer = {"claims": [{"text": "One fact.", "references": [0]}]}
    replies = [sdk_reply(json.dumps({"parts": [part]})), sdk_reply(json.dumps(answer))]
    events, log, _ = simulate(passages, replies, caplog, question=first + ending)
    assert (log["outcome"], log["usage"]["calls"]) == ("answered", 3)
    assert any(e.type == "claim" for e in events)


@pytest.mark.parametrize("question", ["How does it work?", "Tell me more", "Thanks!"])
@pytest.mark.parametrize("turns", HISTORIES)
def test_vague_questions_cost_nothing_on_a_normal_invitation(question, turns, passages, caplog):
    replies = model_replies(passages, rewrite=QUESTION)
    options = {"question": question, "turns": HISTORIES[turns]}
    events, log, _ = simulate(passages, replies, caplog, **options)
    assert log["outcome"] == "clarification" and events[-1].type == "done"
    assert (log["usage"]["calls"], log["searches"]) == (0, [])


@pytest.mark.parametrize(
    "question",
    [
        "How do I:\n- ;\n- ,",
        "How do I:\n- upload a file\n- ;",
        "1. What is the Swagger UI URL?\n2.",
        "- What is the Swagger UI URL?\n- ",
    ],
)
def test_empty_items_are_clarified_once_and_cost_nothing(question, passages, caplog):
    events, log, _ = simulate(passages, unused, caplog, question=question)
    assert [e.type for e in events if e.type in ("done", "error")] == ["done"]
    assert events[-1].outcome == "clarification" and "every item" in events[-1].message
    assert not [e for e in events if e.type == "claim" or getattr(e, "passages", None)]
    assert log["usage"]["calls"] == 0


@pytest.mark.parametrize("change", ["no history", "old version", "other page", "no allowance"])
def test_technical_subject_that_is_missing_costs_nothing(change, passages, caplog):
    page = passages[0].source
    turn = {"question": "What is Depends?", "document_ids": [page], "revision": SCOPE.revision}
    turn |= {"old version": {"revision": "0" * 64}, "other page": {"document_ids": ["gone"]}}.get(
        change, {}
    )
    options = {"turns": [Turn(**turn)]} if change != "no history" else {}
    if change == "no allowance":
        options["calls"] = 3  # A rewrite needs a fourth.
    events, log, _ = simulate(
        passages, unused, caplog, question="Can I use one with FastAPI?", **options
    )
    assert events[-1].outcome == "clarification" and log["usage"]["calls"] == 0


def unused(**_):
    raise AssertionError("No call was expected")
