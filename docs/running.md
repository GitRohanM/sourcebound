# Run and operate Sourcebound

Setup, configuration and operator commands. The [README](../README.md) explains what the project does and how it performed. The [history folder](history/README.md) keeps the notes written at each stage.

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

Open [the local site](http://127.0.0.1:4173/), choose **Try the demo** and open a citation. Then pick a question under **Declined**. See [Phase 5](history/phase-5.md) for all six routes, live mode and browser checks.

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

CI requires both the expected failure and the passing rerun. See [Phase 2](history/phase-2.md) for the review protocol and score definitions.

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

See [Phase 1](history/phase-1.md) for measured results and the live encoder comparison.

### Upgrade an existing volume

Compose applies the migrations only when it first creates the volume. An older volume may lack the answer API or the private beta tables. Follow the [Phase 3 view check](history/phase-3.md#local-setup) for the answer API migration. Then check for the beta tables.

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

The API uses a separate login that can search and reserve usage but cannot change the corpus. [Create it once](history/phase-3.md#local-setup) and set `SOURCEBOUND_API_DATABASE_URL`, then start the server on port 8000.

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

`npm run check:stream` in `apps/web` automates the two requests against a local API in fixture mode. The [saved traces](../fixtures/phase-3-traces.json) show both outcomes and a simulated grader failure.

## API

| Route | Purpose |
| --- | --- |
| `GET /health` | Process liveness, without I/O |
| `GET /ready` | Database and published index readiness |
| `GET /api/v1/documents` | Available pages and the current revision |
| `GET /api/v1/allowance` | Private beta invitation balance and UTC reset, with no model call |
| `POST /api/v1/query/stream` | Scoped question, answered as a server-sent event stream |
| `POST /api/v1/feedback` | Rating on a completed response, for the private beta only |

A query must include the expected revision, and a stale one returns 409. Each worker admits three concurrent queries and 60 starts per minute, with 20 per visitor by default. The [OpenAPI schema](../apps/api/openapi.json) defines the types and [Phase 3](history/phase-3.md#stream-contract) describes the stream events.

## Configuration

No environment file is loaded automatically, so export variables in your shell. [.env.example](../.env.example) lists the common settings and their defaults.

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

The benchmark has 60 questions: 40 for development and 20 held out. The held-out set stayed sealed until the [final test](#final-test). The [review ledger](../evals/reviews.json) names who checked each of the 40 development labels. So far that is Claude, an AI, which compared each label with the saved pages. No person has checked them yet, so scores that use them are provisional. A person's decision replaces the AI check when it is imported.

### Search scores

[`evals/semantic.json`](../evals/semantic.json) compares keyword, Gemini vector and combined search on the 30 answerable questions. The Gemini vectors are saved in the repository, so this needs a test database but no key. CI runs the same check.

```powershell
uv run --locked --all-extras python -m evals.semantic --check
```

[`evals/baseline.json`](../evals/baseline.json) uses the offline word-hash vectors. It only guards against regressions and is not a measure of real search quality.

### Recorded answers

[Twelve preselected questions](../evals/compare/runs.py) are asked once each. Start Docker Desktop, then run the command and paste a Gemini key into the window that opens. The window shows progress and closes by itself. The key is used for that run only and is never saved.

```powershell
uv run --locked --all-extras python -m scripts.live_session
```

It uses a temporary local database and about 35 Gemini requests. A quota stop keeps finished answers, and so do two failures in a row. The next run continues from there. A finished recording is never repeated for a better score. Changing the API or evaluation code starts a new recording.

Review the answers in `data/answer-review.html`, save the file, then import and publish it. Add `--board` to write that page again. It mixes in four answers that are wrong on purpose, and the import is refused unless the reviewer rejects all of them. A person reviewed the published recording this way on 29 December 2026. Replace `RUN_ID`, `FILE` and the handle.

```powershell
uv run --locked --all-extras python -m evals.recording RUN_ID --import-reviews FILE --reviewer YOUR_HANDLE
uv run --locked --all-extras python -m evals.recording RUN_ID --publish
```

If a question fails, `failures.json` in the folder for that run says why. It holds categories and timings, never questions or replies.

Publishing needs a decision on every answer. Failures count in the score, and only correct answers reach the site. The published record says whether an AI or a person did the checking, and the site takes its wording from that. Back up `data/comparisons`, because release checks compare the public answers with those private records.

### Final test

The 20 held-out questions are asked once, when the app is finished. That happened on 30 December 2026, and [`evals/final.json`](../evals/final.json) holds the result: 18 of 20 handled correctly. These rules were fixed before the run:

- A person checks every expected answer first, with four wrong ones mixed in. Any real ones they turn down are left out, and the result says how many. At least 15 must remain.
- The test starts only if the app's code, models and settings match the published recording.
- Each question is asked once. A question that fails counts as wrong, and the reason is saved.
- Two failures in a row end the session, so an outage can't use up the questions that are left.
- A person checks every answer, with four wrong ones mixed in.
- The result is published whatever it shows. Only counts leave the private folder.

The questions live in `../sourcebound-private/heldout.json`, outside this repository. Work through the steps in order. Each one refuses to run until the step before it is done.

```powershell
uv run --locked --all-extras python -m evals.final --labels
uv run --locked --all-extras python -m evals.final --import-labels FILE --reviewer YOUR_HANDLE
uv run --locked --all-extras python -m scripts.live_session --final
uv run --locked --all-extras python -m evals.final --import-answers FILE --reviewer YOUR_HANDLE
uv run --locked --all-extras python -m evals.final --publish
```

The first command writes a page for checking the expected answers, and the third writes one for checking the app's answers. Both stay in the private folder. Run `python -m evals.final` without options to see how far the test has got. It never prints a question.

Two private files record the help a reviewer gets:

- `plain-words.json` puts each question (`questions`, by ID) and each docs text in everyday language, for someone who doesn't know FastAPI. The texts are listed by their exact words, under `quotes` for the expected answers and `cited` for the app's answers. For this test, Claude wrote all of them from the questions and the page text alone.
- `pointed-out.json` lists the planted wrong answers the reviewer was told about while checking the expected answers. The public result says how many. For this test, the reviewer found two of the four alone, and Claude pointed out the other two.

### Offline workflow comparison

This comparison uses text matching in place of Gemini. It shows how the steps behave, not how good the answers are. Run `uv run --locked --offline --all-extras python -m scripts.quality_run` to repeat it in a temporary database.

| Variant | Answered | Abstained | Second searches | Median time to finish |
| --- | ---: | ---: | ---: | ---: |
| A. Hybrid search | 40 | 0 | 0 | 19.085 ms |
| B. Hybrid search and grading | 11 | 29 | 0 | 19.382 ms |
| C. B plus one corrective search | 11 | 29 | 29 | 35.166 ms |

The 29 second searches changed no outputs, rescued none of the 19 questions that B wrongly refused and added a median of 15.006 ms per case. Corrective search stays off. These figures come from the [bundled report](../apps/web/public/benchmarks/development.json), which uses an offline extractive generator. They do not predict provider quality or cost.

To rerun the five-case pilot, publish the fixture index and set the restricted API login as described above.

```powershell
uv run --locked --all-extras python -m evals.compare pilot
uv run --locked --all-extras python -m evals.compare validate
```

The pilot writes checkpoints, an audit worksheet and a report under `data/comparisons/`. The validation command checks the bundled report and needs no database. See [Phase 4](history/phase-4.md) for the full comparison and the decision rule, and [Launch 7](history/launch-7.md) for auditing its outputs.

## Tests and CI

```powershell
uv run --locked --all-extras ruff check .
uv run --locked --all-extras ruff format --check .
uv run --locked --all-extras pytest -q
npm --prefix apps/web ci
npm --prefix apps/web run typecheck
npm --prefix apps/web test
```

Database tests are skipped unless their variables are set. SDK tests use mocked responses. [Phase 5](history/phase-5.md#browser-verification) covers the Playwright suite.

The [checks workflow](../.github/workflows/checks.yml) runs on pull requests and on pushes to `main` and `feat/**`. It also checks database grants, API schema drift, a simulated pilot container and both site builds. The [refresh workflow](../.github/workflows/refresh.yml) is manual and rebuilds the frozen inputs for review. Neither uses provider credentials.

## Release and live access

With Docker, uv, Python 3.12 and Node 24, assembly creates a static site and release record under `data/releases/` and a local API image. It deploys nothing. Use the directory it prints for both checks.

```powershell
npm --prefix apps/web ci
uv run --locked --all-extras python -m scripts.release assemble
$archive = 'data/releases/<printed-directory-name>'
uv run --locked --all-extras python -m scripts.release verify $archive
uv run --locked --all-extras python -m scripts.rehearse --restore $archive
```

- [Phase 6](history/phase-6.md) covers release contents, the recorded walkthrough, [rollback](history/phase-6.md#restore-a-compatible-release) and the checks required on a real host.
- [Launch 2](history/launch-2.md) covers private live access, provider eligibility and the separate pilot build.
- [Launch 3](history/launch-3.md) covers individual invitations, allowances, ratings and the private report.
- [Launch 4](history/launch-4.md) covers scoped checks, tester assignments and the operator dashboard.
- [Launch 5](history/launch-5.md) covers timeout handling, checking a balance, human review and the rollout criteria.
- [Launch 6](history/launch-6.md) covers paired deployment checks, the reviewed retrieval baseline and pilot metrics.
- [Launch 7](history/launch-7.md) covers offline answer audits, aggregate publication and live validation safeguards.
- [Launch 7.1](history/launch-7-1.md) explains how the beta checks evidence and how to diagnose grading failures offline.

Keep provider keys, database credentials and access codes out of Git, URLs and frontend builds.
