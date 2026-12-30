import { readFileSync } from "node:fs";
import { benchmark } from "@/split";
import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { developmentReport, recovery, semantic } from "@/lib/benchmark";
import { finalScore, recordedScore } from "@/lib/examples";
import { Tested } from "@/components/tested";
import Dashboard from "./dashboard";

export const metadata = { title: "Benchmarks" };

function retrieval() {
  // Real Gemini embeddings. The word-hash baseline only guards against regressions in CI.
  const { methods } = semantic.parse(JSON.parse(readFileSync("../../evals/data/semantic.json", "utf8")));
  return (["lexical", "hybrid", "vector"] as const).map(name => {
    const { overall: m } = methods[name];
    return { name, first: m.section_recall_at_8 * 100, second: m.complete_coverage_at_8 * 100, count: m.complete_count };
  });
}

const final = finalScore();
const score = recordedScore();
const total = score.answerable + score.unanswerable;
const person = score.answers_checked_by === "person";
// The older record has no commit. The final test only started because the app still matched this recording.
const sameApp = !score.commit && final.recording === score.run_id;

const read = (path: string): unknown => JSON.parse(readFileSync(path, "utf8"));
const methods = retrieval();
const offline = developmentReport.parse(read("public/benchmarks/development.json"));
const rescued = recovery(offline, "B_to_C");
const labels = score.labels_checked_by === "ai" ? "an AI" : "a person";
// These two misses are explained in words, so the words have to match the saved scores.
const saved = read("../../evals/data/semantic.json") as { methods: { hybrid: { missing_sections: object } } };
const explained = Object.keys(saved.methods.hybrid.missing_sections).join() === "D24,D30";

const tests = [
  { name: "Final test", href: "#final-title", value: final.right, total: final.asked,
    asks: "Does the app handle questions it was never built around?",
    facts: ["Checked by a person, with an AI’s help", "Gemini 3.5 Flash-Lite",
      (final.historical ? "Earlier version " : "Current version ") + final.commit.slice(0, 7)],
    limit: "Small, and its questions are used up." },
  { name: "Earlier recording", href: "#recorded-title", value: score.correct.length, total,
    asks: "Does it handle questions that helped shape it?",
    facts: [person ? "Answers checked by a person" : "Answers checked by an AI", "Expected answers checked by " + labels,
      "Gemini 3.5 Flash-Lite", score.historical ? "Earlier version" : "Current version"],
    limit: "An easier test, because the app was built around these." },
  { name: "Search", href: "#search-title", value: methods.find(m => m.name === "hybrid")!.count, total: 30,
    asks: "Do the first eight results hold everything needed?",
    facts: ["Expected answers checked by " + labels, "Gemini Embedding 2", "Current version, repeated on every change"],
    limit: "Says nothing about the written answer." },
  ...rescued ? [{ name: "Second search", href: "#second-title", value: rescued.count, total: rescued.total,
    asks: "Does searching again rescue questions it wrongly declined?",
    facts: [offline.cases + " questions, offline", "Simple text matching, not Gemini", "Earlier version " + offline.run.commit.slice(0, 7)],
    limit: "Shows how the step behaves, not how good answers are." }] : [],
];

const population = <table>
  <caption>Development questions guided changes. Held-out questions stayed sealed until the final test.</caption>
  <thead><tr><th scope="col">Type</th><th scope="col">Development</th><th scope="col">Held out</th><th scope="col">Total</th></tr></thead>
  <tbody>{benchmark.rows.map(r => <tr key={r.label}><th scope="row">{r.label}</th>
    <td>{r.development}</td><td>{r.heldout}</td><td>{r.total}</td></tr>)}</tbody>
  <tfoot><tr><th scope="row">All questions</th><td>{benchmark.development}</td>
    <td>{benchmark.heldout}</td><td>{benchmark.total}</td></tr></tfoot>
</table>;

export default function Page() {
  return <div className="frame work reports">
    <h1>Benchmarks</h1>
    <p className="intro">What testing showed, and what changed because of it. These are small tests, so read them
      as evidence, not proof.</p>
    <section aria-labelledby="tests-title" className="ledger">
      <h2 id="tests-title">Four tests, four different questions</h2>
      <p>These scores can’t be added up or compared with each other. Each one measures something else.</p>
      <ul>{tests.map(test => <li key={test.name}>
        <p className="ledger-score"><strong>{test.value}</strong> of {test.total}</p>
        <div>
          <h3><a href={test.href}>{test.name}</a></h3>
          <p>{test.asks}</p>
          <ul>{test.facts.map(fact => <li key={fact}>{fact}</li>)}</ul>
          <p className="ledger-limit">{test.limit}</p>
        </div>
      </li>)}</ul>
    </section>
    <section aria-labelledby="final-title">
      <h2 id="final-title">Final test: {final.right} of {final.asked} handled correctly</h2>
      <Tested commit={final.commit} historical={final.historical} />
      <p>These questions stayed sealed while I built the app, so they couldn’t shape it. Once the code was frozen,
        Gemini was asked each one once. Every reply the app gave was right. The other two questions got no reply,
        because a request to Gemini failed and the app didn’t try again. They count as wrong.</p>
      {final.historical && <p className="mt-4">The app has changed since then, so this score describes that version,
        not today’s. The questions have been used, so testing today’s version fairly needs new ones.</p>}
      <dl className="facts mt-4">
        <div><dt>Answered correctly</dt><dd>{final.answered} of {final.answerable} the docs can answer</dd></div>
        <div><dt>Declined correctly</dt><dd>{final.declined} of {final.unanswerable} the docs can’t answer</dd></div>
        <div><dt>Typical time</dt><dd>{(final.median_ms / 1000).toFixed(1)} seconds, in a local test run</dd></div>
      </dl>
      <p className="mt-4">I checked the expected answers before the run and the app’s replies after it. Claude, an AI,
        explained the technical parts in plain words. Each time, four wrong answers were mixed in to test my attention.
        Among the expected answers I found two, and Claude pointed out the other two. Among the replies I found all four.</p>
    </section>
    <section aria-labelledby="recorded-title">
      <h2 id="recorded-title">Earlier recording: {score.correct.length} of {total} {person ? "handled correctly" : "passed an AI check"}</h2>
      {score.commit && <Tested commit={score.commit} historical={score.historical} />}
      <p>These questions helped shape the app, and the demo replays the ones it got right. They were chosen before the
        run, and Gemini was asked each one once. {person
        ? "I compared every answer with its quotes by hand, with four wrong ones mixed in here too."
        : "Another AI, Claude, compared every answer with its quotes. No person has checked them yet, so this score is provisional."} {score.errors === 1 ? "One question failed" : score.errors + " questions failed"} before getting
        an answer, and {score.errors === 1 ? "it counts" : "they count"} as wrong.{score.labels_checked_by === "ai" && " So far only an AI has checked the expected answers for this test and the ones below."}{sameApp && score.historical && " This is the same earlier version of the app as in the final test."}</p>
      <dl className="facts mt-4">
        <div><dt>{person ? "Answered correctly" : "Answers that passed"}</dt><dd>{score.answered} of {score.answerable} the docs can answer</dd></div>
        <div><dt>{person ? "Declined correctly" : "Refusals that passed"}</dt><dd>{score.declined} of {score.unanswerable} the docs can’t answer</dd></div>
        <div><dt>Typical time</dt><dd>{(score.median_ms / 1000).toFixed(1)} seconds, in a local test run</dd></div>
      </dl>
      <Link className="link mt-4" href="/chat/">Read the answers <ArrowRight size={16} /></Link>
    </section>
    <Dashboard methods={methods} population={population} explained={explained}>
      <section>
        <h2>Search stays inside the pages you pick</h2>
        <p>Across 120 test searches, nothing came back from a page outside the selection. To make sure the test
          would notice a leak, the page filter was removed on purpose. Question D31 then pulled in text from the
          wrong pages and the test failed, as it should. Every change to the code repeats both checks.</p>
      </section>
    </Dashboard>
  </div>;
}
