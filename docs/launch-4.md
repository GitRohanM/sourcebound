# Launch 4 — Validate the private beta

Use the [Launch 3 deployment](launch-3.md) with one operator and a small group of verified testers. The public portfolio stays in replay mode. These tools use the existing beta tables, protected preview and API. No additional service, model key, migration or background job is required.

## 1. Check the deployment without using the model

Use the exact HTTPS origins from the deployment record. Check that the API and preview belong to the intended project. Omit paths, query strings, trailing slashes and share tokens.

```powershell
$api = 'https://REPLACE-WITH-API-HOST'
$web = 'https://REPLACE-WITH-PREVIEW-HOST'
uv run --locked python -m scripts.validate_beta --api-origin $api --web-origin $web
```

The check verifies beta readiness, the semantic index, the document IDs, URLs and passage counts, and browser access to both POST routes. It sends empty, unauthenticated feedback requests to confirm that the API rejects missing credentials and an unapproved origin. It never sends a vote. Separately, confirm the preview requires sign-in in a private window and opens for an authorized user. Verify that the replay site cannot connect to the API.

## 2. Validate one live question

First confirm the free-tier, data handling and audience conditions in the [pilot guide](launch-2.md#prepare-a-real-pilot). Keep paid fallback, tracing and corrective retries off. Check the private usage report for both individual and global capacity. The default allowance of three calls and 37,500 reserved tokens can be consumed by one question. The entire beta shares at most 12 calls and 150,000 reserved tokens per UTC day. Earlier traffic, provider limits and failed calls can reduce availability.

In a private interactive terminal, run **one** check. Enter the individual code at the hidden prompt. Never include it in a command, URL, file or issue.

```powershell
uv run --locked python -m scripts.validate_beta --api-origin $api --web-origin $web --live both
```

Use `--live streaming` separately when allowance permits. Each invocation sends the same public walkthrough question once, with no conversation history or automatic retry. Neither command submits feedback.

| Selection | What to verify |
| --- | --- |
| Both pages | An answer names `EventSourceResponse` and `RequestValidationError`. Each identifier has a matching citation from its own FastAPI page. |
| Streaming only | The assistant abstains, names no removed exception and returns no claims. Every passage stays on the streaming page. |

The checker verifies stream order, revision, live mode, provider on generated claims, selected pages, passage identity, saved text and exact quote offsets. A passing identifier check still requires a person to review whether the evidence supports the full claim. A timeout, invalid quote, quota stop or truncated stream fails the check. Inspect the last stage before considering another request. Never resubmit a failed request automatically.

Local JSON records in `data/beta/checks/` contain the case, revision, timing, outcome and counts or failure stage. They omit questions, replies, credentials, request IDs and raw exception messages. Preflight failures create no live record. Compare with the server's `failed_stage`, `timings_ms` and usage totals. A server timeout can still consume the full invitation allowance. Retrieved excerpts remain available for inspection.

With the Launch 4 API, the individual provider timeout still applies. The beta workflow also has a shared 75-second deadline across retrieval, grading and generation. This leaves some room before the browser's 90-second limit for access checks, recording and delivery. A cold start or slow network can still interrupt the stream. The API rejects beta configurations that enable corrective retries or a second provider.

Only the beta answer step uses [Gemini Helium's minimal thinking level](https://aistudio.google.com/docs/whats-new-gemini-helium#understanding-thinking-levels) to reduce time spent turning verified quotes into short claims. Grading, citation validation and the output limit are unchanged. Check latency and citation quality on a fresh authorized run after deploying the change. A previous timeout alone does not identify the cause.

## 3. Invite verified testers privately

Use the restricted operator shell from [Manage invitations](launch-3.md#manage-invitations). Set `SOURCEBOUND_BETA_ADMIN_URL` there only. Never use the serving login for administration. Use a fresh anonymous group prefix of up to 29 lowercase letters, digits or hyphens. Reserve the suffixes `-01`, `-02` and `-03` for this group. Choose a separate prefix for the operator.

```powershell
uv run --locked python -m scripts.beta cohort wave-a --size 2
```

This writes two individual seven-day invitations in one transaction. Use `--size 3` to include a free-form question tester. Duplicate labels roll back the whole group. Only the digests reach PostgreSQL. The codes appear once in the private terminal. Revoke a lost code with `uv run --locked python -m scripts.beta revoke wave-a-01`.

The command does not grant Vercel access, create a share link or contact anyone. Arrange preview access for each approved tester separately. Keep the operator code private. Send each person their own code separately from the authorized preview link. Share only with verified eligible adults using the pilot for professional testing. Explain that Google may review prompts, evidence and responses to improve models. Exclude personal data, secrets and sensitive content.

1. Open Chat, choose Live, and select the assigned **Both pages** or **Streaming only** example. The optional third tester can type an original FastAPI question. The controls fill in a draft. Only **Ask** submits it.
2. Enter the personal code. Check the selected pages, then ask once. Review each highlighted quotation or the explanation for missing evidence.
3. Rate helpfulness and, for answers, citation support. Choose **Unsure** to skip that judgment. Verify **Feedback saved** and try **Edit rating**. Saving a rating never resubmits a question.
4. If a timeout or quota message appears, inspect the excerpts or switch to Replay. Report the stage and outcome privately without forwarding the code or chat.

Assignments are suggestions. The server stores no question text or task identifier. Do not infer which question a tester actually asked from a label.

## 4. Review the results

```powershell
uv run --locked python -m scripts.beta dashboard --cohort wave-a
```

Open `data/beta/dashboard-wave-a.html` locally. Rerun the command to refresh it. The cohort filter matches exact numbered labels. Global calls and reserved tokens always include all users. Ratings, participation, latency and failure counts cover the selected group over the last seven days. Edits count once. Timeouts, quota stops and other failures cannot receive ratings. Treat missing feedback separately from negative votes.

Keep the live beta private until both scoped checks pass, testers can submit and edit ratings, and quota, timeout and access failures behave as expected. Stop on a scope leak or fabricated citation and add a regression test before resuming. Keep live results separate from simulated browser tests and the sealed benchmark.
