# Launch 7 — Answer audits and benchmark publication

The public site stays in Replay. The private preview still requires an invitation. This workflow measures the offline comparison and prepares two separate checks for the private release. Keep the 20 held-out questions sealed.

## Prepare a local review

Start local Docker with the [pinned pgvector image](../../scripts/rehearse.py) already cached. Use the locked dependencies from the repository root. No provider account, hosted database, migration on Supabase or web server is needed.

```powershell
uv run --locked --offline --all-extras python -m scripts.quality_run
```

The command uses a disposable database on loopback, checks retrieval against the frozen pages and runs a five-question pilot before the full development comparison. It disables image pulls and ignores inherited provider and Sourcebound settings. Save the **full** run ID printed after `Offline run`. Reuse that ID for every batch. Running the command again creates a separate worksheet.

| Local file | Use |
| --- | --- |
| `data/review-session.html` | Review 40 expected answers and evidence gaps against the frozen pages. |
| `data/comparisons/RUN_ID/audit-session.html` | Inspect the generated answers, citations, refusals and recorded progress. |
| `data/comparisons/RUN_ID/report.json` | Check the aggregate for that run before publication. |

## Review the labels first

Follow the [label review steps](launch-6.md#review-the-development-cases). Approve a label only after verifying its scope, facts and citations. Resolve rejected labels before using them for scoring. Replace the paths, reviewer handle and run ID below. Use a handle suitable for the repository because the label ledger is versioned.

```powershell
uv run --locked --offline --all-extras python -m evals.review --import-decisions "PATH_TO_EXPORT" --reviewer "YOUR_REVIEWER_ID"
uv run --locked --offline --all-extras python -m evals.quality RUN_ID
```

When all 30 answerable labels have approval, record the retrieval baseline once, before tuning. This runs the local retrieval checks again. Review `evals/baseline.json` under the [regression rules](phase-2.md#metrics-and-limits). An existing baseline is protected against replacement.

```powershell
uv run --locked --offline --all-extras python -m scripts.quality_run --baseline
uv run --locked --offline --all-extras python -m evals.quality RUN_ID
```

## Audit the outputs

1. Refresh the audit page and filter by **Ready to review**. Each approved question has outputs for A (hybrid), B (grading) and C (one retry allowed). Identical B and C records share a judgment. Distinct retrieval histories can require separate review even if the final text matches.
2. Check every claim against the highlighted quotation and its surrounding passage. Decide separately whether the answer covers each required fact. For a refusal, inspect the reason and the allowed pages for the missing evidence. Leave uncertain reviews unstaged.
3. **Stage review** keeps decisions in the open tab. **Export reviews** includes staged decisions across filters. Check the download before closing the tab. Import that file once and refresh the page.

```powershell
uv run --locked --offline --all-extras python -m evals.quality RUN_ID --import-audits "PATH_TO_EXPORT" --reviewer "YOUR_REVIEWER_ID"
```

A wrong run, changed output, unapproved label, invalid verdict or duplicate rejects the whole import. Keep the local worksheet, downloaded batches and checkpoints private. An audit grants no permission to release a replay.

## Publish the reviewed aggregate locally

Inspect the report and resolve every pending item on the audit page. The following publication command requires 40 approved labels, a matching baseline, 120 audited outputs, current evaluation code and no workflow failures. It updates only the local public benchmark file and the local review artifacts. Check the diff before committing the label ledger, baseline and aggregate together. Validation rejects a public report whose approved count differs from the ledger.

```powershell
uv run --locked --offline --all-extras python -m evals.quality RUN_ID --publish
uv run --locked --offline --all-extras python -m evals.compare validate
```

The Benchmarks page shows the sample size behind each rate. A dash means the measurement is missing or has no eligible examples. Zero represents a measured result. Offline scores describe the fixture generator. Live Gemini quality still needs separate evidence.

## Check the private release separately

Before an authorized live check, verify the deployed API and protected preview are on the same commit, billing stays off, free capacity is available and no scheduled check overlaps. Follow the [private release procedure](launch-6.md#check-the-private-release). Stop if the $0 budget is uncertain. The `uv` offline flag only controls dependency downloads.

For one approved question, use `--live both --inspect` with the verified origins and full commit in a private terminal. Check the two cited identifiers and their passages. Use `--live streaming --inspect` separately with a fresh allowance to verify that removing the errors page results in a refusal. Enter the individual code only at the hidden prompt. Each live check requires 3 calls and 37,500 tokens remaining, a reset at the next UTC midnight and a shared pool that is still open. The API reserves capacity per call. A balance check cannot guarantee shared capacity for a whole answer.

Inspection displays the validated text only in that terminal. Local check records omit questions, responses and codes. Review the latest matching pair offline with

```powershell
uv run --locked --offline --all-extras python -m scripts.validate_beta --api-origin API_ORIGIN --web-origin PREVIEW_ORIGIN --release-commit COMMIT_SHA --summary
```

Keep invitations and corrective search unchanged until the operator reviews the evidence. No step here deploys a site, issues codes or submits feedback.
