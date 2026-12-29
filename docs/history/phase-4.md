# Comparing corrective search

The [bundled report](../../apps/web/public/benchmarks/development.json) contains development measurements. Check `run.stage`, `run.config`, `cases` and `approved_labels` before interpreting the numbers. The offline fixture measures workflow behavior and local latency. It cannot establish provider costs or answer quality.

**Retry defaults to off.** The service can still exercise the second search explicitly with `SOURCEBOUND_API_CORRECTIVE=true`. The evaluation fixes the policy separately for each variant. No runner changes deployment settings.

The initial full offline run used 40 development questions and warm database connections. B and C each returned 11 extractive answers and 29 refusals. C attempted 29 second searches. No decision changed, and the median paired increase in time to the terminal event was 15.006 ms across all 40 questions. There were no service errors. The labels and answers have not been human-reviewed, so these counts do not establish how many decisions were correct.

## Reproduce the development comparison

Use the 20-page fixture index and the restricted `SOURCEBOUND_API_DATABASE_URL` from [Phase 3](phase-3.md#local-setup). The runner connects directly to PostgreSQL. The HTTP service can stay stopped. Use the printed IDs in place of the placeholders.

```powershell
uv sync --locked --all-extras
uv run --locked --all-extras python -m evals.compare pilot
uv run --locked --all-extras python -m evals.compare development --pilot "<pilot-id>"
uv run --locked --all-extras python -m evals.compare report "<development-id>"
```

The pilot fixes D01, D14, D24, D31 and D36 to cover conceptual, exact, multi-section, partial and unanswerable questions. The full development run includes all 40 cases. Questions and selected pages are the only case inputs used for inference. Expected facts and outcomes are reserved for review and scoring.

Each run has a unique directory under `data/comparisons/`. It contains a manifest, one checkpoint per case, a local report and human review files. These files stay out of Git. Run the same command with `--resume "<run-id>"` to finish missing cases. The runner verifies the configuration, scope, case and checkpoint fingerprints. It reuses finished measurements without counting a cache hit as a new timing. The manifest records the Git base commit, whether the relevant working tree changed and a separate content hash of the actual implementation.

## Experimental controls

| Variant | Input to the generator | Retry |
| --- | --- | --- |
| A | First five fused passages in rank order, divided into citable ranges | None |
| B | Up to five complementary passages from grading the first eight | None |
| C | B's evidence plus a new scoped search for missing parts, followed by selection | At most one |

A keeps the same citation checks, generator, instruction and output budget. It bypasses the grader. B and C share one first-pass decision for the quality comparison. When the grader would stop, the runner saves B's refusal and accumulated usage before continuing C. When no retry is needed, both use the very same outcome. Provider fallback and query caches are disabled. A failed hybrid search is a service error.

The offline generator extracts quotes. Its grader checks word overlap without looking up reference answers. These simple controls exercise selection and refusal paths. They can return irrelevant excerpts or refuse an answerable question.

**Timing uses three additional independent executions per case.** The order rotates, and each event timer starts at workflow execution. Measurements end at the first validated claim and the terminal event respectively, excluding browser and network transport. The default uses an open database pool. Pass `--cold` to the pilot to include a fresh lazy connection for every timing pass. PostgreSQL may still have warm data pages. The development command inherits the pilot setting. Percentiles use nearest rank. A missing first claim has no latency sample. The added latency distribution is computed from per-question differences.

Calls and tokens under each variant describe quality runs. The projection counts the two actual quality passes and three timing passes once each, then scales their observed usage to 40 cases. A zero provider call count in fixture mode is real. Live token needs remain unknown. Missing measurements appear as null. The first-pass top eight determine section recall and complete coverage. Each required page and section pair counts once.

## Human audit and publication

1. Follow [the label review procedure](phase-2.md#review-labels). Only approved labels contribute to quality metrics.
2. Open `audit.md` beside the run's `audits.json`. Inspect each claim, quote and full passage in the corresponding checkpoint. Check every changed outcome. A valid passage reference proves provenance only.
3. In each audit record, retain the fingerprint, enter the reviewer name, fill one `supported` Boolean per claim and one `facts` Boolean per required fact in label order. For an abstention, record whether the explanation correctly identifies the gap in `correct_refusal`. Leave that field null for other outcomes. When B and C share the same output, use the same audit. A rejected claim can have a valid quote. The automated false-claim control demonstrates this distinction.
4. Regenerate the report. Add `--publish` to the report command to write a strictly validated, aggregate-only development file. Each public sample has a denominator. Unreviewed scores stay null. A changed audit fingerprint fails validation.
5. To approve a replay separately, set `release_replay` on an audited, fully supported answer or correct refusal. Use `python -m evals.compare replay "<run-id>" D01 B` in the locked environment. Only approved development bundles can go to `apps/web/public/replays/`. They contain the question, revision, page IDs and recorded events including the saved passage text.

Run `uv run --locked --all-extras python -m evals.compare validate` to check the public files. The static page imports the JSON at build time. The TypeScript validator rejects unknown fields, invalid versions and inconsistent samples. No provider is needed for CI or viewing the report.

## Budget and decision rule

Use the [private pilot index](launch-2.md#prepare-a-real-pilot) for live comparisons. The live runner checks the configured encoder and its corresponding revision before sending any question. The offline run still requires the fixture index. If an embedding or generation response lacks token usage, the comparison records unknown usage and the full live run stays blocked.

Live comparisons are opt-in. Verify free access first, set the [API quota controls](phase-3.md#provider-controls) and supply `--live` on both commands. Give the pilot a `--limits` JSON file with three predeclared nonnegative limits. The fields `extra_calls` and `extra_tokens` cap C's total increase over B across the development quality run. The field `p95_added_ms` caps the 95th percentile of paired terminal latency differences. Choose limits before seeing the results. No live budget has been assumed.

The full live run requires a matching pilot, adequate projected daily caps, complete development label review and the Phase 2 baseline. Runtime reservations remain in force. Compare the audit counts for A to B and B to C. A recovery requires an initially refused answerable question followed by a fully supported answer covering every required fact. Losses, overturned correct refusals, newly unsupported claims and service failures are counted separately.

The [decision rule](../../evals/compare/report.py) permits retry only for an audited, complete live comparison with more supported recoveries than losses, no newly unsupported output, no overturned correct refusal, no service failures, and known usage within every declared limit. The decision and reasons travel with the report.

## Single-use final evaluation

> **Replaced.** This plan tested prompts and a model that the app no longer uses. The commands below were never run on the sealed questions and have been removed. The steps that were used are in [Final test](../running.md#final-test).

After review, publish the development comparison and run `python -m evals.compare freeze "<development-id>"`. This records the development policy without opening the private split. The command rejects pilots, fixtures and incomplete evidence.

The separate `heldout --live --private "<external-path-to-heldout.json>"` command verifies the freeze, split and all private approvals before recording a single-use marker outside the checkout. It runs only the selected policy once per case. The marker survives interruption to prevent accidental repeats. Review those results beside the private file. The `final --private "<external-path-to-heldout.json>" --publish` command reads existing checkpoints without new inference. Only aggregate counts can be published, with correct refusals out of five, false refusals out of fifteen, and service errors separately. No held-out content is needed to develop or test the runner.
