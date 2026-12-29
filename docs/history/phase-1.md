# Phase 1 verification

The [fixture report](../phase-1-fixture.json) records a clean PostgreSQL 17 / pgvector run using the [original starter set](../../evals/fastapi-starter.json) and [16 SQL literal checks](../../supabase/tests/Sourcebound-search-checks.sql). The full local report includes timings and the top eight candidates for each question. The checked-in summary retains the manifest, section ranks, exact example offsets, storage and call counts.

## Results

| Check | Smoke | Expanded |
|---|---:|---:|
| Pages | 4 | 20 |
| Passages | 52 | 249 |
| Answerable cases with all required sections in top eight | 6/6 | 6/6 |
| Document embedding batches during staged import | 4 | 13 additional |
| Document embedding batches on unchanged import | 0 | 0 |
| Query embedding calls | 8 | 8 |
| Schema bytes including indexes and prior revisions | 794,624 | 2,686,976 |

All vectors in this report came from the offline fixture. External model calls and service charges were zero. Storage is a snapshot of the two-stage run. Reused databases may have additional revisions and allocated space.

The two-page question retrieved the SSE POST and validation sections at ranks 4 and 6. Restricting the same question to the streaming page retrieved the known section at rank 1. The two cases that expect abstention test scope and available evidence only. Refusal behavior requires the answer pipeline in phase 3.

## What changed during development

- FastAPI's Windows build initially emitted unresolved code includes. The render script normalizes staged Markdown to LF before running the upstream renderer. Extraction also checks the real 404 example, code indentation, heading anchors and other starter references.
- Expanding from four pages to twenty initially displaced the missing-item and response-filtering sections. The lexical branch now favors an explicitly named page and uses weighted term rank. The offline vector fixture uses word hashing and a small synonym map calibrated on starter vocabulary. These results are useful for detecting regressions. They cannot predict Gemini quality or serve as held-out scores.
- Exact symbols are extracted separately from prose. Fusion sums reciprocal ranks from the top 16 in each branch. If all eight selected passages omit a matched literal, search retains a literal candidate. The test suite checks that `--reload-dir` cannot masquerade as `--reload`.
- The corpus uses half-open Unicode code-point offsets into normalized article text. The tokenizer estimates size from word segments and punctuation. Short headings stay separate. Long sections split near paragraph or line boundaries between 500 and 700 estimated tokens, with up to 80 tokens of overlap. Oversized lines split at token boundaries.

## Revisions and caches

The corpus hash includes the upstream commit, extraction settings, encoder, formatted inputs and source mappings. Each revision references a single encoder. Staging writes reusable vectors first, then inserts all documents and passages transactionally. Publication compares the previous active revision under a database lock before switching. Failed stages cannot replace the active index. Prior revisions remain available for pinned work and rollback.

Only explicitly approved standalone queries may use the one-hour query cache. CLI searches bypass it. Evaluation and replay storage includes revision, configuration and input identity, requires explicit approval and expires after 30 days. Each result cache is bounded at 1,000 rows. Only approved examples should ever be exported. The evaluation runner and public replay exporter are later phases.

## Live qualification remains open

No Gemini key or confirmed per-model free quotas were available during this run. The live adapters were tested with simulated SDK responses. Neither encoder has a measured advantage. Hosting eligibility is also unverified.

1. Use the [local setup](../running.md#run-the-local-pilot) and review `estimate` with and without `--full`. Verify the account's free limits, data conditions and model access before setting `GEMINI_API_KEY` in a private shell. The CLI cannot verify billing status.
2. For an eligible two-model comparison, run `uv run --locked --all-extras python -m ingestion pilot --compare --live-max-calls 12` only if that budget is available for **each** model. The cold four-page pilot needs four document batches and eight queries per encoder. The cap counts SDK calls per encoder per invocation. It does not enforce a provider token quota.
3. Inspect the result for each encoder. The preferred model must cover every required starter section. Investigate any misses. If only one is available, use `--encoder gemini-embedding-2` or `--encoder gemini-embedding-001` in place of `--compare`. A single-encoder run is labelled incomplete.
4. Once eligible, use `--full` for an expanded pilot. From a cold start the selected encoder needs up to 33 calls across both stages with this corpus and batch size. Add `--publish` only to switch the local index. Subsequent searches must specify the matching encoder. Without verified quota, keep the offline index.

The starter set stays outside the future 60-case benchmark. Do not use these figures as production performance estimates.
