# Phase 6 — Verify and release

**Local release candidate, replay only.** The site works without a database or provider key. Its starter example is a recorded fixture. No development answers have been approved for replay, and the held-out split remains sealed. No site, hosted database or API has been deployed as part of these checks.

## Build and inspect

Run these commands at the repository root with Git, Docker, uv, Python 3.12 and Node 24. The first run needs network access for locked dependencies, base images and Chromium. The release tools use the frozen corpus and do not need the private evaluation set.

```powershell
uv sync --locked --all-extras
npm --prefix apps/web ci
node apps/web/node_modules/@playwright/test/cli.js install chromium --only-shell
uv run --locked --all-extras python -m scripts.release assemble
$archive = 'data/releases/<printed-directory-name>'
uv run --locked --all-extras python -m scripts.release verify $archive
Get-Content "$archive/release.json"
```

Assembly clears the public API origin, validates the development report, exports all six routes and builds the Docker image. The archive contains the site, including the upstream license, and a JSON record. Keep the matching Docker image separately. The record identifies the local image by immutable image ID, which differs from a registry manifest digest. The directory suffix is a checksum of the record. These checks detect mismatches and accidental edits. They do not authenticate an untrusted archive.

The record includes the Git commit, dirty flag, deployment configuration and migration hashes, frontend contents, corpus, encoder, starter trace, reviews exported as replays and public report hashes. A dirty build is useful for local testing. Rebuild from the reviewed commit to obtain a clean release record. Only the static site belongs on the public host. Keep records, private inputs, database credentials, provider keys and checkouts out of the web root.

The [source revision](https://github.com/fastapi/fastapi/tree/a2041abbd9a840b67d3e0567852ac548303bbdde) produced 20 documents and 249 passages with `fixture-words-v3`. The indexed revision is `fca1054841dc7464c4d88f7dc16b1f2dc79081a3bff995855f61ddad54416e36`. Follow the [pinned import](../running.md#run-the-local-pilot) to rebuild it. The [failed D31 check](../running.md#reproduce-the-rejected-page-filter) demonstrates why the SQL page predicate must be applied before ranking.

## Verify the visitor experience

```powershell
$env:SOURCEBOUND_E2E_REPLAY = '1'
npm --prefix apps/web run test:e2e
Remove-Item Env:SOURCEBOUND_E2E_REPLAY
uv run --locked --all-extras python -m scripts.rehearse
```

The replay suite serves the export on loopback port 4177 in fresh desktop and phone contexts. It checks navigation, the two source quotes, the refusal, a mismatched report and API unavailability. The Live tab explains the disabled state. No question form or API request is available. [Phase 5](phase-5.md) covers stream interruption, error handling and the separate build with an intercepted API.

The rehearsal starts disposable pgvector and API containers. It ignores external database settings, applies migrations, publishes the frozen corpus and gives the API its own restricted login. It uses a read-only container filesystem, drops Linux capabilities and exercises the optional corrective step to compare both streams with the saved trace. It checks an invalid origin, disconnects a client after the first event, probes readiness and rejects a request carrying an obsolete revision. The logs must contain JSON summaries with zero provider calls and no starter text.

| Check | Local evidence | Boundary |
| --- | --- | --- |
| PostgreSQL storage | 10,573,491 database bytes, 2,457,600 bytes in the application schema including 573,440 bytes of indexes | Fresh local PostgreSQL 17, one full fixture revision |
| Startup | The final restore run took 7.75 seconds from launching the API container to the first successful readiness response. | One local observation with the image already present |
| Database access | Anonymous document deletion and direct search denied. Only the serving role can use the API functions among the tested visitor and serving roles. | Measure effective grants again on the hosted project |
| Stream | Both pages produced two cited claims. Removing Handling Errors led to a refusal. A stale revision returned HTTP 409. | Local container network only |
| Provider quota | An unavailable budget stops the SDK call in the Python tests. The public image excludes both SDKs. | No live quotas, latency, cost or provider quality measured |

Run the [database-backed suite](../running.md#check-retrieval-without-a-provider) for the quota, disconnect and scope assertions. The [comparison procedure](phase-4.md#reproduce-the-development-comparison) uses a five-case pilot followed by 40 development cases.

| Offline comparison | Corrective searches | Outputs changed by retry | Median paired delay over all 40 cases |
| --- | ---: | ---: | ---: |
| [Bundled report](../../apps/web/public/benchmarks/development.json) | 29 | 0 | 15.006 ms |
| Local Phase 6 rerun | 29 | 0 | 14.822 ms |

The rerun recorded zero service errors across the three workflows. Corrective search remains disabled. The timings measure a local fixture and vary by machine. No human-approved accuracy or coverage score is available. The [review process](phase-4.md) must approve each development label and answer before export. During assembly, each additional replay is rechecked against the corresponding local checkpoint and approval.

## Record the walkthrough

After assembly and the Chromium install, run the following with loopback port 4186 available.

```powershell
uv run --locked --all-extras python -m scripts.rehearse --record
```

The script builds an isolated frontend in `apps/web/dist` and records a captioned WebM under `data/walkthrough/`. It permits requests only to the local frontend and fixture API. This recording build exercises the API without changing the replay export. The capture shows the exact `X-Accel-Buffering` header, the POST stream response class, the validation exception, removal of the second page, the refusal and the comparison behind the retry decision. Browser startup and shutdown can add extra frames. Trim those frames when preparing a 90-second cut.

## Restore a compatible release

1. Retain the previous static archive, its trusted checksum, the API image, its source checkout and the indexed revision. Save the local image before pruning Docker if you will need it on another machine.
2. Use the matching checkout and run `scripts.release verify` as above. The image, release configuration, migrations, starter, encoder, reviewed exports and reports must agree. Recreate any required local approval records from the private backup. Keep incompatible releases offline.
3. Run the command below. It starts the recorded image ID with retry off, switches a disposable database to a four-page revision, observes a stale request rejection and restores the original revision with a compare-and-set operation. It copies the static archive to a temporary directory, compares every file hash and rechecks the two claims.
4. For a hosted rollback, keep the frontend in replay mode. Restore the previous compatible database revision and API deployment, verify readiness and both scopes, then switch to the paired frontend deployment. Stop if the active revision changed unexpectedly. A new build from the same source can have different hashes. Save the host deployment IDs with the release record.

```powershell
uv run --locked --all-extras python -m scripts.rehearse --restore $archive
```

## Hosted verification still required

* **Frontend.** Confirm [Vercel Hobby eligibility](https://vercel.com/docs/plans/hobby) and the intended personal, non-commercial use. Use the repository root and Node 24. [vercel.json](../../vercel.json) exports `apps/web/out` with an empty API origin and same-origin connections. Automatic Git deployment is disabled. Check all six deployed routes, the license, both citations and the refusal in a signed-out browser with API traffic blocked.
* **Database.** Apply migrations to a dedicated project after reviewing existing objects. Keep `sourcebound` out of the Data API schemas. Use a separate login belonging only to `sourcebound_api` as described in [Phase 3](phase-3.md#local-setup). Run [the read-only grant and size checks](../../supabase/tests/release.sql) as administrator after indexing. Check the actual project settings, anonymous access and [Supabase database size](https://supabase.com/docs/guides/platform/database-size), including indexes and retained revisions.
* **API.** Confirm [Render Free limits and idle behavior](https://render.com/docs/free). The [Blueprint](../../render.yaml) uses manual deployments, [the service port](https://render.com/docs/web-services) and `/ready`. Supply a restricted database URL and an explicit origin array such as `["https://demo.example.org"]`. Public mode requires the allowed origin and starter text for every query and history entry. Origins do not authenticate callers. The container excludes ingestion, evaluation, provider clients and their credentials.
* **Traffic and telemetry.** One worker admits three concurrent queries, 60 starts per rolling minute overall and 20 per client address by default. A reverse proxy can cause shared limits. Trust only verified immediate proxy addresses through `SOURCEBOUND_TRUSTED_PROXIES`. Confirm forwarded addresses before relying on per-visitor limits. Inspect request IDs, revision, attempted models, timings, usage and terminal events. Keep access logging and tracing disabled. Check host-side logs for raw input and secrets.
* **Stream.** On an authorized staging origin, measure elapsed time from idle to readiness and to first and final streamed events. Confirm SSE arrives incrementally through the proxy, cancellation releases capacity, mismatched origins fail and stale requests return 409. Repeat the signed-out check with the service stopped and the quota service unavailable. Leave public live access off until these checks are recorded.
* **Providers.** Confirm actual model availability, quotas, project usage, age restrictions, audience, region, retention and data use for each account. Consult [Gemini terms](https://ai.google.dev/gemini-api/terms), [Gemini limits](https://ai.google.dev/gemini-api/docs/rate-limits), [Groq limits](https://console.groq.com/docs/rate-limits) and [Groq data controls](https://console.groq.com/docs/your-data). The unrestricted public audience has no verified free provider path. In private testing, use a dedicated project and set conservative daily call and token budgets below the verified allowance. Database reservations count each attempt, including retries and fallback. Zero limits or an unavailable reservation stop calls. Local reservations cannot see provider use by other applications.
