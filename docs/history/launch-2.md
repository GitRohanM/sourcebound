# Launch 2 — Private live assistant

For individual codes, feedback and a private usage report, follow the [Launch 3 guide](launch-3.md). The shared-code instructions below apply when beta mode is off.

Launch 1 stays in replay mode. This branch adds a separate browser build and an invitation-only API for testing real questions. There is no public live deployment. A shared invitation is appropriate only for a small group of verified testers. It cannot establish age, location or identity. Distribute it privately and rotate it on the server to revoke access.

## Verify locally without provider access

Use Node 24, Docker and uv. From the repository root, run the following in PowerShell.

```powershell
uv sync --locked --all-extras
npm --prefix apps/web ci
node apps/web/node_modules/@playwright/test/cli.js install chromium --only-shell
uv run --locked --all-extras pytest -q tests/test_pilot.py
docker build --build-arg SOURCEBOUND_INSTALL_LIVE=1 -t sourcebound-api:pilot .
uv run --locked --all-extras python -m scripts.rehearse --pilot
uv run --locked --all-extras python -m scripts.pilot build --api-origin http://127.0.0.1:8198
$env:SOURCEBOUND_RECORD_BUILD = '1'
npm --prefix apps/web run test:e2e
Remove-Item Env:SOURCEBOUND_RECORD_BUILD
```

The container drill creates a disposable pgvector database. It verifies readiness changes when the index switches, authenticates a request, then denies the first reservation with a one-token cap. It uses simulated vectors and a dummy credential. Browser tests intercept the loopback API. Adapter tests simulate provider responses, check exact quote offsets and reject absent or ambiguous evidence. These checks exercise the implementation without measuring model quality.

## Prepare a real pilot

1. Verify the intended audience, permitted regions, data use, model access and actual free quotas for the project. Review [Gemini API terms](https://ai.google.dev/gemini-api/terms), [limits](https://ai.google.dev/gemini-api/docs/rate-limits) and [available models](https://ai.google.dev/gemini-api/docs/models). Keep the public site in replay mode. Exclude sensitive questions. Leave Groq off unless separately approved for this audience and budget.
2. Use a dedicated database with the [migrations and restricted API login](phase-3.md#local-setup). Run the [grant checks](../../supabase/tests/release.sql) as administrator after indexing. Keep administrator credentials in the import process only.
3. Follow the [ingestion qualification procedure](phase-1.md). Render the pinned pages, estimate the full corpus, compare eligible encoders on the smoke pages, then publish the selected full index only after qualification. The import process reads `GEMINI_API_KEY` and `SOURCEBOUND_DATABASE_URL`. Set an explicit per-model `--live-max-calls` within the remaining quota. The import budget is separate from the API reservation counter. Do not publish experimental indexes into the replay environment.
4. Supply the server settings below through the host's secret manager or a private shell. For local use, start `uv run --locked --all-extras python -m apps.api`. For a container, use the opt-in image built above. The default image omits the SDKs and the existing Render blueprint keeps provider access disabled.

| Server setting | Value |
| --- | --- |
| `SOURCEBOUND_API_PUBLIC` | `false` for the private pilot. Public fixture mode refuses provider access. |
| `SOURCEBOUND_API_ORIGINS` | JSON array of exact frontend origins, e.g. `["http://127.0.0.1:4173"]` locally. Use HTTPS for hosted testers. |
| `SOURCEBOUND_API_DATABASE_URL` | Restricted login with membership in `sourcebound_api` |
| `SOURCEBOUND_API_LIVE_ENCODER` | `gemini-embedding-2` or `gemini-embedding-001`, matching the published index |
| `SOURCEBOUND_API_GEMINI_KEY` | Private server credential |
| `SOURCEBOUND_API_GEMINI_FREE_VERIFIED` | Set to `true` only after verifying eligibility and available quota. |
| `SOURCEBOUND_API_DAILY_CALLS`, `SOURCEBOUND_API_DAILY_TOKENS` | Positive daily limits derived from the verified budget after allowing for ingestion and testing |
| `SOURCEBOUND_API_PILOT_TOKEN` | Independent random access code. Generate 32 random bytes in a password manager and encode them as a URL-safe string. Never use a provider key. |
| `SOURCEBOUND_API_CORRECTIVE`, `SOURCEBOUND_API_GROQ_FREE_VERIFIED` | Leave both `false` for the initial pilot. Optional fallback also requires `SOURCEBOUND_API_GROQ_KEY`. |

In a **separate frontend shell** with no database or model credentials, check readiness and start the local pilot. Replace both origins for a hosted environment.

```powershell
$api = 'http://127.0.0.1:8000'
$web = 'http://127.0.0.1:4173'
uv run --locked --all-extras python -m scripts.pilot probe --api-origin $api --web-origin $web
uv run --locked --all-extras python -m scripts.pilot build --api-origin $api
node apps/web/node_modules/serve/build/main.js apps/web/dist -l tcp://127.0.0.1:4173 --no-clipboard
```

The probe sends only GET and OPTIONS. It checks pilot mode, the pinned index, page counts, allowed origin and browser authorization headers. It cannot verify that a provider will accept the next call. The build writes a separate package to `data/pilots/` with a connection policy limited to the site and the specified API origin. It leaves `apps/web/out` and the repository's replay-only Vercel settings intact. For remote testing, use a separate access-controlled site and an HTTPS API. Never put tokens in URLs, client environment variables, screenshots, traces or build directories.

## Test before expanding access

Open Chat, choose Live and enter the pilot code. The browser sends the code only in the question request's Authorization header. It clears the field on rejection or switching to Replay. Readiness allows 75 seconds for [Render Free startup](https://render.com/docs/free). A question is submitted once, even if the connection drops.

Check both citations, remove Handling Errors and repeat the question. Verify the refusal and earlier citations. Try an unfamiliar question, cancellation, stale selection and an exhausted budget. Review sanitized server timings and usage. Verify the stream through the actual proxy before inviting others.

Follow [the comparison protocol](phase-4.md) using the same encoder and revision as the pilot. The frozen development questions stay tied to the same source pages. Semantic indexes have distinct revision IDs because their encoders and embedding inputs differ. A run fails on a mismatched index. Missing usage stays unknown. Do not treat reserved tokens as measured usage. Keep the 20 held-out cases sealed until the approved development run is frozen.

To stop the pilot, disable the private service or revoke its code and stop sharing its build. The independent [replay release](phase-6.md) requires no provider access.
