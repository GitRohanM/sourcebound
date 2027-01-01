# Run Sourcebound yourself

This page covers running the project on your own computer. The other pages cover [how it was tested](evaluation.md), [the private live version](private-version.md) and [how it was built](history.md).

Commands use PowerShell and start from the repository root.

| I want to | I need |
| --- | --- |
| [Open the demo site](#open-the-demo-site) | Node 24 |
| [Check the search](#check-the-search) | uv, Docker |
| [Run the whole app](#run-the-whole-app) | Git, uv, Docker, Node 24 |

## Open the demo site

The demo replays recorded answers, so it needs no database, API or keys.

```powershell
Set-Location apps/web
npm ci
npm run build
npm run preview
```

Open <http://127.0.0.1:4173>, choose **Try the demo** and open a citation. Then pick a question under **Declined**.

## Check the search

The repository includes the saved pages and their vectors. The database ranks them again on every run.

```powershell
uv sync --locked --all-extras
docker compose up -d --wait postgres
$env:SOURCEBOUND_TEST_DATABASE_URL = 'postgresql://postgres:postgres@127.0.0.1:55432/sourcebound'
uv run --locked --all-extras pytest -q
uv run --locked --all-extras python -m evals run
```

The last command makes 120 searches and 16 exact-text checks. Any result from a page outside the selection fails the run.

### Watch a leak get caught

The first command removes the page filter from the search on purpose, inside a transaction that is rolled back. It should fail with `ScopeLeak: Scope or revision leak in D31`. The second should pass. CI requires both.

```powershell
uv run --locked --all-extras python -m evals scope-control
uv run --locked --all-extras python -m evals run
```

## Run the whole app

### 1. Build the index

This downloads the pinned FastAPI source, builds its pages and publishes them to a local database. The default encoder works offline, so you don't need an account.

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
| `render` | Builds the English pages under `data/pinned/` and checks them against known quotes. |
| `estimate` | Counts batches, tokens and storage without calling a provider. |
| `pilot` | Imports and tests four pages, or all 20 with `--full`. Only `--publish` switches the active index. |
| `search` | Searches the active index. `--revision HASH` rejects an outdated selection, and `--lexical-only` skips the vectors. |

The sample password is for local use only, so keep the database on loopback. `docker compose stop postgres` stops it and keeps the data.

Compose applies the migrations only when it first creates the volume. If yours is older, apply each missing file from `supabase/migrations/` in order.

```powershell
Get-Content -Raw supabase/migrations/FILE_NAME.sql |
  docker compose exec -T postgres psql -U postgres -d sourcebound -v ON_ERROR_STOP=1 -1
```

### 2. Create a login for the API

The API gets its own login. It can search and count usage, but it can't change the pages. Open `psql`:

```powershell
docker compose exec postgres psql -U postgres -d sourcebound
```

Then create the login and choose a password.

```sql
CREATE ROLE sourcebound_local LOGIN IN ROLE sourcebound_api;
\password sourcebound_local
\q
```

### 3. Start the API

```powershell
$credential = Get-Credential -UserName sourcebound_local -Message "Local API database login"
$password = [Uri]::EscapeDataString($credential.GetNetworkCredential().Password)
$env:SOURCEBOUND_API_DATABASE_URL = "postgresql://sourcebound_local:$password@127.0.0.1:55432/sourcebound"
uv run --locked --all-extras python -m apps.api
```

It listens on port 8000. Without a Gemini key, it answers only the built-in example questions. Any other question returns excerpts and a grader error.

### 4. Connect the site

In another terminal:

```powershell
Set-Location apps/web
npm ci
$env:NEXT_PUBLIC_API_ORIGIN = 'http://127.0.0.1:8000'
npm run dev
```

Open [the chat page](http://127.0.0.1:3000/chat/), choose **Live**, then **Use example question**.

1. Keep both pages selected and ask. The answer cites `EventSourceResponse` and `RequestValidationError` from separate pages.
2. Remove **Handling Errors** and ask again. The assistant names the missing evidence and declines.
3. Open the citations in the first answer. They still show the original passages.

`npm run check:stream` sends the same two requests from the terminal. Set `SOURCEBOUND_API_CORRECTIVE` to `true` before you start the API, so the check covers the second search too. The [saved traces](../fixtures/scope-traces.json) show both outcomes and a simulated failure.

## API

| Route | Purpose |
| --- | --- |
| `GET /health` | Shows that the process is running |
| `GET /ready` | Checks the database and the published index |
| `GET /api/v1/documents` | Lists the pages and the current revision |
| `POST /api/v1/query/stream` | Answers a question as a stream of events |
| `GET /api/v1/allowance` | Shows how much of an access code is left, in the private version |
| `POST /api/v1/feedback` | Saves a rating, in the private version |

A question must include the revision it expects, and an outdated one returns 409. Unknown page IDs return 422. Leaving out the page list selects every page, and an empty list selects none. Each worker accepts three questions at a time and 60 a minute, with 20 per visitor by default.

The answer arrives as JSON events. The [OpenAPI schema](../apps/api/openapi.json) defines their types.

| Event | Contents |
| --- | --- |
| `status` | The current step |
| `retrieval` | The passages found, with their saved text and source |
| `claim` | One statement and its citations. Offsets count characters in the saved passage |
| `done` | The end of an answer, a refusal or a request for clarification |
| `error` | A failure. The browser never sends the question again by itself |

With `?examples=true`, a question that asks for an example also gets code in `done`. The server copies one complete Python block from a cited passage, and the browser checks that it matches. Gemini neither picks nor writes it. If the cited passages have no complete block, the message says so.

## Configuration

Nothing loads an environment file, so set variables in your shell. [.env.example](../.env.example) lists the common ones.

| Variable | Used by |
| --- | --- |
| `SOURCEBOUND_DATABASE_URL` | The importer, which can change the pages |
| `SOURCEBOUND_TEST_DATABASE_URL` | Database tests, which roll back their changes |
| `SOURCEBOUND_EMPTY_DATABASE_URL` | The HTTP test, which writes to a fresh disposable database |
| `SOURCEBOUND_API_*` | The API: its login, allowed origins, access, providers and budgets |
| `SOURCEBOUND_BETA_ADMIN_URL` | Commands for managing access codes |
| `GEMINI_API_KEY` | The importer, with a Gemini encoder |
| `NEXT_PUBLIC_API_ORIGIN` | The site build. This value is public. Leave it empty for the demo site |

Gemini is off by default. The server refuses to start with it unless access is private, a key is set and the daily limits are above zero.

Keep provider keys, database passwords and access codes out of Git, URLs and site builds.

## Tests and CI

```powershell
uv run --locked --all-extras ruff check .
uv run --locked --all-extras ruff format --check .
uv run --locked --all-extras pytest -q
npm --prefix apps/web ci
npm --prefix apps/web run typecheck
npm --prefix apps/web test
```

Database tests are skipped unless their variables are set. Provider tests use simulated replies.

The browser tests run in `apps/web`. They answer the API's requests themselves, so nothing leaves your computer.

```powershell
node node_modules/@playwright/test/cli.js install chromium --only-shell
$env:NEXT_PUBLIC_API_ORIGIN = 'http://127.0.0.1:8198'
npm run build
npm run test:e2e
```

To test the demo build instead, clear that variable, set `SOURCEBOUND_E2E_REPLAY` to `1`, then build and test again. Set `SOURCEBOUND_SCREENSHOTS` to `1` to save pictures under `test-results/`.

The [checks workflow](../.github/workflows/checks.yml) runs on pull requests and on pushes to `main` and `feat/**`. It also checks database permissions, API schema changes, a simulated live container, both site builds and a public build from only the files that Vercel keeps. Its optional [database release job](database-releases.md) runs only on `main` after both tests pass. The [refresh workflow](../.github/workflows/refresh.yml) is started by hand and rebuilds the saved pages for review. Neither uses provider keys.

After changing the API, update both schema files:

```powershell
uv run --locked --all-extras python -m apps.api.export
npm --prefix apps/web run generate:api
```

## Build a release

This creates the demo site, a release record and a local API image. It deploys nothing. Use the folder it prints for the other two commands.

```powershell
uv run --locked --all-extras python -m scripts.release assemble
$archive = 'data/releases/PRINTED_FOLDER'
uv run --locked --all-extras python -m scripts.release verify $archive
uv run --locked --all-extras python -m scripts.rehearse --restore $archive
```

`verify` checks that the site, image, settings and published answers still belong together. `rehearse` starts temporary containers, tries an incompatible index, then restores the right one. Run it without options to test the packaged API alone.

Vercel automatically publishes the [public demo](https://sourcebound-theta.vercel.app) when a commit lands on `main`. The [deployment configuration](../vercel.json) disables builds for other branches and clears `NEXT_PUBLIC_API_ORIGIN` so the public site only replays recorded answers.

The [private version](private-version.md#release-a-new-version) follows `main` in a separate Vercel project. It builds from [apps/web](../apps/web/vercel.json) and stays behind Vercel Authentication. Manual exports still disable Git deployments.
