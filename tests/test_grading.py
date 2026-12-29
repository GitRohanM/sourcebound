"""Exercise the real grading and streaming code with frozen pages and a simulated SDK."""

import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from google.genai import types
from google.genai.errors import APIError

from apps.api.contracts import Passage, Query
from apps.api.database import Scope
from apps.api.evidence import validate_span
from apps.api.grading import GradeIssue, GradingError, LineAssessment, numbered_lines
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


def sdk_reply(value, finish=types.FinishReason.STOP):
    return SimpleNamespace(
        text=value, usage_metadata=None, candidates=[SimpleNamespace(finish_reason=finish)]
    )


def simulate(rows, reply, caplog):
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

    store.reserve_beta.side_effect = reserve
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
            beta=True,
            gemini_free_verified=True,
            gemini_key=PRIVATE,
            daily_calls=12,
            daily_tokens=150000,
            groq_free_verified=False,
        ),
        store,
        tester="tester",
    )
    model.google = MagicMock(return_value=sdk)
    flow = Workflow(store, model, corrective=False)

    async def collect():
        return [
            event
            async for event in flow.events(
                query, scope, RID, tester="tester", timeout_evidence=True
            )
        ]

    events = asyncio.run(collect())
    [log] = [json.loads(r.message) for r in caplog.records if r.name == "uvicorn.error.sourcebound"]
    assert all(v not in caplog.text for v in (PRIVATE, QUESTION, TOPICS[0], RULES[STREAM][0]))
    assert all(PRIVATE not in event.model_dump_json() for event in events)
    store.retrieve.assert_awaited_once()
    store.record.assert_awaited_once()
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
        if model == "gemini-3.5-flash-lite":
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
        assert model == "gemini-helium" and case == "both"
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
    assert "grade_failure" not in log and log["failed_stage"] is None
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
        ([decision(ids=[0])], "invalid_schema"),
        ([decision(ids=[{"passage": 0, "quote": "invented"}])], "invalid_schema"),
        ([decision(topic=PRIVATE)], "invalid_topic"),
        ([decision(topic="streaming response class")], "invalid_topic"),
        ([decision(), decision()], "duplicate_topic"),
        ([decision()], "omitted_topic"),
        ([decision(), decision("which")], "omitted_topic"),
        ([decision(ids=[9999])], "invalid_reference"),
        ([decision(ids=[1, 1])], "duplicate_reference"),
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
    assert "grade_failure" not in events[-1].model_dump()
    assert all(e.type != "claim" and getattr(e, "stage", None) != "generate" for e in events)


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
