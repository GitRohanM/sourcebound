# Retrieval evaluation

The first run checked search behavior with a deterministic offline encoder. **No human-reviewed baseline exists yet.** All 60 labels await review. Scores stay empty until the corresponding development labels are approved. These checks make no claim about the quality of a live semantic encoder.

## Frozen benchmark

[The split manifest](../../evals/split.json) records the corpus revision, split ID and fingerprints of both label files. [The development labels](../../evals/development.json) contain stable IDs, question families, scope, expected answers, required facts, acceptable quotes with half-open character offsets and missing facts. A null scope selects all indexed pages.

| Type | Development | Held out |
| --- | ---: | ---: |
| Conceptual paraphrase | 13 | 7 |
| Exact term or flag | 10 | 5 |
| Multiple sections | 7 | 3 |
| Partial or unanswerable | 10 | 5 |
| Total | 40 | 20 |
| Human approvals at initial verification | 0 | 0 |

The last development category contains five partial and five unanswerable cases. A partial case needs both evidence and an explicit gap. An unanswerable case needs a gap and no supporting facts. The private split stays outside Git, CI, development runs, tuning and public examples. Store its backup separately. The fingerprint cannot recover the private labels.

## Verify the failure and the fix

Use a disposable migrated PostgreSQL 17 database with pgvector. Follow the [setup commands](../running.md#check-retrieval-without-a-provider) to set `SOURCEBOUND_TEST_DATABASE_URL`. Use a test database where you own the search function.

```powershell
uv run --locked --all-extras python -m evals scope-control
uv run --locked --all-extras python -m evals run
```

The first command deliberately removes `and p.source = any(pages)` from the SQL function inside a rollback-only transaction. The initial verification exited with `ScopeLeak: Scope or revision leak in D31`. The rollback restored the filter before any branch limit. The second command completed 120 searches, found zero scope leaks and passed all 16 literal checks. The [checks workflow](../../.github/workflows/checks.yml) requires that specific error class and message, then runs the healthy suite. An unrelated crash fails the workflow.

Search uses the same SQL and final selection rules as the pilot. Each branch ranks up to 16 passages. Vector search disables both lexical branches. Lexical search combines English full-text and whole-symbol matches. Hybrid search adds the vector branch. Reciprocal rank fusion uses 60 as its constant. Selection removes overlapping passages, reserves a literal match when available and returns up to eight hits. Candidate and selected rows must respect the selected pages and pinned revision.

## Review labels

The [offline review page](launch-5.md#review-the-evidence-offline) uses the bundled articles. To also use the local links in the Markdown packet, render the exact upstream pages once before generating it.

```powershell
uv run --locked --all-extras python -m ingestion render
uv run --locked --all-extras python -m evals.review
```

Open `data/development-review.md`. For each case, check the wording, scope, outcome, every required fact and the full text surrounding each quote. For gaps, inspect all selected pages for alternate evidence. Check that variants share a family and split and that questions do not duplicate the starters or walkthrough. Automated checks verify offsets, distribution, IDs and normalized duplicates. Semantic judgment remains with the reviewer.

Record the human decision using the exact ID and fingerprint shown in the packet. Replace the placeholders with the reviewer's actual inputs.

```powershell
uv run --locked --all-extras python -m evals.review --record D01 "<fingerprint>" --decision approved --reviewer "<name>"
```

Use `rejected` for incorrect labels. Development decisions live in [reviews.json](../../evals/reviews.json). Each fingerprint binds the entire case and corpus revision. A stale review stops evaluation. A changed split requires a separately versioned manifest, freshness checks on the vectors and fresh review of affected labels.

An independent reviewer can add `--private ../sourcebound-private/heldout.json` to the review command. This checks both fingerprints and cross-split family isolation. It writes the private packet and decisions beside the private file. Keep that directory outside the repository. The evaluation command has no private input option.

## Metrics and limits

The [development runner](../../evals/__main__.py) writes a local report to `data/retrieval-report.json` and diagnostics to `data/retrieval-traces.json`. Traces include draft cases for debugging. Keep them local. The report includes the approved IDs, source commit, revision, encoder and code hash, tokenizer, ranking settings, retriever hash and split ID.

Every method runs on the same 30 answerable questions. The ten insufficient cases exercise scope checks and stay outside the recall denominator. A report with no eligible labels has a sample size of zero and null scores.

- **Section recall@8** averages each question's fraction of required page-and-heading pairs found in the top eight. Repeated hits in one section count once.
- **Complete coverage@8** measures the fraction of questions with every required section present.
- **Evidence diagnostics** count missing sections and facts by question type. A section hit can miss the required quote. The verifier rejects extraction, chunk boundary or scope errors. For a retrieval miss, inspect branch ranks, fused positions and final overlap or literal selection in the trace.

The hard limits are zero scope leaks and zero broken literal fixtures. After all 30 answerable cases have human approval, run `uv run --locked --all-extras python -m evals baseline` once before tuning. Review and version the resulting `evals/baseline.json`. Each method's two recorded scores are its minimums. Any decrease at six decimal places fails the run. A changed corpus, split, scored population, encoder or tokenizer requires a new compatible baseline.

## Rebuild inputs and check the web scaffold

The [frozen articles and vectors](../../fixtures/) come from the [pinned FastAPI revision](https://github.com/fastapi/fastapi/tree/a2041abbd9a840b67d3e0567852ac548303bbdde). The [upstream license](../../fixtures/FASTAPI-LICENSE) accompanies the articles. The runner re-extracts 20 pages and checks 249 passage inputs and 40 query inputs against the vector bundle. It rejects mismatched input keys, encoder code, settings, dimensions, norms and checksums. No rankings are frozen.

After rendering the pinned docs, a trusted maintainer can run `uv run --locked --all-extras python -m evals refresh`. The [manual refresh job](../../.github/workflows/refresh.yml) runs from main and produces only the two fixture files for review. Neither workflow uses provider credentials. Changing encoders requires revalidating the corpus identity and labels before accepting new inputs.

The static Next.js page shows the aggregate split. With Node 24, run the following from the repository root.

```powershell
Set-Location apps/web
npm ci
npm run typecheck
npm test
npm run build
```

The export is in `apps/web/out/`. Run `npm run dev` from `apps/web` for a local preview.
