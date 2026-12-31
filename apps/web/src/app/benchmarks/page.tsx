import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { benchmark } from "@/split";
import Link from "next/link";
import { ArrowRight, Download } from "lucide-react";
import { developmentReport, recovery, searchReviewer, semantic } from "@/lib/benchmark";
import { finalScore, recordedScore } from "@/lib/examples";
import { by, ms, ratio } from "@/lib/wording";
import { Tested } from "@/components/tested";
import { Chart, Comparison, Measurements, RawNumbers } from "./dashboard";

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
// The older record has no commit. The final test only started because the app still matched this recording.
const sameApp = !score.commit && final.recording === score.run_id;

const read = (path: string): unknown => JSON.parse(readFileSync(path, "utf8"));
const methods = retrieval();
const source = readFileSync("public/benchmarks/development.json");
const offline = developmentReport.parse(JSON.parse(source.toString("utf8")));
const integrity = "sha256-" + createHash("sha256").update(source).digest("base64");
const rescued = recovery(offline, "B_to_C");
// These two misses are explained in words, so the words have to match the saved scores.
const saved = read("../../evals/data/semantic.json") as { methods: { hybrid: { missing_sections: object } } };
const explained = Object.keys(saved.methods.hybrid.missing_sections).join() === "D24,D30";

const tests = [
  { name: "Final test", href: "#final-title", value: final.right, total: final.asked,
    asks: "Does the app handle questions it was never built around?",
    facts: [final.words.reviewer, "Gemini 3.5 Flash-Lite",
      (final.historical ? "Earlier version " : "Current version ") + final.commit.slice(0, 7)],
    limit: "Small, and its questions are used up." },
  { name: score.words.title, href: "#recorded-title", value: score.correct.length, total,
    asks: "Does it handle questions that helped shape it?",
    facts: ["Answers checked by " + by[score.answers_checked_by], "Expected answers checked by " + by[score.labels_checked_by],
      "Gemini 3.5 Flash-Lite", score.historical ? "Earlier version" : "Current version"],
    limit: "An easier test, because the app was built around these." },
  { name: "Search", href: "#search-title", value: methods.find(m => m.name === "hybrid")!.count, total: 30,
    asks: "Do the first eight results hold everything needed?",
    facts: ["Expected answers checked by " + by[searchReviewer], "Gemini Embedding 2", "Current version, repeated on every change"],
    limit: "Says nothing about the written answer." },
  ...rescued ? [{ name: "Second search", href: "#second-title", value: rescued.count, total: rescued.total,
    asks: "Does searching again rescue questions it wrongly declined?",
    facts: [offline.cases + " questions, offline", "Simple text matching, not Gemini", "Earlier version " + offline.run.commit.slice(0, 7)],
    limit: "Shows how the step behaves, not how good answers are." }] : [],
];

const methodsByName = { vector: "Gemini only", lexical: "Keywords only", hybrid: "Both combined" };
const { run } = offline;
const scripted = run.config.generator === "extractive-v1";

const population = <table>
  <caption>Development questions guided changes. Held-out questions stayed sealed until the final test.</caption>
  <thead><tr><th scope="col">Type</th><th scope="col">Development</th><th scope="col">Held out</th><th scope="col">Total</th></tr></thead>
  <tbody>{benchmark.rows.map(r => <tr key={r.label}><th scope="row">{r.label}</th>
    <td>{r.development}</td><td>{r.heldout}</td><td>{r.total}</td></tr>)}</tbody>
  <tfoot><tr><th scope="row">All questions</th><td>{benchmark.development}</td>
    <td>{benchmark.heldout}</td><td>{benchmark.total}</td></tr></tfoot>
</table>;

// Everything here comes from the saved files at build time, so it shows without JavaScript. The ledger
// above links to both sections, and they have to exist before any chart does.
function Retrieval() {
  const found = (name: string) => methods.find(m => m.name === name)!.count;
  return <section aria-labelledby="search-title">
    <h2 id="search-title">{found("vector") > found("lexical") ? "Gemini search beat keywords" : "Gemini search didn’t beat keywords"}</h2>
    <p>This test looks at whether the first eight results hold everything needed to answer each of 30 questions. Gemini search did
      for {found("vector")}, keywords for {found("lexical")}. The app combines both and managed {found("hybrid")}.</p>
    <p className="mt-3">{found("vector") > found("hybrid") ? "Combining them came out slightly behind Gemini alone. A gap this small could be chance, so the app still uses both: keywords catch exact names."
      : "Combining them did at least as well as either one alone."}</p>
    <Chart rows={methods.map(row => ({ ...row, name: methodsByName[row.name] }))}
      labels={["Average share found", "Questions with everything found"]} percent />
    <table><caption>Top eight results · 30 answerable development questions</caption>
      <thead><tr><th scope="col">Search</th><th scope="col">Recall@8</th><th scope="col">Everything found</th></tr></thead>
      <tbody>{methods.map(row => <tr key={row.name}>
        <th scope="row">{methodsByName[row.name]}</th>
        <td>{row.first.toFixed(1)}%</td><td>{ratio({ count: row.count, total: 30 })}</td></tr>)}</tbody>
    </table>
    {explained && <details><summary>The two questions the combined search missed</summary>
      <p>Both need two sections, and only one made the first eight.</p>
      <ul className="misses">
        <li><strong>D24 asks for two web addresses.</strong> The missing section was second by meaning but only
          thirteenth by keywords, so the combined list put it ninth.</li>
        <li><strong>D30 asks for a number limit and a text pattern.</strong> The missing section was ninth by
          meaning, and keywords didn’t find it at all.</li>
      </ul>
      <p>In an offline trial, counting meaning more than keywords fixed the first one and lost nothing. The app doesn’t
        do that yet, because one question isn’t much to go on.</p>
    </details>}
  </section>;
}

function SecondSearch() {
  return <section aria-labelledby="second-title">
    <h2 id="second-title">{offline.decision.retry ? "When a second search helps" : "A second search didn’t help"}</h2>
    <p>If the first search missed part of a question, the app could search once more for just that part.
      It did so on {offline.variants.C.retries} of {offline.cases} questions and
      changed {offline.comparisons.B_to_C.changed || "none"} of the results.{rescued && <> It
      rescued {rescued.count || "none"} of the {rescued.total} questions the app had wrongly declined.</>} The median cost
      was {ms(offline.comparisons.B_to_C.added_terminal_ms.p50)} per question
      {offline.decision.retry ? "." : ", so it stays off."}</p>
    {scripted && <p className="mt-3">This one was an offline test. Simple text matching stood in for Gemini, so it
      shows how the step behaves, not how good Gemini’s answers are.</p>}
    <p className="mt-3">A second search is not the same as asking Gemini again after a failed request. This test says
      nothing about that.</p>
    <Comparison />
  </section>;
}

export default function Page() {
  return <div className="frame work reports">
    <h1>Benchmarks</h1>
    <p className="intro">What testing showed, and what changed because of it. These are small tests, so read them
      as evidence, not proof.</p>
    <section aria-labelledby="tests-title" className="ledger">
      <h2 id="tests-title">{tests.length === 4 ? "Four tests, four" : "Three tests, three"} different questions</h2>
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
        Gemini was asked each one once. {final.words.outcome}</p>
      {final.historical && <p className="mt-4">The app has changed since then, so this score describes that version,
        not today’s. The questions have been used, so testing today’s version fairly needs new ones.</p>}
      <dl className="facts mt-4">
        <div><dt>Answered correctly</dt><dd>{final.answered} of {final.answerable} the docs can answer</dd></div>
        <div><dt>Declined correctly</dt><dd>{final.declined} of {final.unanswerable} the docs can’t answer</dd></div>
        <div><dt>Typical time</dt><dd>{(final.median_ms / 1000).toFixed(1)} seconds, in a local test run</dd></div>
      </dl>
      <p className="mt-4">{final.words.review}</p>
    </section>
    <section aria-labelledby="recorded-title">
      <h2 id="recorded-title">{score.words.title}: {score.correct.length} of {total} {score.words.verdict}</h2>
      {score.commit && <Tested commit={score.commit} historical={score.historical} />}
      <p>These questions helped shape the app, and the demo replays the ones it got right. They were chosen before the
        run, and Gemini was asked each one once. {score.words.review} {score.words.outcome} {score.words.labels}{sameApp && score.historical && " This is the same earlier version of the app as in the final test."}</p>
      <dl className="facts mt-4">
        <div><dt>{score.words.answered}</dt><dd>{score.answered} of {score.answerable} the docs can answer</dd></div>
        <div><dt>{score.words.declined}</dt><dd>{score.declined} of {score.unanswerable} the docs can’t answer</dd></div>
        <div><dt>Typical time</dt><dd>{(score.median_ms / 1000).toFixed(1)} seconds, in a local test run</dd></div>
      </dl>
      <Link className="link mt-4" href="/chat/">Read the answers <ArrowRight size={16} /></Link>
    </section>
    <noscript>
      <style>{".needs-script { display: none }"}</style>
      <div className="notice"><p>The charts need JavaScript. You can
        also <a className="link" href="/benchmarks/development.json">download the numbers</a>.</p></div>
    </noscript>
    <Retrieval />
    <Measurements run={run.id} integrity={integrity}>
      <SecondSearch />
      <section>
        <h2>Search stays inside the pages you pick</h2>
        <p>Across 120 test searches, nothing came back from a page outside the selection. To make sure the test
          would notice a leak, the page filter was removed on purpose. Question D31 then pulled in text from the
          wrong pages and the test failed, as it should. Every change to the code repeats both checks.</p>
      </section>
      <section>
        <h2>Methods and raw numbers</h2>
        <details><summary>How the questions are split</summary>{population}</details>
        <RawNumbers />
        <p className="my-4 text-sm">{scripted ? "Offline test" : "Saved provider run"}{run.stage === "pilot" && " pilot"}
          {" · "}{run.config.timing} connections · Docs snapshot <code>{run.config.corpus.slice(0, 12)}</code>
          {" · "}Run <code>{run.id.slice(0, 12)}</code> · Commit <code>{run.commit.slice(0, 10)}</code>{run.dirty && " with local changes"}</p>
        <a className="link" href="/benchmarks/development.json" download>
          <Download size={16} /> Download report (JSON)</a>
      </section>
    </Measurements>
  </div>;
}
