# Sourcebound

[![Checks](https://github.com/GitRohanM/sourcebound/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/GitRohanM/sourcebound/actions/workflows/checks.yml)

Sourcebound is a documentation assistant for FastAPI. Readers select the pages an answer may use. Each claim links to the saved passage behind it. When the selected pages leave a gap, the assistant explains what it could not verify.

**[Open the public site](https://sourcebound-theta.vercel.app)** to try a recorded example. It needs no account or keys.

- **Scoped hybrid search.** PostgreSQL combines vector similarity, English full-text search and exact identifier matching. The page and revision filter runs before any ranking.
- **Checked citations.** The server validates every quote against the exact characters of a saved passage before sending a claim.
- **Refusal over guessing.** A grader checks that the evidence covers each part of the question. One optional corrective search can look for missing parts.
- **Repeatable evaluation.** Pinned pages, frozen vectors and fingerprinted labels let CI recompute the rankings without a provider account.

## Contents

[Status](#status) · [How it works](#how-it-works) · [Quick start](#quick-start) · [Local pilot](#run-the-local-pilot) · [API](#api) · [Configuration](#configuration) · [Evaluation](#evaluation) · [Tests and CI](#tests-and-ci) · [Release](#release-and-live-access) · [Repository layout](#repository-layout) · [Documentation](#documentation)

## Status

| Part | State |
| --- | --- |
| Public site | Replay only. It serves a recorded fixture, and live questions are disabled. |
| [Private live pilot](docs/launch-2.md) | Opt-in and invitation-only. It uses a Gemini index and a separate browser build. |
| [Private beta](docs/launch-3.md) | Opt-in. It adds revocable individual codes, daily allowances, ratings and a private operator report. |
| [Launch 5](docs/launch-5.md) | Invitation balances, timeout quotes and offline evidence review. Live answer quality still needs validation. |
| [Launch 6](docs/launch-6.md) | Local review sessions, paired workflow comparisons, deployment checks and private pilot metrics. Tester expansion is pending. |
| [Launch 7](docs/launch-7.md) | Offline answer audits, benchmark review progress and a balance check before each live validation. Human review and paired live evidence are pending. |
| [Launch 7.1](docs/launch-7-1.md) | The private beta grader selects numbered source lines and tolerates small slips in the reply. Offline checks cover repeated text and incomplete grades. Live confirmation is pending. |
| Corrective search | Implemented and off by default. The offline comparison showed no benefit. |
| Answer quality | **Unmeasured.** None of the 40 development labels has human approval yet, and the 20 held-out cases remain sealed. |

## How it works

```mermaid
flowchart LR
    Q[Question, pages<br/>and revision] --> P[Prepare]
    P --> R[Retrieve<br/>up to 8 passages]
    R --> G{Grade<br/>coverage}
    G -->|complete| A[Generate and<br/>validate quotes]
    G -->|gap, retry enabled| C[Correct<br/>once]
    C --> R
    G -->|gap| N[Abstain and<br/>name the gap]
    A --> S[Stream cited claims]
```

1. **Index.** The importer renders 20 English tutorial pages from [FastAPI commit a2041ab](https://github.com/fastapi/fastapi/tree/a2041abbd9a840b67d3e0567852ac548303bbdde) and splits them into 249 passages. Each index is an immutable revision, and publishing switches the active one atomically.
2. **Retrieve.** Each search branch ranks up to 16 passages within the selected pages. Reciprocal rank fusion combines them. The final eight exclude overlapping text and keep an exact identifier match when one exists.
3. **Grade.** The grader maps each part of the question to exact quotes. If a part has no evidence, the workflow abstains. With corrective search enabled, it first runs one more search on the same pages and revision.
4. **Answer.** The generator can cite only graded evidence, from at most five passages. The server validates the whole answer, then streams the claims as server-sent events.

Two modes share this workflow. **Fixture mode** is the default. It uses deterministic word-hash vectors and answers only a small set of demonstration questions, including the [starters](apps/api/starters.json). **Live mode** uses Gemini for embedding, grading and generation, with an optional Groq fallback. It requires private access and explicit daily budgets.

| Layer | Tools |
| --- | --- |
| API and workflow | Python 3.12, FastAPI, LangGraph, Pydantic, Psycopg |
| Search and storage | PostgreSQL 17, pgvector with exact cosine distance over 768 dimensions |
| Web | Next.js static export, React, TypeScript, Tailwind CSS, Zod |
| Checks | pytest, Ruff, Vitest, Playwright, GitHub Actions |
| Hosting configuration | Vercel for the site, Docker and Render for the API |

## Quick start

Commands use PowerShell and start from the repository root.

| Goal | Requirements |
| --- | --- |
| [Explore the replay](#try-the-static-site) | Node 24 |
| [Check retrieval](#check-retrieval-without-a-provider) | uv, Docker Compose |
| [Build the index and run the API](#run-the-local-pilot) | Git, uv, Docker Compose, Node 24 |

### Try the static site

Replay needs no API, database or provider keys.

```powershell
Set-Location apps/web
npm ci
npm run build
npm run preview
```

Open [the local site](http://127.0.0.1:4173/), inspect both citations, then try **Streaming only**. See [Phase 5](docs/phase-5.md) for all six routes, live mode and browser checks.

### Check retrieval without a provider

The frozen inputs include the pinned pages and vectors. The database recomputes candidate rankings on every run.

```powershell
uv sync --locked --all-extras
docker compose up -d --wait postgres
$env:SOURCEBOUND_TEST_DATABASE_URL = 'postgresql://postgres:postgres@127.0.0.1:55432/sourcebound'
uv run --locked --all-extras pytest -q
uv run --locked --all-extras python -m evals run
```

The evaluation runs 120 searches and 16 literal checks. Any result outside the selected pages fails the run. If your Compose volume predates the current schema, [upgrade it](#upgrade-an-existing-volume) first.

### Reproduce the rejected page filter

On the same test database, the first command deliberately removes `and p.source = any(pages)` from `hybrid_candidates` inside a transaction. It should fail with `ScopeLeak: Scope or revision leak in D31` and roll back. The second command should pass with the filter restored.

```powershell
uv run --locked --all-extras python -m evals scope-control
uv run --locked --all-extras python -m evals run
```

CI requires both the expected failure and the passing rerun. See [Phase 2](docs/phase-2.md) for the review protocol and score definitions.

## Run the local pilot

This builds the index from the upstream source and publishes it to a local database. The first run downloads locked dependencies, the PostgreSQL image and the pinned FastAPI source. The default encoder is the local fixture, so no provider account is needed.

```powershell
uv sync --locked --all-extras
docker compose up -d --wait postgres
$env:SOURCEBOUND_DATABASE_URL = 'postgresql://postgres:postgres@127.0.0.1:55432/sourcebound'
uv run --locked --all-extras python -m ingestion render
uv run --locked --all-extras python -m ingestion estimate --full
uv run --locked --all-extras python -m ingestion pilot --full --publish
uv run --locked --all-extras python -m ingestion search "Which response streams SSE over POST?" --pages server-sent-events
```

| Command | What it does |
| --- | --- |
| `render` | Builds English HTML under `data/pinned/`, rejects unresolved code includes and verifies the starter evidence. |
| `estimate` | Reports document batches, approximate input tokens and raw vector bytes without calling a provider. |
| `pilot` | Stages and tests four pages. `--full` then tests all 20. Only `--publish` switches the active revision. The report is `data/phase1.json`. |
| `search` | Queries the active index. `--revision HASH` rejects a stale selection and `--lexical-only` skips the query embedding. Omitting `--pages` includes every page, while an empty `--pages` selects none. |

The sample password is for local development only. Keep the database on loopback. `docker compose stop postgres` stops the service and retains the volume. To use a local Supabase project instead, apply `supabase/migrations/` with the Supabase CLI and point the variables at that database.

See [Phase 1](docs/phase-1.md) for measured results and the live encoder comparison.

### Upgrade an existing volume

Compose applies the migrations only when it first creates the volume. An older volume may lack the answer API or the private beta tables. Follow the [Phase 3 view check](docs/phase-3.md#local-setup) for the answer API migration. Then check for the beta tables.

```powershell
docker compose exec -T postgres psql -U postgres -d sourcebound -Atc "select to_regclass('sourcebound.beta_testers')"
```

If the result is blank, apply that migration once. Existing pages are retained.

```powershell
Get-Content -Raw supabase/migrations/20261229000000_private_beta.sql |
  docker compose exec -T postgres psql -U postgres -d sourcebound -v ON_ERROR_STOP=1 -1
```

Check for the Launch 5 allowance function after the beta tables exist.

```powershell
docker compose exec -T postgres psql -U postgres -d sourcebound -Atc "select to_regprocedure('sourcebound.beta_allowance(uuid,integer,integer)')"
```

If the result is blank, apply the read-only lookup once.

```powershell
Get-Content -Raw supabase/migrations/20261230000000_beta_allowance.sql |
  docker compose exec -T postgres psql -U postgres -d sourcebound -v ON_ERROR_STOP=1 -1
```

### Run the API

The API uses a separate login that can search and reserve usage but cannot change the corpus. [Create it once](docs/phase-3.md#local-setup) and set `SOURCEBOUND_API_DATABASE_URL`, then start the server on port 8000.

```powershell
uv run --locked --all-extras python -m apps.api
```

In another terminal, connect the web app and open [chat](http://127.0.0.1:3000/chat/). Choose **Live**, then **Use example question**.

```powershell
Set-Location apps/web
npm ci
$env:NEXT_PUBLIC_API_ORIGIN = 'http://127.0.0.1:8000'
npm run dev
```

To check the main behavior by hand:

1. Keep both default pages selected and ask the example question. The answer should cite `EventSourceResponse` and `RequestValidationError` in separate passages.
2. Remove **Handling Errors** and ask again. The assistant should name the missing validation evidence and decline the combined answer.
3. Open the citations in the first answer. They should still show the original passages.

`npm run check:stream` in `apps/web` automates the two requests against a local API in fixture mode. The [saved traces](fixtures/phase-3-traces.json) show both outcomes and a simulated grader failure.

## API

| Route | Purpose |
| --- | --- |
| `GET /health` | Process liveness, without I/O |
| `GET /ready` | Database and published index readiness |
| `GET /api/v1/documents` | Available pages and the current revision |
| `GET /api/v1/allowance` | Private beta invitation balance and UTC reset, with no model call |
| `POST /api/v1/query/stream` | Scoped question, answered as a server-sent event stream |
| `POST /api/v1/feedback` | Rating on a completed response, for the private beta only |

A query must include the expected revision, and a stale one returns 409. Each worker admits three concurrent queries and 60 starts per minute, with 20 per visitor by default. The [OpenAPI schema](apps/api/openapi.json) defines the types and [Phase 3](docs/phase-3.md#stream-contract) describes the stream events.

## Configuration

No environment file is loaded automatically, so export variables in your shell. [.env.example](.env.example) lists the common settings and their defaults.

| Variable | Used by |
| --- | --- |
| `SOURCEBOUND_DATABASE_URL` | Importer, with write access to the corpus |
| `SOURCEBOUND_TEST_DATABASE_URL` | Evaluation and database tests, which roll back their changes |
| `SOURCEBOUND_EMPTY_DATABASE_URL` | HTTP walkthrough test, which writes to a fresh disposable database |
| `SOURCEBOUND_API_*` | API process: restricted login, origins, access mode, providers and budgets |
| `SOURCEBOUND_BETA_ADMIN_URL` | Beta operator commands only |
| `GEMINI_API_KEY` | Importer with a live encoder |
| `NEXT_PUBLIC_API_ORIGIN` | Web build. This value is public. Leave it empty for a replay-only site. |

Provider access is off by default. The server refuses to start in live mode without private access, a Gemini key and positive daily limits. It also refuses to combine public hosting with live providers.

## Evaluation

The benchmark has 60 cases: 40 for development and 20 held out. The offline comparison measures workflow behavior and local latency on the development cases.

Run `uv run --locked --offline python -m evals.review` after installing the dependencies. Open `data/review-session.html` to compare the 40 draft labels with the frozen pages, stage decisions and export a batch. The [review guide](docs/launch-6.md#review-the-development-cases) covers importing a batch and the script-free alternative.

With the pinned pgvector image cached locally, run `uv run --locked --offline --all-extras python -m scripts.quality_run` to prepare both review pages. The [answer audit guide](docs/launch-7.md) explains how to check claims, record the retrieval baseline and publish the reviewed aggregate. This workflow sends no provider requests.

| Variant | Answered | Abstained | Second searches | Median time to finish |
| --- | ---: | ---: | ---: | ---: |
| A. Hybrid search | 40 | 0 | 0 | 19.085 ms |
| B. Hybrid search and grading | 11 | 29 | 0 | 19.382 ms |
| C. B plus one corrective search | 11 | 29 | 29 | 35.166 ms |

The 29 second searches changed no outputs and added a median of 15.006 ms per case, so corrective search stays off. These figures come from the [bundled report](apps/web/public/benchmarks/development.json), which uses an offline extractive generator. They do not show which answers were correct, or predict provider quality or cost.

To rerun the five-case pilot, publish the fixture index and set the restricted API login as described above.

```powershell
uv run --locked --all-extras python -m evals.compare pilot
uv run --locked --all-extras python -m evals.compare validate
```

The pilot writes checkpoints, an audit worksheet and a report under `data/comparisons/`. The validation command checks the bundled report and needs no database. See [Phase 4](docs/phase-4.md) for the full comparison, human review and the decision rule.

## Tests and CI

```powershell
uv run --locked --all-extras ruff check .
uv run --locked --all-extras ruff format --check .
uv run --locked --all-extras pytest -q
npm --prefix apps/web ci
npm --prefix apps/web run typecheck
npm --prefix apps/web test
```

Database tests are skipped unless their variables are set. SDK tests use mocked responses. [Phase 5](docs/phase-5.md#browser-verification) covers the Playwright suite.

The [checks workflow](.github/workflows/checks.yml) runs on pull requests and on pushes to `main` and `feat/**`. It also checks database grants, API schema drift, a simulated pilot container and both site builds. The [refresh workflow](.github/workflows/refresh.yml) is manual and rebuilds the frozen inputs for review. Neither uses provider credentials.

## Release and live access

With Docker, uv, Python 3.12 and Node 24, assembly creates a static site and release record under `data/releases/` and a local API image. It deploys nothing. Use the directory it prints for both checks.

```powershell
npm --prefix apps/web ci
uv run --locked --all-extras python -m scripts.release assemble
$archive = 'data/releases/<printed-directory-name>'
uv run --locked --all-extras python -m scripts.release verify $archive
uv run --locked --all-extras python -m scripts.rehearse --restore $archive
```

- [Phase 6](docs/phase-6.md) covers release contents, the recorded walkthrough, [rollback](docs/phase-6.md#restore-a-compatible-release) and the checks required on a real host.
- [Launch 2](docs/launch-2.md) covers private live access, provider eligibility and the separate pilot build.
- [Launch 3](docs/launch-3.md) covers individual invitations, allowances, ratings and the private report.
- [Launch 4](docs/launch-4.md) covers scoped checks, tester assignments and the operator dashboard.
- [Launch 5](docs/launch-5.md) covers timeout handling, checking a balance, human review and the rollout criteria.
- [Launch 6](docs/launch-6.md) covers paired deployment checks, the reviewed retrieval baseline and pilot metrics.
- [Launch 7](docs/launch-7.md) covers offline answer audits, aggregate publication and live validation safeguards.
- [Launch 7.1](docs/launch-7-1.md) explains how the beta checks evidence and how to diagnose grading failures offline.

Keep provider keys, database credentials and access codes out of Git, URLs and frontend builds.

## Repository layout

| Path | Contents |
| --- | --- |
| [apps/api](apps/api) | FastAPI service, LangGraph workflow, providers and evidence checks |
| [apps/web](apps/web) | Next.js site, stream client and browser tests |
| [retrieval](retrieval) | Encoders, identifier matching and final passage selection |
| [ingestion](ingestion) | Page rendering, chunking, staging and publication |
| [evals](evals) | Labels, split, scoring and the [workflow comparison](evals/compare) |
| [supabase](supabase) | SQL migrations, literal checks and grant checks |
| [scripts](scripts) | Release, rehearsal, pilot and beta operator commands |
| [fixtures](fixtures) | Frozen pages, vectors and recorded event streams |
| [tests](tests) | Python unit and PostgreSQL integration tests |
| `data/` | Local reports, builds and checkouts, ignored by Git |

## Documentation

| Guide | Topic |
| --- | --- |
| [Phase 1](docs/phase-1.md) | Index results, revisions, caches and encoder qualification |
| [Phase 2](docs/phase-2.md) | Retrieval benchmark, label review and metrics |
| [Phase 3](docs/phase-3.md) | API setup, stream contract and provider controls |
| [Phase 4](docs/phase-4.md) | Corrective search comparison and final evaluation |
| [Phase 5](docs/phase-5.md) | Static site, live chat and browser checks |
| [Phase 6](docs/phase-6.md) | Release, rehearsal and rollback |
| [Launch 2](docs/launch-2.md) | Private live pilot |
| [Launch 3](docs/launch-3.md) | Private beta |
| [Launch 4](docs/launch-4.md) | Live validation and feedback |
| [Launch 5](docs/launch-5.md) | Reliability and evidence review |
| [Launch 6](docs/launch-6.md) | Quality validation and private beta |
| [Launch 7](docs/launch-7.md) | Answer audits and benchmark publication |
| [Launch 7.1](docs/launch-7-1.md) | Private beta grading and diagnostics |

## Known limits

- The corpus covers 20 pages at one FastAPI commit. The current FastAPI documentation may differ.
- A valid citation proves where a quote came from. It does not prove that the quote supports the claim.
- Fixture results catch regressions. They cannot predict how a live model will perform.
- Request limits are held in memory, so the API is designed for a single worker.

## License

This repository does not yet include a license for its own code. The bundled FastAPI documentation is covered by the [FastAPI MIT license](fixtures/FASTAPI-LICENSE).
