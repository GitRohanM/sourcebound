import { existsSync, readFileSync } from "node:fs";
import { benchmark } from "@/split";
import { baseline } from "@/lib/benchmark";
import Dashboard from "./dashboard";

export const metadata = { title: "Benchmarks" };

function retrieval() {
  try {
    const { methods } = baseline.parse(JSON.parse(readFileSync("../../evals/baseline.json", "utf8")));
    return Object.entries(methods).map(([name, { overall: m }]) => ({
      name, first: m.section_recall_at_8 * 100, second: m.complete_coverage_at_8 * 100, count: m.complete_count,
    }));
  } catch {
    return [];
  }
}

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
    <p className="intro">What testing showed, and what I changed because of it. Answer quality with live Gemini
      isn’t measured yet. It needs recorded answers that a person has checked.</p>
    <Dashboard hasFinal={existsSync("public/benchmarks/final.json")} methods={retrieval()} split={population}>
      <section>
        <h2>Search stays inside the pages you pick</h2>
        <p>Across 120 test searches, nothing came back from a page outside the selection. To make sure the test
          would notice a leak, I removed the page filter on purpose. Question D31 then pulled in text from the
          wrong pages and the test failed, as it should. Every change to the code repeats both checks.</p>
      </section>
    </Dashboard>
  </div>;
}
