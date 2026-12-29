# The static site and live chat

The Next.js export starts in replay mode. Its fonts, starter example, evidence, page list and development report ship with the site. No backend or provider credentials are needed to explore it. The source browser and chat each require a reader to select live mode before requesting API data.

## Local preview

Run the following in PowerShell with Node 24. Use a fresh shell with `NEXT_PUBLIC_API_ORIGIN` unset for the replay-only build.

```powershell
Set-Location apps/web
npm ci
npm run build
npm run preview
```

Open [the local site](http://127.0.0.1:4173/). Stop the preview with Ctrl+C before running Playwright. Serve the entire `out/` directory with directory index support. Next.js navigation uses static text files in addition to HTML. The postbuild script copies nested Windows route payloads to the flat filenames requested by the router. Keep the original files too.

| Route | Check |
| --- | --- |
| `/` | Toggle between both pages and streaming only. Inspect a numbered citation. |
| `/chat/` | Uncheck Handling Errors and replay the question. The new turn should decline it. The first turn keeps both original citations. |
| `/sources/` | Find “SSE with POST” by heading in the bundled 20-page manifest. A different live revision hides the local headings. |
| `/benchmarks/` | Compare latency and counts by method. Missing, stale or invalid reports produce an empty state. Unmeasured results are shown as dashes. |
| `/architecture/` | Select Streaming only and follow the retry. It remains within the streaming page. |
| `/about/` | Read the limitations and reproduce the offline comparison. |

## Evidence and provenance

The two recordings in [walkthrough.json](../../fixtures/walkthrough.json) come from public starter inputs, outside the 60-case evaluation. The deterministic fixture grader recognizes the starter question. This walkthrough opts into one corrective search. The API default remains off. The two scopes cite the saved FastAPI text or identify the missing validation evidence. No human quality score or live model result is implied.

The PostgreSQL walkthrough test compares both full event sequences against the API response, replacing only random request IDs. A separate test reconstructs [manifest.json](../../fixtures/manifest.json) from the frozen FastAPI articles. To intentionally refresh these files, set `SOURCEBOUND_RECORD_WALKTHROUGH=1` for the run of `tests/test_api_postgres.py` against a **fresh, disposable, migrated** database with `SOURCEBOUND_EMPTY_DATABASE_URL` set. Inspect the diff and rerun without the recording flag. The pinned FastAPI content is covered by the [FastAPI license](../../fixtures/FASTAPI-LICENSE).

[Phase 4](phase-4.md#human-audit-and-publication) controls release of reviewed development examples. Only that release command should populate `apps/web/public/replays/`. The site checks bundle identity, page scope, revision, event order, terminal state and exact spans at build time. Approved bundles become additional replay choices in chat. Keep all raw runs, private worksheets and sealed questions outside the export.

Local measurements come from `public/benchmarks/development.json`. A matching optional `final.json` supplies held-out aggregates. The optional `evals/baseline.json` supplies retrieval quality after human review. Only aggregate method scores enter the rendered baseline. Run `uv run --locked --all-extras python -m evals.compare validate` at the repository root before building.

## Optional API connection

Start the [local API](phase-3.md#local-setup) with its restricted database login and provider flags off. In a separate terminal in `apps/web`, set the public origin before starting Next.js.

```powershell
$env:NEXT_PUBLIC_API_ORIGIN = "http://127.0.0.1:8000"
npm run dev
```

Open [chat](http://127.0.0.1:3000/chat/), choose Live and use the example question. The API's default origin list allows the development server on port 3000. A static preview on port 4173 requires that exact origin in `SOURCEBOUND_API_ORIGINS`. The web origin setting accepts HTTPS or loopback HTTP, without a path or trailing slash. It is public and embedded at build time. Never put a key or database connection string there.

The browser requests readiness and documents before enabling Ask. A live connection can still use the fixture model. Each turn labels the provider mode and keeps its original scope. The request sends up to four compatible prior questions. Cancel, stale revision, quota failure and interrupted streams never resubmit a question. Leaving live mode cancels the current request. The browser does not persist chats to storage.

## Browser verification

Run in `apps/web`. The loopback URL below is a test target. Playwright intercepts its responses. No external model or database is needed.

```powershell
npm run generate:api
npm run typecheck
npm test
node node_modules/@playwright/test/cli.js install chromium --only-shell
$env:NEXT_PUBLIC_API_ORIGIN = "http://127.0.0.1:8198"
npm run build
npm run test:e2e
```

The Chromium projects use desktop and emulated phone viewports with reduced motion. They cover direct navigation with external traffic blocked, links between routes, exact citation highlights, keyboard focus return, both scopes, stale reports, cancellation, interrupted streams, HTTP errors and restricted Markdown. Set `SOURCEBOUND_SCREENSHOTS=1` to capture local images under the ignored `test-results/` directory.

For an additional browser test against the real local service, start the Phase 3 fixture API on port 8198 with the 20-page index, `SOURCEBOUND_API_CORRECTIVE=true`, provider access disabled and `SOURCEBOUND_API_ORIGINS=["http://127.0.0.1:4173"]`. Set `SOURCEBOUND_E2E_LOCAL=1` in the web terminal and run `npm run test:e2e -- --grep "real fixture API"`. This exercises CORS, PostgreSQL search and the SSE response without intercepting requests. Rebuild without the test origin for a standalone replay site.
