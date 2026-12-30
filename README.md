# Sourcebound

[![Checks](https://github.com/GitRohanM/sourcebound/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/GitRohanM/sourcebound/actions/workflows/checks.yml)

**An AI assistant for the FastAPI docs that has to show its evidence.** Every claim links to the exact passage behind it. If the pages you pick don't cover a question, it says what's missing instead of guessing.

**[Try the demo](https://sourcebound-theta.vercel.app)** · [Results](#results) · [How it works](#how-it-works) · [Run it](#run-it-yourself)

[![The Sourcebound home page, with a recorded Gemini answer and two numbered citations](docs/images/home.png)](https://sourcebound-theta.vercel.app)

The public site replays recorded Gemini answers, so it needs no account and makes no AI calls. The live version is private and runs on free tiers.

## Results

The final test used 20 questions that stayed sealed while I built the app. Once the code was frozen, Gemini was asked each one once. The app has changed since, so this score describes [the version I tested](https://github.com/GitRohanM/sourcebound/tree/e219e8d65792714ae1524c737d941c5f25557ca9).

| Final test | Result |
| --- | ---: |
| **Handled correctly** | **18 of 20** |
| Answered, when the docs have the answer | 14 of 15 |
| Declined, when they don't | 4 of 5 |

Every reply the app gave was right. The other two questions got no reply, because a request to Gemini failed and the app didn't try again. They count as wrong.

I checked the expected answers before the run and the app's replies after it. Claude, an AI, explained the technical parts in plain words. Each time, four wrong answers were mixed in to test my attention. Among the expected answers I found two, and Claude pointed out the other two. Among the replies I found all four.

Two earlier tests helped shape the app. In a recording of twelve questions it handled 11 correctly. I checked those by hand too, and the demo replays them. A search test looks at how often the first eight results hold everything needed to answer. It covers 30 questions.

| Search | Everything found |
| --- | ---: |
| Keywords only | 22 of 30 |
| Keywords and Gemini vectors combined, used by the app | 28 of 30 |
| Gemini vectors only | 29 of 30 |

All of these samples are small, and only an AI has checked the expected answers for the two earlier tests. Read them as evidence, not proof. CI recomputes the search scores from saved vectors on every change. The [benchmarks page](https://sourcebound-theta.vercel.app/benchmarks/) shows more, and [How it was tested](docs/evaluation.md) explains the rules.

## Lessons learned

- **One failed request shouldn't cost an answer.** Both misses in the final test came from a single failed request to Gemini. The recording had one miss, at the same step, and that question passed all eight times when it was asked again. The app can now try once more when Gemini says the problem is temporary. That stays off until real failures show it would help.
- **A second search didn't help.** Searching again was meant to fill gaps. In an offline test it ran on 29 of 40 questions and rescued none of the 19 that had been wrongly refused, so it stays off. That is different from asking Gemini again after a failed request, which this test didn't cover.
- **Combining searches isn't automatically better.** Gemini vectors alone edged out the combined search by one question. That could be chance, so the app still uses both: keywords catch exact names. Both misses need two sections, and [an offline trial](docs/evaluation.md#trying-other-rankings) fixed one of them.
- **Don't ask a model to copy text.** Requiring word-for-word quotes rejected good evidence whenever a phrase appeared twice in a passage. Now Gemini picks numbered lines and the server looks up the text.
- **The bigger model was the wrong choice for writing.** Two of four live answers never arrived within 45 seconds. The faster model wrote the next one in about three.

## How it works

```mermaid
flowchart LR
    Q[Question and<br/>chosen pages] --> R[Search<br/>top 8 passages]
    R --> G{Evidence for<br/>every part?}
    G -->|yes| A[Write short claims]
    A --> V[Server checks<br/>every quote]
    V --> S[Cited answer]
    G -->|no| N[Decline and<br/>name the gap]
```

1. **Search only the chosen pages.** PostgreSQL ranks passages by meaning, keywords and exact identifiers, then merges the three lists. The page filter runs before ranking, and a test removes it on purpose to prove a leak would be caught.
2. **Check the evidence.** Gemini matches each part of the question to numbered source lines. If any part has no support, the app declines the whole question.
3. **Write and verify.** Gemini turns the chosen lines into short claims. The server checks that each quote matches the saved page, version and position before anything is sent.

| Part | Built with |
| --- | --- |
| API and workflow | Python, FastAPI, LangGraph, Pydantic |
| Search | PostgreSQL, pgvector, Gemini embeddings |
| AI models | Gemini 3.5 Flash-Lite for checking and writing |
| Website | Next.js, React, TypeScript, Tailwind CSS |
| Testing | pytest, Vitest, Playwright, GitHub Actions |

## Run it yourself

The demo needs only [Node 24](https://nodejs.org). These commands use PowerShell.

```powershell
git clone https://github.com/GitRohanM/sourcebound
cd sourcebound/apps/web
npm ci
npm run build
npm run preview
```

Then open <http://127.0.0.1:4173>. To run the API or the database checks, see [Run Sourcebound yourself](docs/running.md).

## Find your way around

| Folder | What's inside |
| --- | --- |
| [apps/api](apps/api) | The API, the question workflow and the evidence checks |
| [apps/web](apps/web) | The website and its browser tests |
| [retrieval](retrieval) and [ingestion](ingestion) | Search, and importing the FastAPI pages |
| [evals](evals) | The tests. Questions, reviews and results are in [data](evals/data) |
| [supabase](supabase) | Database setup and permission checks |
| [docs](docs) | [Running it](docs/running.md), [testing](docs/evaluation.md), [the private version](docs/private-version.md) and [how it was built](docs/history.md) |

## Limits

- It covers 20 tutorial pages from one saved version of the FastAPI docs, so today's docs may differ.
- An exact quote proves where the text came from, not that it supports the claim. That still needs a person.
- The final test is small, and its questions have been used now. Measuring a changed version fairly needs new ones.

## License

[MIT](LICENSE). The included FastAPI documentation has its own [MIT license](fixtures/FASTAPI-LICENSE).
