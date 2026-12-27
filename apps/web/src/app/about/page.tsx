import Link from "next/link";
import { ExternalLink } from "lucide-react";

export const metadata = { title: "About" };

export default function Page() {
  return <article className="frame work prose">
    <h1>About Sourcebound</h1>
    <p className="intro">Sourcebound answers questions about the English FastAPI tutorial. You choose the pages, and each citation opens the text saved when the answer was created.</p>
    <h2>How it finds evidence</h2>
    <p>PostgreSQL combines vector similarity, keyword search and exact symbol matching. Each branch filters by page and revision before picking candidates. The grader checks whether those passages cover every part of your question.</p>
    <p>A second search can target missing details. It stays off by default while the <Link href="/benchmarks/">development results</Link> await review. The <Link href="/architecture/">recorded walkthrough</Link> enables it to show what happens when a page is missing.</p>
    <h2>What can go wrong?</h2>
    <p>A quote can be genuine and still fail to support a claim. Compare each answer with its saved passage. Today’s documentation may have changed since the snapshot.</p>
    <p>With too little evidence, the assistant declines the combined question. A quota limit, timeout or failed grader can also prevent an answer. An interrupted stream may leave incomplete text on screen. Retry only when you choose to.</p>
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
    <p>The fixture measures workflow behavior and local latency. It cannot establish provider quality or cost. See <code>docs/phase-3.md</code> for setup and <code>docs/phase-4.md</code> for review instructions.</p>
    <a className="link" href="https://github.com/fastapi/fastapi/tree/a2041abbd9a840b67d3e0567852ac548303bbdde"
      target="_blank" rel="noreferrer">Pinned FastAPI source <ExternalLink size={16} /></a>
  </article>;
}
