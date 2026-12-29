# Launch 7.1 — Private beta grading and diagnostics

The Launch 7 check reached grading and stopped before writing an answer. The recorded `grader` outcome cannot tell us why. One reproducible failure occurs when a model quotes just an identifier such as `RequestValidationError` that appears several times in one passage. The old grader cannot safely pick an occurrence.

## How the beta checks evidence

1. The server numbers nonblank lines in the retrieved passages for this request. It saves each line's passage ID, exact text and character offsets in memory. Identical lines have different IDs. A line longer than the 600-character citation limit stops grading.
2. The grader copies a short topic from the question for each requested fact and selects line IDs. An unsupported fact must have an empty list. For explicit compound questions such as “which …, and which …?”, the server requires a distinct topic from each clause. This check covers only that phrasing pattern and similar question words.
3. The server corrects small slips. A topic may differ from the question in capitals, curly or straight quotes, spacing and end punctuation, and the server then uses the question's own wording. It counts a repeated ID once, drops unknown IDs and keeps the first five lines. A topic left with no valid line is treated as unsupported.
4. The server still rejects malformed grades, reworded topics, repeated topics and omitted clauses. It verifies each selected span against the allowed pages and revision. An empty evidence list leads to a refusal in the beta. An invalid grade stops the request before generation.
5. The existing answer check still requires references covering every graded topic. Exact text proves where a quote came from. A reviewer must still judge whether it supports the claim.

On a grading failure the reader can inspect retrieved excerpts without another AI call. The UI labels them as retrieved text and offers no rating for the failed turn. The original attempt may already have used part of the daily allowance.

The public site stays in Replay. The stream format, database, models, invitation limits and retry settings are unchanged. The controlled comparison retains its original quote-based prompt and strict matching.

## Reproduce locally

With the locked dependencies cached, run these tests from the repository root. The tests use frozen FastAPI pages and simulated provider responses.

```powershell
uv run --locked --offline --all-extras pytest -q tests/test_grading.py tests/test_stage_report.py tests/test_pilot.py
```

The two-page example should return two claims with verified citations. With only the streaming page, missing support for the validation exception should produce a refusal and skip generation. Malformed grades should return a single terminal error with no claims, retries or generated answer.

## Diagnose a failure

The server adds a private `grade_failure` category to workflow logs for grading errors. The stream still reports `grader`. Keep any local export in the ignored `data/` directory. Use one workflow JSON object per line from a single index revision, without log prefixes or other service logs.

```powershell
uv run --locked --offline --all-extras python -m scripts.stage_report data/beta/workflow.jsonl
```

The log also counts corrected slips in `grade_repairs` and names the error classes behind any failure in `error_types`. It never includes error messages. The report prints timings and the totals for all three fields. It omits request IDs, questions, source text, responses and credentials. Keep provider payload logging disabled.

| Category | What to check |
| --- | --- |
| `empty_response`, `output_limit`, `incomplete_response` | The provider returned no text, reached the output limit or stopped abnormally. |
| `invalid_json`, `invalid_schema` | Compare the simulated output with the expected structured response. |
| `invalid_topic`, `duplicate_topic`, `omitted_topic` | Check that each topic copies distinct wording from the question and that each explicit clause is represented. |
| `invalid_reference`, `invalid_evidence` | Check passage numbers, line length, offsets and page scope. |
| `missing_quote`, `ambiguous_quote` | The quote-based grader could not locate a unique exact match. |
| `provider_error`, `unexpected` | Check provider availability or investigate the server path with simulated responses. |
| `unclassified` | The log contains no category. Earlier failures cannot be diagnosed retroactively. |

| Corrected slip | Meaning |
| --- | --- |
| `topic_text` | The topic matched after ignoring capitals, quote style, spacing or end punctuation. |
| `repeated_line`, `unknown_line`, `extra_lines` | Lines ignored because they were repeated, did not exist or exceeded five. |
| `no_valid_line` | Every selected line was unknown, so the topic counted as unsupported. A refusal here may be a grading slip, not a gap in the pages. |

Timeouts and quota denials retain their own outcomes. Do not retry automatically.

## Live validation stays separate

Offline tests check how the server handles a model response. They cannot establish which lines Gemini will select. After an approved deployment, follow the [private release checks](launch-7.md#check-the-private-release-separately) only with separate authorization for each live question. Keep billing off, verify free capacity and require the full allowance of three calls and 37,500 tokens before each check. Stop if the $0 budget is uncertain. The `uv` offline flag only controls dependency downloads.
