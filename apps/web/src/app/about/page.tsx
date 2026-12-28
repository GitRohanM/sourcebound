import Link from "next/link";
import { ExternalLink } from "lucide-react";

export const metadata = { title: "About" };

export default function Page() {
  return <article className="frame work prose">
    <h1>About Sourcebound</h1>
    <p className="intro">Sourcebound answers questions about the English FastAPI tutorial. You choose the pages, and each citation opens the text saved when the answer was created.</p>
    <h2>How it finds evidence</h2>
    <p>PostgreSQL combines vector similarity, keyword search and exact symbol matching. Each branch filters by page and revision before picking candidates. The grader checks whether those passages cover every part of your question.</p>
    <p>Try <Link href="/">the recorded example on the home page</Link> with both pages selected. Open the citations for <code>EventSourceResponse</code> and <code>RequestValidationError</code>. Then choose <strong>Streaming only</strong>. The remaining page explains streaming, but it cannot establish which exception handles invalid input. Sourcebound declines the combined question.</p>
    <h2>Does a second search help?</h2>
    <p>In the <Link href="/benchmarks/">first offline comparison</Link>, a second search ran on 29 of 40 questions and changed none of the decisions to answer or abstain. The median increase across all 40 questions was 15 milliseconds. We leave it off by default. The <Link href="/architecture/">recorded walkthrough</Link> shows how it works.</p>
    <h2>What can go wrong?</h2>
    <p>A quote can be genuine and still fail to support a claim. Compare each answer with its saved passage. Today’s documentation may have changed since the snapshot.</p>
    <p>In the private beta, a timeout while writing an answer can leave you with exact quotes from the selected pages. Open each quote in context. If the evidence check itself timed out, the retrieved passages may be unrelated. Check your allowance before trying again.</p>
    <h2>What stays local?</h2>
    <p>Replay runs in the browser with recorded fixture responses. Live mode sends the question, selected pages and up to four compatible previous questions to the configured API. It may use external model providers. The conversation stays in memory and clears on reload.</p>
    <h2>Reproduce the comparison</h2>
    <p>From a checkout with the fixture index published and a restricted API database login configured, run the pilot. Replace PILOT_ID with the run ID it prints.</p>
    <pre className="passage"><code>{[
      "uv sync --locked --all-extras",
      "uv run python -m evals.compare pilot",
      "uv run python -m evals.compare development --pilot PILOT_ID",
      "uv run python -m evals.compare validate",
    ].join("\n")}</code></pre>
    <p>The fixture measures workflow behavior and local latency. Accuracy still needs human review. Run <code>uv run --locked --offline python -m evals.review</code> and open <code>data/review-session.html</code> to check the 40 development cases against the saved sources. See <code>docs/launch-6.md</code> to record decisions and reproduce the retrieval scores.</p>
    <a className="link" href="https://github.com/fastapi/fastapi/tree/a2041abbd9a840b67d3e0567852ac548303bbdde"
      target="_blank" rel="noreferrer">Pinned FastAPI source <ExternalLink size={16} /></a>
  </article>;
}
