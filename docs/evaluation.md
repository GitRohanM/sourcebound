# How Sourcebound was tested

The [README](../README.md#results) has the results. This page explains how they were measured and how to repeat each test. Set up the database first by following [Check the search](running.md#check-the-search).

| Test | Questions | Result | Who checked it | Model | Version |
| --- | --- | --- | --- | --- | --- |
| [Final test](#final-test) | 20 sealed ones, asked once | 18 handled correctly, 2 failed requests | A person, with help from an AI | Gemini 3.5 Flash-Lite | [e219e8d](https://github.com/GitRohanM/sourcebound/commit/e219e8d65792714ae1524c737d941c5f25557ca9) |
| [Recorded answers](#recorded-answers) | 12 chosen in advance | 11 handled correctly, 1 failed request | A person checked the answers. The expected answers were checked by an AI | Gemini 3.5 Flash-Lite | Same app as the final test |
| [Search scores](#search-scores) | 30 the docs can answer | 28 found everything | An AI checked the expected answers | Gemini Embedding 2 | Today's, repeated by CI |
| [Offline comparison](#offline-comparison) | 40 | A second search rescued 0 of 19 | An AI checked the expected answers. Nobody checked the output, because it measures how the steps behave | None. Text matching stands in | [64b09e5](https://github.com/GitRohanM/sourcebound/commit/64b09e5488), with local changes |

The four scores measure different things, so they can't be added up or compared.

## The questions

| Type | Development | Sealed |
| --- | ---: | ---: |
| Asked in different words than the docs use | 13 | 7 |
| About an exact term or flag | 10 | 5 |
| Need more than one section | 7 | 3 |
| Partly or fully missing from the docs | 10 | 5 |
| **Total** | **40** | **20** |

Each question has an expected answer, the exact quotes that support it and anything the docs leave out. [The 40 development questions](../evals/data/development.json) guided the work. The 20 sealed ones stayed outside the repository until the final test, and only counts were published. [split.json](../evals/data/split.json) holds a fingerprint of both sets, so neither can change unnoticed.

[reviews.json](../evals/data/reviews.json) records who checked each of the 40 expected answers. So far that is Claude, an AI, which compared each one with the saved pages. Scores that use them are provisional until a person has checked them.

## Final test

This ran once, on 30 December 2026, after the code was frozen. [final.json](../evals/data/final.json) holds the result: 18 of 20 handled correctly. These rules were fixed before the run:

- A person checks every expected answer first, with four wrong ones mixed in. Any real ones they turn down are left out, and the result says how many. At least 15 must remain.
- The test starts only if the app's code, models and settings match the published recording.
- Each question is asked once. A question that fails counts as wrong, and the reason is saved.
- Two failures in a row end the session, so an outage can't use up the questions that are left.
- A person checks every answer, with four wrong ones mixed in.
- The result is published whatever it shows.

The questions live in `../sourcebound-private/heldout.json`, outside this repository. Each step refuses to run until the one before it is done.

```powershell
uv run --locked --all-extras python -m evals.final --labels
uv run --locked --all-extras python -m evals.final --import-labels FILE --reviewer YOUR_HANDLE
uv run --locked --all-extras python -m scripts.live_session --final
uv run --locked --all-extras python -m evals.final --import-answers FILE --reviewer YOUR_HANDLE
uv run --locked --all-extras python -m evals.final --publish
```

The first command writes a page for checking the expected answers, and the third writes one for checking the app's answers. Run `python -m evals.final` without options to see how far the test has got. It never prints a question.

Two private files record the help a reviewer gets:

- `plain-words.json` puts each question (`questions`, by ID) and each docs text in everyday language, for someone who doesn't know FastAPI. The texts are listed by their exact words, under `quotes` for the expected answers and `cited` for the app's answers. For this test, Claude wrote all of them from the questions and the page text alone.
- `pointed-out.json` lists the planted wrong answers the reviewer was told about while checking the expected answers. The public result says how many. For this test, the reviewer found two of the four alone, and Claude pointed out the other two.

These questions have been used now. Measuring a changed version fairly needs new ones.

### Which version a score describes

A score belongs to the exact app that earned it. Think of a car's safety rating: change the brakes and the old rating still counts, but only for the old car.

[evaluation.json](../evals/data/evaluation.json) is a fingerprint of today's app. It covers the code, prompts, models, search, saved docs, questions and workflow settings. A run saves its own copy before the first question, and the published result carries it.

| Label | Meaning |
| --- | --- |
| Current version | The result's fingerprint matches today's app |
| Historical | The result is valid, but for an earlier version |
| Build stops | A result is damaged, or claims to describe today's app and doesn't |

The 18 of 20 is **historical**. It was measured at [e219e8d](https://github.com/GitRohanM/sourcebound/commit/e219e8d65792714ae1524c737d941c5f25557ca9), before fingerprints existed, and the app has changed since. It never gets one added later.

After changing the app, run this and commit the file. CI fails if it's out of date. Changing only styles or docs doesn't affect it.

```powershell
uv run --locked --offline --all-extras python -m evals.provenance
```

## Recorded answers

Both recording and final sessions require the saved vectors in `fixtures/semantic-vectors.json.gz`. Restore the file from Git if it is missing. The session never regenerates the bundle with Gemini. It checks any existing run for disputes before loading vectors, starting the temporary database or saving search scores.

The `--max-calls` option accepts 3 through 60 Gemini calls per session. Omitting it allows up to 36 calls for recording or 60 for the final test. Zero is rejected before setup.

[Twelve questions](../evals/compare/runs.py) were chosen before the run and asked once each. The demo replays the ones the app got right.

Start Docker Desktop, run the command and paste a Gemini key into the window that opens. The window shows progress and closes by itself. The key is used for that run only and is never saved.

```powershell
uv run --locked --all-extras python -m scripts.live_session
```

It uses a temporary local database and about 35 Gemini requests. A session can stop early and continue later, and finished answers are kept. A question waits for the next session only if it was refused before its first request. A rate limit after that is the question's result: it is saved as failed, counted, and never asked again. Two failures in a row also end the session. A finished recording is never repeated for a better score. Changing the API or evaluation code starts a new recording.

Check the answers in `data/answer-review.html`, save the file, then import and publish it. The page mixes in four wrong answers, and the import is refused unless all of them are rejected. Replace `RUN_ID`, `FILE` and the handle.

```powershell
uv run --locked --all-extras python -m evals.recording RUN_ID --import-reviews FILE --reviewer YOUR_HANDLE
uv run --locked --all-extras python -m evals.recording RUN_ID --publish
```

Only one session can ask, review or publish at a time. A second one stops before it sends or changes anything. This works for sessions that share the same `data/comparisons` folder, so always run them from one copy of the project.

While a question is being asked, its folder has a file ending in `.started`. If that file is still there afterwards, the session was interrupted and nobody can tell whether the question used a request. The next session then refuses to start. It also refuses if a saved result is damaged, or if a question got two results that disagree. The first result is always the one that is kept. Keep the folder as it is. Deleting the file would ask the question a second time and could hide a failure.

The same check runs over the whole run before the review page, an import, a published score and a replay. One disputed question stops all of them, and no file changes. Each new failed result includes a checksum covering its saved reason. Changing even the grading subtype blocks the run. Older results without this check can report only their original error code. The two oldest results come from before reasons were saved, so they are the only ones that may lack that file.

Failures count in the score, and `failures.json` in the folder for that run says why each one happened. It never contains questions or replies. The published record says whether a person or an AI did the checking, and the site takes its wording from that. Who checked the expected answers is saved in the run's folder before the first question, so a later review never changes an older result. The two results published before that rule are pinned in `evals/data/attribution.json`. The search scores are measured again on every change, so their `search_labels` entry in that file follows today's reviews.

Back up `data/comparisons`. Release checks compare the public answers with those private records.

## Search scores

Each method returns up to eight passages for each of the 30 questions the docs can answer.

- **Everything found** counts the questions where all the needed sections are in those eight.
- **Average share found** (recall@8) is the share of needed sections found, averaged over the questions.

[semantic.json](../evals/data/semantic.json) compares keywords, Gemini vectors and both combined. The Gemini vectors are saved in the repository, so checking the scores needs a database but no key. CI runs the same check.

```powershell
uv run --locked --all-extras python -m evals.semantic --check
```

[baseline.json](../evals/data/baseline.json) uses simple offline vectors instead. `python -m evals run` fails if any of its scores drop, so it guards against mistakes. It says nothing about real search quality.

### Trying other rankings

Combining keywords and vectors finds everything for 28 of the 30 questions, one fewer than vectors alone. Both misses need two sections:

- **D24** asks for two web addresses. The Swagger UI section is second in the vector results but only 13th for keywords, so it lands ninth. Eight are kept.
- **D30** asks for a number limit and a text pattern. The number section is ninth in the vector results, and it isn't among the 16 best for keywords.

I tried changing one thing at a time, on the same saved vectors. The rule was set first: at least 29 of 30, no question lost, and at least 6 of the 7 multi-section questions.

| Change | Everything found | Gained | Lost |
| --- | ---: | --- | --- |
| None | 28 of 30 | | |
| Vectors count 1.5, 2 or 3 times as much | 29 of 30 | D24 | |
| Prefer new sections when scores tie | 28 of 30 | | |
| At most one or two results per section at first | 28 of 30 | | |
| 32 candidates from each search, not 16 | 27 of 30 | | D02 |
| 48 candidates from each search | 26 of 30 | | D02, D28 |

Counting vectors more meets the rule. The app doesn't use it yet, because that is one question, on the same questions used to choose the change. It would also need a database migration and make the final test's result describe an older version. None of the changes needs an extra Gemini call.

```powershell
uv run --locked --offline --all-extras python -m evals.ranking
```

This needs the test database and no key. Results for every question are saved in `data/ranking/`.

## Offline comparison

This compares three versions of the workflow on the 40 development questions. Text matching stands in for Gemini, so it shows how the steps behave, not how good the answers are.

| Version | Answered | Declined | Second searches | Median time |
| --- | ---: | ---: | ---: | ---: |
| A. Search, then answer | 40 | 0 | 0 | 19.1 ms |
| B. A, with an evidence check | 11 | 29 | 0 | 19.4 ms |
| C. B, with one more search for missing parts | 11 | 29 | 29 | 35.2 ms |

The 29 second searches changed nothing, rescued none of the 19 questions B had wrongly declined, and added about 15 ms each. That step stays off. The rule for turning it on is in [report.py](../evals/compare/report.py). It needs a reviewed live comparison with more questions rescued than lost, no new unsupported claims and costs within a limit set in advance.

To repeat it in a temporary database:

```powershell
uv run --locked --offline --all-extras python -m scripts.offline_comparison
```

B and C share the same first check, so any difference comes from the second search. Timing uses three extra runs per question, in rotating order. The [published report](../apps/web/public/benchmarks/development.json) holds only totals, and `python -m evals.compare validate` checks it without a database.

## Check the expected answers

This is the review that a person still has to do for the 40 development questions.

```powershell
uv run --locked --all-extras python -m evals.review
```

Open `data/review-session.html`. For each question, check the wording, the allowed pages, every required fact and the text around each quote. If something is marked as missing, look for it on every allowed page. Approve or reject, export your decisions, then import the file.

```powershell
uv run --locked --all-extras python -m evals.review --import-decisions FILE --reviewer YOUR_HANDLE
```

Each decision is tied to a fingerprint of the question and the saved pages, so it expires if either changes. A person's decision replaces the AI's, but never another person's.

## Refresh the saved inputs

The [saved pages and vectors](../fixtures) come from [one FastAPI commit](https://github.com/fastapi/fastapi/tree/a2041abbd9a840b67d3e0567852ac548303bbdde) and carry its [license](../fixtures/FASTAPI-LICENSE). After `python -m ingestion render`, rebuild them with:

```powershell
uv run --locked --all-extras python -m evals refresh
```

Every run checks the 249 passages and 40 questions against the saved vectors, so a mismatch can't go unnoticed. Rankings are never saved.
