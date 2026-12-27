import report from "../../public/benchmarks/development.json";
import { developmentReport } from "../lib/benchmark";

const labels = {
  A: "Hybrid search",
  B: "With grading",
  C: "With grading and retry",
} as const;

function duration(value: number | null) {
  return value === null ? "—" : value.toFixed(1) + " ms";
}

export default function Comparison() {
  const parsed = developmentReport.safeParse(report);
  if (!parsed.success) return <aside>Comparison data unavailable.</aside>;
  const { run, cases, approved_labels, decision, variants, comparisons } = parsed.data;
  const offline = run.config.generator === "extractive-v1";
  const delta = comparisons.B_to_C;
  return (
    <article aria-labelledby="comparison">
      <div className="eyebrow">
        <span className="label">Development {run.stage === "pilot" ? "pilot" : "comparison"}</span>
        <span className="policy">Retry {decision.retry ? "recommended" : "off by default"}</span>
      </div>
      <h2 id="comparison">What does a second search cost?</h2>
      <p>Method C ran a second search on {variants.C.retries} of {cases} questions.
        {" "}{delta.changed === 0 ? "No answer or refusal changed." :
          `The output changed on ${delta.changed} questions.`}
        {" "}{offline ? "The offline fixture made no provider calls." : "Provider fallback was disabled."}</p>
      <table>
        <caption>Time to final event · {cases} runs per method · {run.config.timing} connections</caption>
        <thead><tr>
          <th scope="col">Method</th><th scope="col">Retries</th>
          <th scope="col">Median</th><th scope="col">p95</th>
        </tr></thead>
        <tbody>{(["A", "B", "C"] as const).map((key) => {
          const m = variants[key];
          return <tr key={key}>
            <th scope="row"><span className="key">{key}</span>{labels[key]}</th>
            <td>{m.retries}</td><td>{duration(m.terminal_ms.p50)}</td>
            <td>{duration(m.terminal_ms.p95)}</td>
          </tr>;
        })}</tbody>
      </table>
      <p className="difference">Median time difference between C and B on the same question
        {" "}<strong>{(delta.added_terminal_ms.p50 ?? 0) > 0 ? "+" : ""}{duration(delta.added_terminal_ms.p50)}</strong>
      </p>
      <aside>
        <strong>{approved_labels} of {cases} labels approved</strong>
        <p>{approved_labels === 0 ? "Answer quality is pending human review." :
          "Only approved labels contribute to quality scores."}
          {cases === 5 && " With five runs, p95 is the slowest observed time."}</p>
      </aside>
      <a href="/benchmarks/development.json" download>Download report (JSON)</a>
    </article>
  );
}
