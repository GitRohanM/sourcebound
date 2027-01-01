# The private live version

The public site only replays saved answers. A separate private version answers new questions with Gemini. It is for a few invited testers, each with their own access code. The public site never contacts it.

| Part | Runs on | Protection |
| --- | --- | --- |
| Site | A Vercel preview | Asks visitors to sign in |
| API | Render, from the [Dockerfile](../Dockerfile) | Needs an access code and accepts only the listed origins |
| Database | Supabase | The tables stay out of the public Data API, and the API's login can't change the pages |

## Keep it free

- Each code gets 3 Gemini calls and 37,500 reserved tokens a day. Everyone together gets 12 calls and 150,000. The day resets at 00:00 UTC.
- One answer can take 3 calls, so four answers can use up the whole day. Failed calls count too.
- A question starts only if the balance covers a full answer: 3 calls, or 2 when the search for an example question is still saved. A follow-up needs 4, so the app asks for a complete question instead. Neither uses a call.
- A question sets its calls and tokens aside before it starts, so two people asking at the same moment can't leave each other half finished. What it doesn't use goes back when it ends. If the API crashes, the rest comes back within 90 seconds.
- Keep billing off at Google, Render, Supabase and Vercel. These limits can't stop a hosting bill by themselves. If you aren't sure that something is free, pause the service. The demo site keeps working.
- Tracing, the second provider and the second search stay off. The API refuses to start this version with higher limits, or with either of the last two on.

## Set it up

1. **Database.** Use a project of its own and apply `supabase/migrations/` in order. Give the API [its own login](running.md#2-create-a-login-for-the-api). After importing the pages, run [the permission checks](../supabase/tests/release.sql) as the owner.
2. **Index.** Check your free Gemini limits first. Then set `GEMINI_API_KEY` and `SOURCEBOUND_DATABASE_URL` in a private shell. The import needs up to 33 calls.

   ```powershell
   uv run --locked --all-extras python -m ingestion render
   uv run --locked --all-extras python -m ingestion pilot --full --publish --encoder gemini-embedding-2 --live-max-calls 33
   ```

3. **API.** Build the image with `--build-arg SOURCEBOUND_INSTALL_LIVE=1`, because the default one leaves out the Gemini package. [render.yaml](../render.yaml) creates the service with Gemini off, so nothing goes live by accident. Store these settings with the host, never in the repository.

   ```dotenv
   SOURCEBOUND_API_BETA=true
   SOURCEBOUND_API_PUBLIC=false
   SOURCEBOUND_API_ORIGINS=["https://YOUR-PREVIEW-HOST"]
   SOURCEBOUND_API_DATABASE_URL=
   SOURCEBOUND_API_GEMINI_KEY=
   SOURCEBOUND_API_GEMINI_FREE_VERIFIED=true
   SOURCEBOUND_API_DAILY_CALLS=12
   SOURCEBOUND_API_DAILY_TOKENS=150000
   SOURCEBOUND_API_VISITOR_REQUESTS=3
   SOURCEBOUND_API_TIMEOUT=45
   ```

4. **Site.** Connect a separate Vercel project to the same repository. Choose `apps/web` as the root, include files outside it for the shared fixtures, and use the Other framework preset. Keep Vercel Authentication on. Standard Protection on Hobby leaves production domains public.

   - Reserve an existing, unused branch such as `vercel/pilot-no-production` as the project's production branch. Keep that branch in GitHub. The [private build](../apps/web/vercel.json) only accepts a preview from `main`.
   - Enable system environment variables and set `NEXT_PUBLIC_API_ORIGIN` to the exact HTTPS API origin for previews of `main` only. This value is public in the browser. Keep the keys and invitation codes off Vercel.
   - Set the ignored build step to `[ "$VERCEL_ENV:$VERCEL_GIT_COMMIT_REF" != "preview:main" ]`. Disable skipping unaffected projects so shared fixture changes deploy.
   - On this project, set response headers for all paths. Use `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, and `Content-Security-Policy: connect-src 'self' https://YOUR-API-HOST; frame-ancestors 'none'; object-src 'none'; base-uri 'self'`. Replace the placeholder with the API host.
   - Verify the stable Git branch URL requires sign-in before allowing that exact origin on Render. Share this URL with testers so they get future releases. Avoid wildcards and individual commit URLs.

   For a manual fallback, build a standalone export and deploy it to a protected preview. Its generated configuration disables Git builds.

   ```powershell
   uv run --locked --all-extras python -m scripts.pilot build --api-origin https://YOUR-API-HOST
   ```

To rehearse all this without a provider, run `python -m scripts.rehearse --pilot`. It uses temporary containers and simulated vectors.

## Check a deployment

```powershell
$api = 'https://YOUR-API-HOST'
$web = 'https://YOUR-PREVIEW-HOST'
uv run --locked --all-extras python -m scripts.validate_beta --api-origin $api --web-origin $web --check-allowance
```

This sends no question. It checks the index, the page list and browser access, and that missing codes and unknown origins are refused. Also open the preview in a private window and make sure it asks you to sign in.

Then test one real question. Type the code at the hidden prompt, and never put it in a command, file or URL.

```powershell
uv run --locked --all-extras python -m scripts.validate_beta --api-origin $api --web-origin $web --release-commit FULL_COMMIT --live both --inspect
```

| Option | What should happen |
| --- | --- |
| `--live both` | The answer names `EventSourceResponse` and `RequestValidationError`, each cited from its own page |
| `--live streaming` | The assistant declines, because the second page is not selected |

Each run sends one question, needs a full daily allowance and never retries. It checks every quote and the order of events. Someone still has to read whether the evidence supports the answer. After both runs, use `--summary` in place of `--live` to compare the saved results offline. The records in `data/beta/checks/` contain no questions, answers or codes.

## Invite testers

Set `SOURCEBOUND_BETA_ADMIN_URL` in a private shell. It must never reach the API, Git or a site build.

```powershell
uv run --locked --all-extras python -m scripts.beta issue tester-01
uv run --locked --all-extras python -m scripts.beta cohort wave-a --size 2
uv run --locked --all-extras python -m scripts.beta revoke tester-01
```

- Use labels that don't identify anyone. A code is shown once, and only its fingerprint is stored. It expires after seven days.
- Send the code and the preview link separately. The code opens the API, and the preview has its own sign-in.
- Invite only adults you know. Tell them that Google may review what they type to improve its models, so nothing personal or confidential belongs there.

Testers choose **Live**, enter their code and ask. They can check their allowance and rate each answer. If writing times out after the evidence check, they see the quotes that were found. If they ask for an example, the docs' own code appears under the answer. The browser never sends a question again by itself.

## Read the report

```powershell
uv run --locked --all-extras python -m scripts.beta dashboard --cohort wave-a
```

This writes a private page under `data/beta/` with totals for the last seven days: finished answers, response times, failures and ratings. It contains no questions, answers or codes. The goals are at least 90% finished, a median of 30 seconds or less, and 80% of ratings helpful.

Pause the service if an answer uses a page that wasn't selected, or a citation turns out to be made up. Add a test for it before you continue.

## Find out why an answer failed

Before writing, the app checks the evidence:

1. The server numbers the lines of the passages it found. If the question asks several things, such as "which … and how …", it numbers those too. Commas make no difference.
2. Gemini names each part of the question and picks the lines that support it. It has to cover every numbered request, and it never copies the text.
3. The server fixes small slips, such as different capitals or a repeated line number. It rejects anything it can't match with certainty, including a part whose line numbers are all wrong.
4. If any part has no support, the app declines and names it.

When this step fails, the log says why. Save the JSON log lines, one per line, and summarize them:

```powershell
uv run --locked --offline --all-extras python -m scripts.stage_report data/beta/workflow.jsonl
```

| `grade_failure` | Meaning |
| --- | --- |
| `empty_response`, `output_limit`, `incomplete_response` | Gemini returned nothing, reached its limit or stopped early |
| `invalid_json`, `invalid_schema` | The reply didn't have the expected structure |
| `invalid_topic`, `duplicate_topic`, `omitted_topic` | The parts didn't match the wording of the question, or one was left out |
| `invalid_reference`, `invalid_evidence` | None of the lines given for a part exist, or they aren't on the selected pages |
| `missing_quote`, `ambiguous_quote` | A quote wasn't found exactly once. This version uses line numbers, so it shouldn't report these |
| `provider_error` | The request to Gemini failed. `provider_failures` says how |
| `unexpected` | Something else. Reproduce it with simulated replies |

`grade_repairs` counts the small slips that were fixed. Logs never contain questions, answers or error messages.

| `provider_failures` | Meaning |
| --- | --- |
| `throttled` | Gemini answered 429: its rate or daily limit |
| `timeout` | No reply in time |
| `transport` | The connection failed |
| `temporary` | Gemini answered 502, 503 or 504 and asked to try later |
| `rejected` | Gemini refused the request, for example because of a key or permission |
| `unknown` | Anything else, including a plain 500 |

### One second try, off by default

`SOURCEBOUND_API_GRADE_RETRY=true` lets the app check the evidence once more after a `temporary` failure. Every other failure still stops at once. It also needs two calls left, enough tokens and about 41 seconds, so in practice it only helps when the search for an example question was already saved. Turn it on only after the logs show temporary failures that a second try would fix, and keep it off while you run the release checks. The failed call still counts.

## Release a new version

Merging into `main` starts a protected Vercel preview and a separate public replay build. Render waits for the GitHub checks. After [one-time database enrollment](database-releases.md), the last check can apply safe schema additions and publish a reviewed semantic snapshot. Keep the new site compatible with the previous API while the builds finish.

1. **Note what runs now.** Copy the commit, API address and preview address from Render and Vercel. Check that both still have the old version to go back to, that every plan is still free and that billing is off.

   ```powershell
   $api = 'https://YOUR-API-HOST'
   uv run --locked --offline --all-extras python -m scripts.pilot note --commit OLD_COMMIT --api-origin $api --web-origin https://OLD-PREVIEW-HOST
   ```

2. **Check the proposed release** before merging. Wait for the [checks](running.md#tests-and-ci) and review changes to the API, migrations and index.
3. **Note the candidate commit** using the same stable branch URL. This lists the migrations to apply and says whether the index changed. It stops if a migration that is already applied was edited.

   ```powershell
   uv run --locked --offline --all-extras python -m scripts.pilot note --commit NEW_COMMIT --api-origin $api --web-origin https://NEW-PREVIEW-HOST --previous OLD_NOTE
   ```

4. **Check the release mode.** In `apply` mode, let the release job handle eligible changes. Follow the [owner review procedure](database-releases.md#owner-review) for other SQL. Before enrollment, apply missing SQL in order, verify the grants and coordinate any index change manually.
5. **Merge and verify** that the private preview and Render both serve the merged commit. Check the branch URL in a private window for the sign-in prompt. Keep the same allowed origin, keys and limits, and keep `SOURCEBOUND_API_GRADE_RETRY` off.
6. **[Check it](#check-a-deployment)** without a question first. Each real question is a separate decision.

The notes stay in `data/releases/notes/`, which Git ignores. They hold addresses and fingerprints, never a key or code.

`/ready` answers 503 if the database is missing something the API needs, so an API that was deployed too early never looks healthy. The tests rehearse this upgrade and the way back: usage counts survive, and nobody can pass a daily limit while old and new overlap.

## Stop it or go back

To stop, revoke the codes or suspend the API. To go back to an earlier release, restore its API, preview and allowed origin together. The database migrations only add things, so they can stay.

The API and `20261231000000_beta_holds.sql` go together. Apply the migration first, then deploy the API, and let the old API finish its questions before anyone uses the new one. An older API doesn't look at what other questions have set aside. It still can't go over the daily limits. To go back, wait 90 seconds after the last question and restore the earlier API. Used calls stay counted.
