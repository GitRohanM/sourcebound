import { existsSync, readFileSync } from "node:fs";
import { benchmark } from "@/split";
import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { semantic } from "@/lib/benchmark";
import { recordedScore } from "@/lib/examples";
import Dashboard from "./dashboard";

export const metadata = { title: "Benchmarks" };

function retrieval() {
  // Real Gemini embeddings. The word-hash baseline only guards against regressions in CI.
  const { methods } = semantic.parse(JSON.parse(readFileSync("../../evals/semantic.json", "utf8")));
  return (["lexical", "hybrid", "vector"] as const).map(name => {
    const { overall: m } = methods[name];
    return { name, first: m.section_recall_at_8 * 100, second: m.complete_coverage_at_8 * 100, count: m.complete_count };
  });
}

const score = recordedScore();
const total = score.answerable + score.unanswerable;
const person = score.answers_checked_by === "person";

const population = <table>
  <caption>Development questions guide changes. Held-out questions stay sealed until the configuration is fixed.</caption>
  <thead><tr><th scope="col">Type</th><th scope="col">Development</th><th scope="col">Held out</th><th scope="col">Total</th></tr></thead>
  <tbody>{benchmark.rows.map(r => <tr key={r.label}><th scope="row">{r.label}</th>
    <td>{r.development}</td><td>{r.heldout}</td><td>{r.total}</td></tr>)}</tbody>
  <tfoot><tr><th scope="row">All questions</th><td>{benchmark.development}</td>
    <td>{benchmark.heldout}</td><td>{benchmark.total}</td></tr></tfoot>
</table>;

export default function Page() {
  return <div className="frame work reports">
    <h1>Benchmarks</h1>
    <p className="intro">What testing showed, and what changed because of it. These are small
      tests{score.labels_checked_by === "ai" && ", and so far only an AI has checked the expected answers"}. Read them
      as evidence, not proof.</p>
    <section>
      <h2>{score.correct.length} of {total} real answers {person ? "were right" : "passed an AI check"}</h2>
      <p>The {total} questions were fixed before the run, and Gemini was asked each one once. {person
        ? "I compared every answer with its quotes by hand. Four wrong answers were mixed in to test my attention, and the review only counted once I’d found them all."
        : "Another AI, Claude, compared every answer with its quotes. No person has checked them yet, so this score is provisional."} {score.errors === 1 ? "One question failed" : score.errors + " questions failed"} before getting
        an answer, and {score.errors === 1 ? "it counts" : "they count"} as wrong.</p>
      <dl className="facts mt-4">
        <div><dt>{person ? "Answered correctly" : "Answers that passed"}</dt><dd>{score.answered} of {score.answerable} the docs can answer</dd></div>
        <div><dt>{person ? "Declined correctly" : "Refusals that passed"}</dt><dd>{score.declined} of {score.unanswerable} the docs can’t answer</dd></div>
        <div><dt>Typical time</dt><dd>{(score.median_ms / 1000).toFixed(1)} seconds, in a local test run</dd></div>
      </dl>
      <Link className="link mt-4" href="/chat/">Read the answers <ArrowRight size={16} /></Link>
    </section>
    <Dashboard hasFinal={existsSync("public/benchmarks/final.json")} methods={retrieval()} split={population}>
      <section>
        <h2>Search stays inside the pages you pick</h2>
        <p>Across 120 test searches, nothing came back from a page outside the selection. To make sure the test
          would notice a leak, the page filter was removed on purpose. Question D31 then pulled in text from the
          wrong pages and the test failed, as it should. Every change to the code repeats both checks.</p>
      </section>
    </Dashboard>
  </div>;
}
