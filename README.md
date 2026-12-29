# Sourcebound

[![Checks](https://github.com/GitRohanM/sourcebound/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/GitRohanM/sourcebound/actions/workflows/checks.yml)

**An AI assistant for the FastAPI docs that has to show its evidence.** Every claim links to the exact passage behind it. If the pages you pick don't cover a question, it says what's missing instead of guessing.

**[Try the demo](https://sourcebound-theta.vercel.app)** · [Results](#results) · [How it works](#how-it-works) · [Run it](#run-it-yourself)

[![The Sourcebound home page, with a recorded Gemini answer and two numbered citations](docs/images/home.png)](https://sourcebound-theta.vercel.app)

The public site replays recorded Gemini answers, so it needs no account and makes no AI calls. The live version is private and runs on free tiers.

## Results

Twelve questions were fixed in advance, and Gemini was asked each one once. I then compared every answer with its quotes by hand. Four wrong answers were mixed in to test my attention, and the review only counted once I'd found them all.

| Recorded answers | Result |
| --- | ---: |
| **Handled correctly** | **11 of 12** |
| Answered, when the docs have the answer | 7 of 8 |
| Declined, when they don't | 4 of 4 |

One question failed at the evidence check and counts as wrong. Asked again later, it passed that check all eight times, so a brief problem at Google is the likely cause.

A second test looks at how often the first eight search results hold everything needed to answer. It covers 30 questions.

| Search | Everything found |
| --- | ---: |
| Keywords only | 22 of 30 |
| Keywords and Gemini vectors combined, used by the app | 28 of 30 |
| Gemini vectors only | 29 of 30 |

These samples are small, and so far only an AI has checked the expected answers. Read them as evidence, not proof. CI recomputes the search scores from saved vectors on every change. The [benchmarks page](https://sourcebound-theta.vercel.app/benchmarks/) has the details.

## Lessons learned

- **A second search didn't help.** Searching again was meant to fill gaps. In an offline test it ran on 29 of 40 questions and rescued none of the 19 that had been wrongly refused, so it stays off.
- **Combining searches isn't automatically better.** Gemini vectors alone edged out the combined search by one question. That could be chance, so the app still uses both: keywords catch exact names.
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

Then open <http://127.0.0.1:4173>. To run the API, the database checks or your own recordings, see [Run and operate Sourcebound](docs/running.md).

## Find your way around

| Folder | What's inside |
| --- | --- |
| [apps/api](apps/api) | The API, the question workflow and the evidence checks |
| [apps/web](apps/web) | The website and its browser tests |
| [retrieval](retrieval) and [ingestion](ingestion) | Search, and importing the FastAPI pages |
| [evals](evals) | Test questions, scoring and recorded answers |
| [supabase](supabase) | Database setup and permission checks |
| [docs](docs/running.md) | Setup guide, plus [notes from each stage](docs/history/README.md) |

## Limits

- It covers 20 tutorial pages from one saved version of the FastAPI docs, so today's docs may differ.
- An exact quote proves where the text came from, not that it supports the claim. That still needs a person.
- The test questions helped shape the project. Twenty more are kept sealed for a final test that hasn't run yet.

## License

[MIT](LICENSE). The included FastAPI documentation has its own [MIT license](fixtures/FASTAPI-LICENSE).
