# Launch 3 — Private beta

For the operator checks, group invitations and feedback review, see [Launch 4](launch-4.md).

The beta is opt-in. Existing shared-code pilots and the replay-only portfolio keep their current behavior. The beta reuses the pilot API, static frontend and PostgreSQL database. No analytics service, scheduled job, new hosting plan or extra model call is required.

## What changes for a tester

Open the private preview link, select **Live**, enter an individual code and ask a question. Each completed response offers **Helpful** and **Not helpful**. On an answer with citations, open the quotes and indicate whether they support the answer. **Unsure** skips that judgment. Save the rating, or use **Edit rating** to replace it. A failed save can be retried without asking the question again. Changing the code or switching to Replay clears the beta conversation.

The link controls access to the site. The individual code authorizes API requests, including feedback. Keep them separate. Only invite personally verified eligible testers under the [pilot's data-use and eligibility rules](launch-2.md#prepare-a-real-pilot). Keep personal information, credentials and sensitive questions out of the pilot.

## Enable on a private pilot

1. Keep the [Launch 2](launch-2.md) pinned semantic index, restricted serving login and protected preview. Apply [the beta migration](../../supabase/migrations/20261229000000_private_beta.sql) after the existing migrations using a database operator. Run [the release grant checks](../../supabase/tests/release.sql). The API role has no direct access to the three new tables.
2. Confirm that the model project is still on an eligible unbilled free tier and the hosting workspaces cannot bill overages. Keep provider keys in the API service. Keep tracing, corrective retries and Groq off. Do not enable paid fallback. The application caps below supplement provider-side billing controls.
3. Issue an individual code for the operator. Deploy the API with the following settings together. Remove the old shared `SOURCEBOUND_API_PILOT_TOKEN` from the environment. Keep the existing verified key, TLS database connection, live encoder, timeouts and exact origin list. Include only the private preview origin and any required loopback origin. Never allow a wildcard.

```dotenv
SOURCEBOUND_API_BETA=true
SOURCEBOUND_API_PUBLIC=false
SOURCEBOUND_API_GEMINI_FREE_VERIFIED=true
SOURCEBOUND_API_GROQ_FREE_VERIFIED=false
SOURCEBOUND_API_CORRECTIVE=false
SOURCEBOUND_API_DAILY_CALLS=12
SOURCEBOUND_API_DAILY_TOKENS=150000
SOURCEBOUND_API_VISITOR_REQUESTS=3
LANGSMITH_TRACING=false
```

4. Build the separate [pilot frontend](launch-2.md#prepare-a-real-pilot) against that API and deploy the export to a protected preview. Update the origin allowlist if its hostname changes. Verify `/ready` returns 200 with `X-Sourcebound-Access: pilot` and `X-Sourcebound-Feedback: enabled`. Run `scripts.pilot probe` for the exact HTTPS origin. Confirm missing, expired, revoked and shared credentials fail. Verify the replay deployment stays isolated.
5. Send the protected link and an individual code privately to each approved tester. Never distribute the old shared API code. The link and the tester code expire independently.

## Manage invitations

Run these commands from the repository root in a private operator shell. Supply `SOURCEBOUND_BETA_ADMIN_URL` through the operator's environment only. Use a TLS-verified connection for hosted PostgreSQL. The operator needs access to the beta tables and read access to `sourcebound.daily_usage`. Keep this credential out of Render, Git, CI and frontend builds.

```powershell
uv run --locked python -m scripts.beta issue tester-01
uv run --locked python -m scripts.beta issue tester-02 --days 7 --calls 3 --tokens 37500
uv run --locked python -m scripts.beta revoke tester-02
uv run --locked python -m scripts.beta dashboard
```

Use anonymous labels with lowercase letters, digits and hyphens. The code appears once in an interactive terminal. Only its SHA-256 digest is stored. Revoke a lost code and issue a new one under a new label. Expired or revoked codes cannot submit questions, reserve another provider call or save feedback. An already dispatched provider request can finish.

The defaults are seven days, three calls and 37,500 reserved tokens per tester per UTC day. A typical first question uses three calls for embedding, grading and generation. A follow-up can need more. The shared counters include earlier pilot traffic that day. The API refuses beta settings above 12 calls or 150,000 reserved tokens daily. Individual allowances compete for the shared budget, so five invitations do not guarantee five answers. Both counters must allow each call. A failed provider request keeps its reservation. Quota failures stop the workflow. Nothing automatically resubmits a question.

## Review the private report

Open `data/beta/dashboard.html` locally and rerun the dashboard command to refresh it. The report is a read-only snapshot. It contains no network scripts, invitation credentials or individual question text. Keep it outside all site exports.

- Daily calls and reserved tokens come from PostgreSQL. Reservations are conservative estimates.
- Seven-day statistics include completed turns, first-claim and total server latency, response outcomes, quota stops and votes. A disconnect can leave a reservation without a completed response.
- Quote validation checks exact spans in the selected passages. The support percentage measures tester judgments on rated answers only. It cannot establish factual accuracy. Use the separate evaluation suite for benchmark results.
- The beta tables store pseudonymous labels, identifiers, quotas, times, outcomes, counts and optional ratings. They omit questions, replies, quotes and IP addresses. The seven-day window filters the report. Older records remain until an operator removes them. Existing provider data handling still applies.

## Test without model traffic

Use a disposable migrated PostgreSQL database with pgvector for integration tests. Set `SOURCEBOUND_TEST_DATABASE_URL` for rollback-only cases. The separate `SOURCEBOUND_EMPTY_DATABASE_URL` walkthrough writes fixture data and requires an empty disposable database. Never point tests at the pilot.

```powershell
uv run --locked --all-extras pytest -q tests/test_beta_postgres.py tests/test_pilot.py tests/test_stream.py
$env:SOURCEBOUND_RECORD_BUILD = '1'
$env:NEXT_PUBLIC_API_ORIGIN = 'http://127.0.0.1:8198'
npm --prefix apps/web run build
npm --prefix apps/web run test:e2e
Remove-Item Env:SOURCEBOUND_RECORD_BUILD, Env:NEXT_PUBLIC_API_ORIGIN
```

The browser tests intercept the loopback API. To pause the beta, disable access to the private service. To deliberately return to shared-code mode, remove the beta flag, issue a fresh shared token and restore the previous pilot settings. Keep the shared usage ledger intact. The public replay requires no changes.
