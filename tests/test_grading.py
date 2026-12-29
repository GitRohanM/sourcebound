"""Exercise the real grading and streaming code with frozen pages and a simulated SDK."""

import asyncio
import json
import logging
from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from google.genai import types
from google.genai.errors import APIError

from apps.api.contracts import Passage, Query, Span
from apps.api.database import Scope
from apps.api.evidence import validate_span
from apps.api.grading import (
    GradeIssue,
    GradeRepair,
    GradingError,
    LineAssessment,
    find_topic,
    numbered_lines,
)
from apps.api.providers import RULES, STREAM, VALIDATION, Assessment, Live, Settings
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
    return {"topic": topic, "evidence": [1] if ids is None else ids}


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
        ([99], [], {GradeRepair.UNKNOWN: 1, GradeRepair.UNSUPPORTED: 1}),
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


def simulate(rows, reply, caplog, *, beta=True):
    caplog.set_level(logging.INFO, logger="uvicorn.error.sourcebound")
    scope = Scope(SCOPE.revision, tuple(row.source for row in rows), PREFERRED)
    query = Query(
        question=QUESTION, document_ids=list(scope.pages), expected_revision=scope.revision
    )
    store = AsyncMock()
    costs = []

    async def reserve(_tester, _calls, _tokens, cost):
        costs.append(cost)
        return len(costs) <= 3 and sum(costs) <= 37_500

    async def retrieve(sc, query, text, attempt, model):
        await model.embed(PREFERRED, Encoder(PREFERRED).query(text))
        return rows, "hybrid"

    async def reserve_shared(calls, tokens, cost):
        return await reserve(None, calls, tokens, cost)

    store.reserve_beta.side_effect = reserve
    store.reserve.side_effect = reserve_shared
    store.retrieve.side_effect = retrieve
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
        ),
        store,
        tester="tester" if beta else None,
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
    [log] = [json.loads(r.message) for r in caplog.records if r.name == "uvicorn.error.sourcebound"]
    assert all(v not in caplog.text for v in (PRIVATE, QUESTION, TOPICS[0], RULES[STREAM][0]))
    assert all(PRIVATE not in event.model_dump_json() for event in events)
    store.retrieve.assert_awaited_once()
    assert store.record.await_count == beta
    assert (store.reserve if beta else store.reserve_beta).await_count == 0
    assert log["attempts"] == 1
    assert sum(costs) == log["usage"]["reserved"] <= 37500
    assert len(costs) == log["usage"]["calls"] == sdk.models.generate_content.await_count + 1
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
            assert config.response_json_schema == LineAssessment.model_json_schema()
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
    assert not {"grade_failure", "grade_repairs", "error_types"} & log.keys()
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
            assert config.response_json_schema == LineAssessment.model_json_schema()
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
        {"parts": [decision(ids=[{"passage": index, "quote": quote}])]}
    )
    with pytest.raises(GradingError) as err:
        assessment.resolve(QUESTION, passages)
    assert err.value.reason == reason
