# Launch 5 — Reliable answers and evidence review

The public portfolio stays in Replay. The changes below have been exercised locally with frozen FastAPI pages, a disposable database and simulated provider responses. The hosted migration, live validation, human review and tester rollout are separate steps.

## What a tester sees

- During a slow start, Chat explains that the host may be waking up. Replay stays available. The browser sends one readiness request and never submits a question automatically.
- **Check allowance** shows the current code's remaining calls and reserved-token budget, whether the shared pool is exhausted and the reset at 00:00 UTC. **Refresh allowance** requests another snapshot. Checking makes no model call and reserves nothing. Another request, a provider limit or an expiring code can still prevent the next answer.
- **Ask** is disabled while checking or when a known limit is exhausted. Editing the code, asking a question or switching to Replay clears the displayed balance. The browser discards it at reset. There is no polling.
- If writing the answer times out after grading, **Source quotes only** shows exact text. **See quote in context** opens the saved passage. Check that the quote actually supports the requested fact. If grading itself times out, Chat warns that the retrieved passages may be unrelated.
- A timed-out turn remains a failure. It can consume the daily allowance, cannot be rated and never triggers another model request. The tester can clear the conversation and switch to Replay.

The beta client opts in with `POST /api/v1/query/stream?timeout_evidence=true`. An eligible terminal timeout can carry up to eight distinct excerpts, using the first checked span for each question part. The server checks page, revision, passage, offsets and exact text. The browser checks the event sequence and validates quotes against its received passages before displaying them. Omit the flag to keep the Launch 4 event format.

Beta prompts use compact JSON and ask for concise claims with exact identifiers. The existing output limit, shared deadline and citation checks remain in place. Only a live comparison can show whether latency improved.

## Review the evidence offline

With the locked dependencies installed, run the following from the repository root.

```powershell
uv run --locked --offline python -m evals.review
```

Open `data/development-review.html` in a browser. The page includes 40 development cases, highlighted quotes and the full frozen text of the indexed pages. It needs no server or script. Filter by decision, open a case and inspect the allowed pages. For a proposed refusal, look for alternate evidence on every selected page. Verify the expected outcome, facts, question wording and scope.

A human reviewer records each decision using the case-specific command on the page. Replace both placeholders. Choose `approved` or `rejected` and a reviewer identifier suitable for the repository. Refresh the page after running the command. Opening the file records nothing. The [ledger](../../evals/reviews.json) binds decisions to the current labels and corpus. Keep the 20 held-out cases sealed.

For the retrieval comparison, set `SOURCEBOUND_TEST_DATABASE_URL` to a disposable, migrated local database. The second command validates the bundled workflow comparison without a database.

```powershell
uv run --locked --offline --all-extras python -m evals run
uv run --locked --offline --all-extras python -m evals.compare validate
```

| Local check | Result before label review |
| --- | --- |
| Vector, keyword and hybrid retrieval | 120 searches across 40 cases, zero scope leaks |
| Literal fixtures | 16 passed |
| Approved development labels | 0 of 40. Retrieval scores remain empty. |
| Answer quality | Unmeasured. The offline comparison shows workflow behavior only. |

Review all 40 cases. Wait for approval of all 30 answerable labels before recording the [retrieval baseline](phase-2.md#metrics-and-limits). The ten insufficient cases check scope and missing evidence. Review generated claims separately using the [comparison guide](phase-4.md). Keep corrective search off unless the reviewed comparison justifies it.

## Prepare a private deployment

1. Confirm the [pilot conditions](launch-2.md#prepare-a-real-pilot) still hold. Keep Gemini billing unlinked, Render on Free without billable overages, Supabase on Free and Vercel on Hobby. If a workspace can charge for overages or the allowance is uncertain, pause live testing and use Replay. Keep tracing, additional providers and corrective retries off.
2. After the [Launch 3 migration](launch-3.md#enable-on-a-private-pilot), apply [the allowance migration](../../supabase/migrations/20261230000000_beta_allowance.sql) once with the database operator. Run [the grant checks](../../supabase/tests/release.sql). The API role receives execute permission on a read-only function, with no new table access.
3. Deploy the API and a protected preview with the existing private settings and exact allowed origins. Leave the public build's `NEXT_PUBLIC_API_ORIGIN` empty. Keep codes, database credentials and provider keys out of the build.
4. Set `$api` and `$web` to the exact HTTPS origins as in [Launch 4](launch-4.md#1-check-the-deployment-without-using-the-model). Run the following check without a code or live question.

```powershell
uv run --locked python -m scripts.validate_beta --api-origin $api --web-origin $web --check-allowance
```

The check verifies the document catalog, browser access for the allowance request and rejection of missing credentials and unapproved origins. Separately, use an active operator code in the protected UI to verify **Check allowance** and **Refresh allowance**. Both use `GET /api/v1/allowance` with a bearer token and a private, non-cacheable response. Confirm that the counts stay unchanged when no one else is active. Test that a signed-out browser cannot enter the preview and that public Replay sends no API traffic.

If validation fails, pause invites. Restore the previous API, preview and origin together. The additive function can remain unused. If the budget cannot be guaranteed, suspend live access and keep Replay available.

## Decide whether to invite testers

Keep the current maximums of three calls and 37,500 reserved tokens per code, shared across a total of 12 calls and 150,000 reserved tokens per UTC day. A full answer can use three calls. Four such questions could exhaust the entire day's shared call cap. Failures and operator checks also count. Application limits alone cannot prevent hosting charges.

Require both [scoped checks](launch-4.md#2-validate-one-live-question) to pass on the release being tested. Inspect the two citations manually. Removing the error-handling page must prevent the combined answer. Never retry automatically or request another run while a scheduled check is outstanding.

Start with two verified testers, then add one to three more only after checking capacity, correct refusals, saved and edited ratings, and failure handling. Use [individual invitations](launch-4.md#3-invite-verified-testers-privately) and separate preview access. Keep the pilot private and use only eligible, non-sensitive questions. Stop on a scope leak or fabricated citation.

Refresh the [private dashboard](launch-4.md#4-review-the-results) for each group. The following goals are proposed for the pilot. Always include the raw counts.

| Measure over seven days | Goal | Interpretation |
| --- | --- | --- |
| Completed turns | At least 90% | Answers, abstentions and clarification requests divided by recorded turns |
| Median response time | At most 30 seconds | Includes recorded failures |
| Helpful ratings | At least 80% | Helpful votes divided by submitted helpfulness votes |

Inspect timeout counts, citation support and missing votes separately. Disconnected requests can be absent from the recorded turns. A small pilot can reveal failures but cannot establish general answer quality. Keep private activity, simulated checks and benchmark results separate.
