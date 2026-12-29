# Grounded streaming answers

The local demo runs the actual PostgreSQL rankings, LangGraph workflow, HTTP stream and TypeScript citation checks. Its offline grader and generator recognize the [starter scenarios](../../evals/fastapi-starter.json) and the two-page walkthrough. They require matching saved text. A new question outside that fixture set returns excerpts and a grader error. Live model quality, account eligibility and free quotas remain unverified.

## Local setup

Use Python 3.12, uv, Docker Compose and Node 24. Run the [full local pilot](../running.md#run-the-local-pilot) once to publish the 20-page corpus. An existing published Phase 1 fixture works without reimporting. From the repository root in PowerShell, start the database and check for the API view.

```powershell
uv sync --locked --all-extras
docker compose up -d --wait postgres
docker compose exec -T postgres psql -U postgres -d sourcebound -Atc "select to_regclass('sourcebound.ready_documents')"
```

Fresh volumes apply both migrations automatically. If the view check returns a blank line on a Phase 1 volume, apply the new migration once. This retains all indexed pages.

```powershell
Get-Content -Raw supabase/migrations/20261228000000_answer_api.sql |
  docker compose exec -T postgres psql -U postgres -d sourcebound -v ON_ERROR_STOP=1 -1
```

Create a dedicated login once with `docker compose exec postgres psql -U postgres -d sourcebound`. Run these commands inside psql and choose a local password when prompted.

```sql
CREATE ROLE sourcebound_local LOGIN IN ROLE sourcebound_api;
\password sourcebound_local
\q
```

Use a direct PostgreSQL connection or a session pooler. The API sets the restricted group role on each pooled connection. It can read the published manifest, execute scoped search and reserve usage. It cannot update the corpus. Keep importer credentials out of the API process.

```powershell
$credential = Get-Credential -UserName sourcebound_local -Message "Local API database login"
$password = [Uri]::EscapeDataString($credential.GetNetworkCredential().Password)
$env:SOURCEBOUND_API_DATABASE_URL = "postgresql://sourcebound_local:$password@127.0.0.1:55432/sourcebound"
$env:SOURCEBOUND_API_GEMINI_FREE_VERIFIED = "false"
# Exercise the retry path explicitly for this local walkthrough.
$env:SOURCEBOUND_API_CORRECTIVE = "true"
uv run --locked --all-extras python -m apps.api
```

The single worker listens on loopback port 8000. The launcher uses a Windows-compatible selector loop and closes its pool on shutdown. In another terminal, exercise the API with the browser client.

```powershell
Set-Location apps/web
npm ci
npm run check:stream
```

The check submits the same question under two scopes. First, it resolves `EventSourceResponse` and `RequestValidationError` to two distinct passages. Next, it keeps the previous user question and removes the validation page. The API names the missing exception evidence and sends no claims. The [sanitized traces](../../fixtures/phase-3-traces.json) also show a simulated provider failure. The full visual chat and source inspector belong to Phase 5.

## Request and evidence rules

| Route | Behavior |
| --- | --- |
| `GET /health` | Reports process liveness without I/O. |
| `GET /ready` | Checks the database and published corpus within three seconds. Returns 503 on failure. |
| `GET /api/v1/documents` | Lists page IDs, titles, canonical URLs, chunk counts and the current revision. |
| `POST /api/v1/query/stream` | Accepts a question, the expected revision, optional document IDs and up to four previous questions. Returns an SSE stream or rejects invalid input before streaming. |

Use the revision from the document list. A stale revision returns 409. Unknown or duplicate page IDs return 422. Omitting the page list selects all published pages. An empty list selects none. Each history entry carries its original page IDs and revision. Only questions whose whole scope is still permitted can help resolve a follow-up. The service never needs prior assistant text. The browser retains earlier evidence with its original request.

The server accepts up to 16 KiB per POST, 1,200 characters per question, three concurrent queries and 60 query starts per minute per worker. It uses up to three database connections. Only approved standalone starter queries can reuse a vector for up to one hour. The cache key includes page set, encoder, task and revision. Ad hoc text and conversation history bypass it.

Search combines exact cosine, English text and whole symbols. A failed query embedding leaves the lexical branches available. The grader sees at most eight candidates per attempt. The workflow verifies span membership, preserves complementary support, trims to five passages and checks coverage again. A single corrective search targets only missing parts within the same revision and page set. Incomplete evidence produces an abstention. A grading outage or quota failure produces a service error and available excerpts.

## Stream contract

Every JSON data frame includes version 1, request ID, revision, sequence number and attempt. The response exposes `X-Request-ID` to the configured origins. The browser checks these fields before accepting a claim.

- `status` reports the stage and fixture or live mode.
- `retrieval` carries the final saved texts, canonical source metadata, branch ranks, matched symbols and scores. Citations reference those saved texts.
- `claim` carries a validated statement, provider and server-issued citations. Offsets count Unicode code points from the beginning of the passage, including indentation. The start is inclusive and the end exclusive. The [shared example](../../fixtures/stream-v1.json) selects the second copy of a line following an emoji.
- `done` records an answer, abstention or clarification. `error` records a service failure. Each connected stream ends once. Cancellation stops upstream work. Unexpected EOF leaves an interrupted turn. The client never automatically repeats a generation request.

The generator can select only previously checked evidence references. The API buffers and validates the answer before emitting individual claim events. Citation validation proves the origin of a quote. Factual support still needs a separate audit.

## Provider controls

For the invite-only HTTP service, use the [Launch 2 setup](launch-2.md). Enabling Gemini on the server requires a separate pilot code and the matching published semantic index. The original walkthrough below uses fixture settings.

Default operation uses no provider keys. Keep the verification flags in [.env.example](../../.env.example) off until the relevant account and models are confirmed eligible. The optional live configuration requires the corresponding keys and explicit daily call and token caps. PostgreSQL reserves budget before each SDK call using input size plus an output allowance. The reservation is conservative and separate from reported token usage. Missing budget or an unavailable counter stops further calls.

The configured adapters use Flash-Lite for grading and ambiguous follow-ups, Helium for generation (Flash-Lite in the private beta) and optionally Groq for one timeout or rate-limit fallback before any visible claim. The fallback receives the same validated evidence. Provider credentials stay on the server. The service logs request IDs, timings, outcome and usage without raw questions or answers.

## Checks

```powershell
uv run --locked --all-extras ruff check .
uv run --locked --all-extras ruff format --check .
uv run --locked --all-extras pytest -q
uv run --locked --all-extras python -m apps.api.export
Set-Location apps/web
npm run generate:api
npm run typecheck
npm test
npm run build
```

Set `SOURCEBOUND_TEST_DATABASE_URL` for rollback-only database tests. The HTTP integration test also needs `SOURCEBOUND_EMPTY_DATABASE_URL` pointing at a fresh migrated, disposable database. It publishes a test revision and exercises daily counters. CI creates this database for each run and checks both schema exports for drift. No private benchmark data is required.
