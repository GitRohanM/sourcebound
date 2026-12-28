# Sourcebound

Sourcebound is a documentation assistant for FastAPI. Readers select the pages an answer may use. Each claim links to the saved passage behind it. When the selected pages leave a gap, the assistant explains what it could not verify.

**Launch 1** — The [public portfolio](https://sourcebound-theta.vercel.app) runs a recorded replay without credentials. The [release guide](docs/phase-6.md) covers the static build, isolated Docker rehearsal and rollback.

**Launch 2** — The [private live pilot](docs/launch-2.md) adds access-controlled questions, a semantic index and a separate browser build. Public live questions remain disabled. The local checks use simulated provider responses.

**Launch 3** — The [opt-in private beta](docs/launch-3.md) gives each tester a revocable invitation and a daily allowance. Testers can rate responses and citation support. Operators can generate a private report on their own machine.

The fixture indexes 20 English FastAPI pages and 249 passages from [FastAPI commit a2041ab](https://github.com/fastapi/fastapi/tree/a2041abbd9a840b67d3e0567852ac548303bbdde). The corpus revision is `fca1054841dc7464c4d88f7dc16b1f2dc79081a3bff995855f61ddad54416e36` with encoder `fixture-words-v3`. In the [offline development comparison](apps/web/public/benchmarks/development.json), 29 retries changed zero outputs and added 15.006 ms to the median paired completion time across 40 cases. Corrective search stays off by default. Answer quality and live provider cost remain unmeasured.

## Try the static site

With Node 24, run these commands from the repository root. Replay needs no API, database or provider keys.

```powershell
Set-Location apps/web
npm ci
npm run build
npm run preview
```

Open [Sourcebound](http://127.0.0.1:4173/), inspect both citations, then try **Streaming only**. See [Phase 5](docs/phase-5.md) for live mode and browser checks.

## Verify a release locally

With Docker, uv, Python 3.12 and Node 24, run from the repository root. Assembly creates a static site and release record under `data/releases/` and a local API image. It makes no deployment. Use the directory printed by assembly for both checks.

```powershell
npm --prefix apps/web ci
uv run --locked --all-extras python -m scripts.release assemble
$archive = 'data/releases/<printed-directory-name>'
uv run --locked --all-extras python -m scripts.release verify $archive
uv run --locked --all-extras python -m scripts.rehearse --restore $archive
```

The [walkthrough instructions](docs/phase-6.md#record-the-walkthrough) reproduce the identifier lookup, exact passages, refusal and benchmark decision. The [rollback procedure](docs/phase-6.md#restore-a-compatible-release) explains what to retain with each build.

## Compare the three workflows

Use the published fixture corpus and API login from the [local setup](docs/phase-3.md#local-setup). Run the following from the repository root. The five-case pilot runs without any model credentials.

```powershell
uv run --locked --all-extras python -m evals.compare pilot
uv run --locked --all-extras python -m evals.compare validate
```

The pilot writes local checkpoints, an audit worksheet and a report under `data/comparisons/`. The validation command checks the bundled static report. See [Phase 4](docs/phase-4.md) for the full development comparison, release checks and limits.

## Try the scoped answer workflow

The [Phase 3 walkthrough](docs/phase-3.md) connects the TypeScript client to the local API. It checks that the same question produces two cited claims with both pages selected and a precise refusal after removing the validation page. See the [sanitized event traces](fixtures/phase-3-traces.json) for both outcomes and a simulated grader failure.

## Check retrieval without a provider

With uv and Docker Compose installed, run these commands from the repository root in PowerShell. The frozen inputs include the pinned pages and vectors. The database recomputes candidate rankings on every run.

```powershell
uv sync --locked --all-extras
docker compose up -d --wait postgres
$env:SOURCEBOUND_TEST_DATABASE_URL = 'postgresql://postgres:postgres@127.0.0.1:55432/sourcebound'
uv run --locked --all-extras pytest -q
uv run --locked --all-extras python -m evals run
```

### Reproduce the rejected page filter

On the local test database above, the first command deliberately removes `and p.source = any(pages)` from `hybrid_candidates` inside a transaction. D31 then returns evidence outside the selected pages. The check fails with `ScopeLeak: Scope or revision leak in D31` and rolls back automatically. The second command exercises the restored predicate before ranking candidates.

```powershell
uv run --locked --all-extras python -m evals scope-control
uv run --locked --all-extras python -m evals run
```

The restored query passed 120 searches and 16 literal checks with zero scope leaks. CI requires both the expected failure and the passing rerun. See [Phase 2](docs/phase-2.md) for the review protocol and score definitions.

## Run the local pilot

Install Git, uv and Docker with Compose. Run the following in PowerShell from this repository. The initial setup downloads locked dependencies, the PostgreSQL image and the [pinned FastAPI source](https://github.com/fastapi/fastapi/tree/a2041abbd9a840b67d3e0567852ac548303bbdde). The default pilot uses local fixture vectors and requires no provider account.

```powershell
uv sync --locked --all-extras
docker compose up -d --wait postgres
$env:SOURCEBOUND_DATABASE_URL = 'postgresql://postgres:postgres@127.0.0.1:55432/sourcebound'
$env:SOURCEBOUND_TEST_DATABASE_URL = $env:SOURCEBOUND_DATABASE_URL
uv run --locked --all-extras python -m ingestion render
uv run --locked --all-extras python -m ingestion estimate --full
uv run --locked --all-extras python -m ingestion pilot --full --publish
uv run --locked --all-extras python -m ingestion search "Which response streams SSE over POST?" --pages server-sent-events
uv run --locked --all-extras pytest -q
uv run --locked --all-extras ruff check .
uv run --locked --all-extras ruff format --check .
```

Migrations run on first initialization of the Compose volume. For an existing Compose volume, follow the [upgrade instructions](docs/phase-3.md#local-setup). If using an existing local Supabase project, apply the migrations under `supabase/migrations/` with the Supabase CLI and point the environment variables to that development database instead. Keep the database on loopback. The sample password is for local development only. Use `docker compose stop postgres` to stop the local service while retaining the volume.

### What the commands do

- `render` builds English HTML from the pinned checkout under `data/pinned/`. It normalizes newlines in upstream staging, rejects unresolved code includes and verifies the original starter evidence.
- `estimate` reports cold document batches, approximate input tokens and raw vector bytes. Query calls, provider-specific tokenization, SQL indexes and retained revisions affect total usage.
- `pilot` stages four pages. With `--full`, it qualifies the four-page index first and then tests all 20. Only `--publish` switches the active revision. The detailed local report is `data/phase1.json`. Repeating a pilot rechecks queries even when the document import costs zero calls.
- `search` uses the active corpus. Supply `--revision HASH` to reject stale selections. Omitting `--pages` includes all pages. An empty `--pages` selects none. Use `--lexical-only` to skip query embedding. Ad hoc questions bypass the cache.
- `pytest` uses rollback-only database tests when `SOURCEBOUND_TEST_DATABASE_URL` is set. The corpus tests use the frozen articles. The optional SDK tests use mocked responses.

See [Phase 1 verification and limitations](docs/phase-1.md) for the measured results and the live comparison procedure.

## The first acceptance test

1. Select the pages on server-sent events and error handling. Ask which response class streams a POST chat response and which exception handles invalid request data.
2. Verify that the answer cites separate passages for `EventSourceResponse` and `RequestValidationError`.
3. Remove the error-handling page and repeat the question in the same conversation with a warm cache.
4. Verify that the assistant identifies the missing validation evidence and declines the combined answer. The earlier answer should still open its original sources.

## Implementation phases

1. Index a pinned revision of the English FastAPI documentation in PostgreSQL with pgvector, full-text search and exact identifier matching.
2. Establish a retrieval baseline using reviewed cases and provider-free regression tests.
3. Build the FastAPI and LangGraph workflow with scoped retrieval, one optional corrective search and validated citations.
4. Measure whether grading and corrective search improve supported answers, and report their cost and latency.
5. Build a Next.js interface for live questions, saved replays, source inspection and benchmark results.
6. Verify deployment, reproduce the evaluation and test rollback.
