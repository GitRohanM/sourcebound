# Database and semantic index releases

[Checks](../.github/workflows/checks.yml) runs the database release only on a push to the protected `main` branch of the public `GitRohanM/sourcebound` repository, after both retrieval and web pass. It starts disabled. A pull request never receives the release password. The job uses a standard Linux runner, one transaction on the existing Supabase database, and no AI provider. It skips private repositories. No scheduled polling, second Supabase project or paid Render pre-deploy step is needed.

## 1. Enroll the database once

1. Keep the repository variable `SOURCEBOUND_RELEASE_MODE` unset. Deploy this version without changing the index. Verify the API's `/ready` response has status 200 and the `X-Sourcebound-Pinned-Revision` header matches the live Gemini revision. Keep Render on **After CI Checks Pass** with `/ready` as its health check.
2. Confirm the project is free and billing remains disabled. Take a restorable backup outside the repository. Compare the owner's applied SQL, Supabase's migration history if present, and the reviewed files in [migrations](../supabase/migrations). Earlier SQL Editor changes may have no CLI receipt. Inspect the actual schema and reconcile discrepancies first. Never rerun old files or infer that a matching timestamp proves the SQL was applied.
3. Apply only missing reviewed migrations, in order, as the owner. The [pinning migration](../supabase/migrations/20270101000000_release_pins.sql) adds a group role, two private tables, a constrained function and a revision-aware view. Run [the permission checks](../supabase/tests/release.sql). Confirm that the API still works. An empty database must have its first reviewed index published separately.
4. From the exact checkout that matches the applied files, run the offline plan below. Confirm each checksum, then replace `REVIEWED_HASH` with the displayed file fingerprint. Read the generated SQL before executing it in the owner session. It records the **entire** reviewed file set. It does not execute the migrations or repair Supabase's own history.

   Supabase's own tools can record an update under the time it was applied instead of the time in the file name. The generated SQL accepts such an entry only if its name and its exact SQL match a reviewed file. For anything else it stops and lists the versions it doesn't know. Compare the SQL that Supabase saved for them with the files. If it differs, find out what really ran before you continue. Never edit Supabase's history just to get past this check.

   ```powershell
   uv run --locked python -m scripts.db_release plan
   uv run --locked python -m scripts.db_release receipt --confirm REVIEWED_HASH
   ```

5. Use the owner session to create a dedicated login with a unique random password, using secure password entry. Do not put the password in SQL history. For example, use an interactive psql session with the commands below.

   ```sql
   create role sourcebound_deploy login noinherit nosuperuser nocreatedb nocreaterole nobypassrls;
   grant sourcebound_release to sourcebound_deploy;
   \password sourcebound_deploy
   ```

   The login must be able to set only the release group role. Keep the serving login, database owner, tester records, provider key and billing access separate. The release role can read and stage public corpus data, publish a revision, and request narrowly limited schema additions. It cannot write migration history directly or administer roles.

6. Create a GitHub environment named `sourcebound-release` and restrict its deployment branches to `main` only. Keep branch protection and review changes to workflows and release code. Put the following settings in that environment.

   | Name | Kind | Value |
   | --- | --- | --- |
   | `SOURCEBOUND_DEPLOY_PASSWORD` | Secret | The dedicated login's password |
   | `SUPABASE_PROJECT_REF` | Variable | The existing project's 20-character reference |
   | `SUPABASE_SESSION_HOST` | Variable | The exact session pooler hostname from Connect, e.g. `aws-0-REGION.pooler.supabase.com` |
   | `SOURCEBOUND_API_ORIGIN` | Variable | The API's HTTPS origin without a path |
   | `SUPABASE_FREE_VERIFIED` | Variable | `true` only after checking the plan and remaining usage |

   The client uses port 5432 and verifies the server certificate and hostname. Use the session pooler. Supabase signs its database certificates itself, so the client trusts only [its root certificate](../supabase/prod-ca-2021.crt), which is public and runs out on 26 April 2031. If Supabase replaces it, download the new one from **Database settings → SSL configuration**, compare its fingerprint with a second official source and update the test that pins it. Never weaken TLS to work around a connection failure.

7. Set **repository variable** `SOURCEBOUND_RELEASE_MODE` to `dry-run`. Run Checks on a normal main push or re-run the latest main push workflow. A dry run rehearses the SQL and index switch inside a rolled-back transaction. Pending changes deliberately fail this check so Render cannot ship an API that needs them. Verify the summary and the unchanged live revision. Set the variable to `apply` for subsequent releases, or re-run the failed release on that same head after reviewing its plan. An invalid nonempty mode blocks release.

## 2. Review migrations

The [release runner](../scripts/db_release.py) checks file hashes and ordering against `sourcebound.release_migrations`. Each new filename begins with a unique, increasing 14-digit timestamp. Automatic SQL is limited to a single nullable column on `documents`, `passages` or `revisions` using `text`, `integer`, `bigint`, `boolean`, `jsonb` or `timestamptz`. For example, a file can contain `alter table sourcebound.documents add column subtitle text;`. The owner function constructs the statement from checked parameters. It never executes a submitted SQL string.

### Measure the search scores again

The search report and the app's fingerprint cover every migration file, so a new one makes both out of date and stops the checks. After adding a file, start a throwaway database, apply every migration to it and run both commands. Then commit the two files they update.

```powershell
docker run -d --rm --name scores -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=sourcebound -p 127.0.0.1:55433:5432 pgvector/pgvector:pg17
do { Start-Sleep 1; docker exec scores pg_isready -q -h 127.0.0.1 -U postgres } until ($LASTEXITCODE -eq 0)
Get-ChildItem supabase/migrations/*.sql | Sort-Object Name | ForEach-Object {
  Get-Content -Raw $_ | docker exec -i scores psql -q -h 127.0.0.1 -U postgres -d sourcebound -v ON_ERROR_STOP=1 -1
}
$env:SOURCEBOUND_TEST_DATABASE_URL = 'postgresql://postgres:postgres@127.0.0.1:55433/sourcebound'
uv run --locked --offline --all-extras python -m evals.semantic
uv run --locked --offline --all-extras python -m evals.provenance
docker stop scores
```

If only `retriever_hash` changes in `evals/data/semantic.json`, the scores are the same as before. If a score changes, find out why before you merge.

### Owner review

Other SQL, including drops, updates, defaults, permissions, comments and multiple statements, stops the whole batch. Review it before merge, verify a backup and test compatibility with the running API. Arrange downtime if needed. Apply the reviewed changes as owner and repeat the receipt procedure from the matching checkout. Never receipt an unapplied file. Keep one release ledger authoritative and avoid mixing automated releases with independent CLI pushes. If a migration was edited, restore it and use a new file for corrections.

## 3. Prepare a semantic revision

The runner validates the frozen pages, revision, vector keys, checksums and dimensions. It reuses stored embeddings and stages only missing rows from the saved bundle. The normal release path makes zero external embedding calls. An unchanged target skips staging. The job stops before a write if the database is too close to its conservative 400 MB ceiling and checks size again before commit. Monitor storage and outbound traffic in Supabase. Old revisions stay available for rollback.

When source text changes, review the new frozen pages, development labels and revision pins first. Run `python -m scripts.refresh_embeddings` locally to count missing batches with no network traffic. A gap fails closed. For missing vectors, use a separate verified unbilled Gemini project, only public inputs and a private local `GEMINI_API_KEY`. After checking the remaining free allowance, explicitly authorize up to that many calls, for example:

```powershell
uv run --locked --extra gemini python -m scripts.refresh_embeddings --confirm-unbilled-project --remaining-free-calls 2
```

The command limits each run to at most 12 calls and refuses requests larger than the confirmed allowance before calling Gemini. It never retries or publishes to Supabase. Recheck quota after any failure. If the work exceeds the free allowance, stop and review the update separately. Review the candidate bundle and regenerate the semantic report against disposable PostgreSQL before merging. Refresh `evals/data/evaluation.json` with `python -m evals.provenance` after changing migrations, application code or revision pins.

## 4. Coordinate deployment

Vercel builds independently, so keep the UI compatible with the previous API. Before a switch the release job verifies the current API can serve its pinned revision. It checks the GitHub head, serializes writers, validates both catalogs and tests semantic retrieval. An unexpected head, permission change, missing vector, invalid catalog, lock timeout or concurrent switch aborts the transaction. The old service reads its qualified pin while the new instance reads its own pin. In-flight queries continue using their starting revision.

The job loads the index and asks GitHub for the current head first. It adds columns last, because that locks a table until the commit and live questions have to wait. With a simulated quarter-second delay to the database, the longest wait was 1.5 seconds, and the API allows 3. An index that fills a new column needs that column to exist already, so release the column first and the index afterwards.

## 5. Check health and recover

Read the GitHub job summary and Render deployment status. Render probes `/ready` after checks complete. Waiting for that new deployment inside the same job would block Render. Verify the returned pin matches [the reviewed index](../retrieval/indexes.json) and run the [no-question checks](private-version.md#check-a-deployment). A failed build must leave the old instance serving its old pin.

Before commit, an error rolls back schema additions, history and index writes together. After commit, keep additive SQL and its receipts. To restore the old index, revert the snapshot, revision pins and corresponding API changes together through a reviewed PR. The runner can restore an already qualified pin still being served after a failed rollout. It refuses an unrelated third revision. If the API is unavailable, restore the working service first. Pause releases by setting the repository mode to `dry-run`; unsetting it skips the database gate entirely. Never delete old data or reset invitation usage as part of recovery.
