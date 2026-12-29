# Launch 6 — Quality validation and private beta

The public portfolio stays in Replay. The private preview uses individual invitations. Launch 6 adds local tools to review development labels, interpret saved measurements and decide whether the pilot is ready to expand. It needs no new service, database migration or credentials.

## Keep the budget at $0

Use the locked dependencies and local fixtures for development. Keep billing off, the existing free hosting safeguards in place, and tracing, fallback providers and automatic retries disabled. If the billing state or remaining capacity is uncertain, use Replay and pause live checks. See the [pilot conditions](launch-5.md#prepare-a-private-deployment).

The current limits are 3 calls and 37,500 reserved tokens per code, within 12 calls and 150,000 reserved tokens across the pilot per UTC day. Four full answers can consume the entire shared daily call allowance. Operator requests and failed calls can count too. An application quota cannot guarantee a hosting bill of $0.

## Review the development cases

From the repository root with dependencies already installed, run

```powershell
uv run --locked --offline python -m evals.review
```

1. Open `data/review-session.html` locally. The two progress bars count recorded reviews and approved answerable cases. Staged choices stay in the open tab. The page needs no server, provider, external assets or browser storage.
2. Filter by question type or search the case ID, family or question. Check the allowed pages, expected outcome, highlighted quotes and every required fact. For missing evidence, inspect the full selected pages for alternatives. Approve or reject each label individually, or leave it undecided.
3. **Next undecided** follows the current filters. **Export decisions** includes staged choices across all filters. Check that the file downloaded before closing the tab. The file contains version information, fingerprints, case IDs and decisions. Keep it local.
4. Import once per batch using the actual path and a reviewer handle suitable for the repository. Replace both placeholders.

```powershell
uv run --locked --offline python -m evals.review --import-decisions "PATH_TO_EXPORT" --reviewer "YOUR_REVIEWER_ID"
```

Refresh the page after import. A successful import updates [the ledger](../../evals/reviews.json) and regenerates both pages. A duplicate, previously recorded case, stale fingerprint, unexpected field or wrong dataset rejects the entire batch. Resolve conflicts by inspecting the current ledger and regenerating the page. For a deliberate individual correction, use the case-specific command in the [script-free version](launch-5.md#review-the-evidence-offline) at `data/development-review.html`. Keep the 20 held-out cases sealed.

## Read and reproduce the benchmarks

The public Benchmarks page compares workflow A (hybrid search), B (grading) and C (one corrective retry). **Add grading** compares A to B. **Add retry** compares B to C. Time changes use per-question differences. In the [saved offline report](../../apps/web/public/benchmarks/development.json), C retried 29 of 40 questions, changed zero outputs and added a median of 15.006 ms. Corrective search stays off. Those timings describe the local fixture.

- **Review coverage** distinguishes approved labels from audited outputs. A valid citation matches a saved span. A separate [human audit](phase-4.md) assesses claim support, required facts and correct refusals. A false refusal is an abstention on an approved answerable question.
- **Recovery** counts earlier false refusals that became complete, supported answers. The denominator is all earlier false refusals. It requires full label approval and paired audits on every changed output. A dash means no measurement or no eligible cases. A zero indicates an observed count or rate.
- **Offline retrieval** compares vector, keyword and hybrid ranking on the same 30 answerable cases. Recall averages the fraction of required sections found per question. Coverage counts questions where all required sections appear in the top eight passages. The scores stay pending until a compatible baseline is available.

For a local retrieval run, point `SOURCEBOUND_TEST_DATABASE_URL` at a migrated disposable PostgreSQL instance with pgvector. Keep it separate from the hosted pilot. The second command validates the saved workflow report offline.

```powershell
uv run --locked --offline --all-extras python -m evals run
uv run --locked --offline --all-extras python -m evals.compare validate
```

After all 30 answerable labels have human approval, run `uv run --locked --offline --all-extras python -m evals baseline` once, before tuning. Review and version `evals/baseline.json` under the [regression rules](phase-2.md#metrics-and-limits). Rebuild the web export to include aggregate scores. The saved workflow report has its own label and audit counts. A ledger change alone cannot update that report.

## Check the private release

Before any provider request, manually verify that the API and protected preview use the same merged commit. Confirm the budget, code allowance, authorization and any outstanding scheduled check. Never duplicate a scheduled run. Follow the [one-question procedure](launch-4.md#2-validate-one-live-question) only when separately authorized. Include `--release-commit` with the full lowercase 40-character commit on each future scoped check. This also checks the allowance endpoint's access controls. Each `--live` invocation sends at most one question. No automatic retries or ratings are issued.

Use **Both pages** to verify the claims and quotes for `EventSourceResponse` and `RequestValidationError`. Use **Streaming only** separately to confirm a refusal without generating the missing answer. Only after collecting the two results, inspect them locally with

```powershell
uv run --locked --offline --all-extras python -m scripts.validate_beta --summary --release-commit COMMIT_SHA --api-origin API_ORIGIN --web-origin PREVIEW_ORIGIN
```

The summary uses the same supplied commit and exact origins to locate records in `data/beta/checks/`. It opens no HTTP client and asks for no code. It checks the latest saved result per scope, requires a matching live index and excludes untagged checks. A later failed question blocks an earlier pass. The supplied commit is an operator assertion. Recheck the active deployments and any configuration changes, and inspect the evidence manually. Summary success alone cannot authorize invitations.

## Evaluate the pilot

Start with two eligible testers after both scoped checks and explicit approval. Use [individual codes and protected preview access](launch-4.md#3-invite-verified-testers-privately). Explain provider data use and request only non-sensitive professional questions. Testers can choose the example, check allowance, inspect the response and optionally rate or edit their feedback. Choosing an example only fills the draft.

In the private operator shell, `uv run --locked --offline python -m scripts.beta dashboard --cohort wave-a` reads the configured database and writes a private HTML snapshot. Replace the cohort name. The offline flag limits dependency resolution only. The dashboard compares unrounded counts over seven days with the [proposed pilot goals](launch-5.md) of 90% completion, a median total time at most 30 seconds and 80% helpful ratings. An empty sample displays **No data**. Ratings use submitted votes only. Review citation failures, negative support judgments, timeouts, missing ratings and sample sizes individually. Stop on a scope leak or fabricated citation. Add one to three testers only after reviewing evidence and capacity with the operator.

## Diagnose slow turns locally

For a single release and environment, save just the JSON workflow events from the API logger as one object per line in `data/beta/workflow.jsonl`. Exclude request bodies, HTTP headers, invitation codes and provider traces. Keep the file private. The tool never retrieves logs or sends requests.

```powershell
uv run --locked --offline --all-extras python -m scripts.stage_report data/beta/workflow.jsonl
```

The summary shows sample counts, nearest-rank median and p95 timings, unfinished requests and timeouts. Stage names begin with the search attempt. Each stage uses the requests with a measured duration for that stage. The total includes cancellations and failures that may have no attributed stage. Server timings exclude browser startup and delivery. Duplicate requests, invalid timings, unknown stages and mixed index revisions fail the report. Keep simulated and live runs separate.

## Release and rollback

Check both web builds, offline report validation, database grant tests and scope regression tests before release. Publish only the reviewed aggregates and Replay site. Keep raw traces, review exports, workflow events, codes and private snapshots out of the site and Git. Retain the previous Replay deployment and protected preview for rollback. Restore their matching API and allowed origins if needed. No schema change is required for this release.
