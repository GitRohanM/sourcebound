"use client";

import dynamic from "next/dynamic";
import { Download } from "lucide-react";
import { useEffect, useState } from "react";
import { compatible, developmentReport, finalReport, type Development, type Final } from "@/lib/benchmark";
import { Switcher } from "@/components/ui/tabs";

const Chart = dynamic(() => import("./chart"), { ssr: false });
const names = { A: "Hybrid search", B: "With grading", C: "With grading and retry" } as const;
type Variant = keyof typeof names;
type Methods = { name: string; first: number; second: number; count: number }[];
const ms = (value: number | null) => value === null ? "—" : value.toFixed(1) + " ms";
const ratio = (f?: { count: number; total: number } | null) => f ? f.count + " / " + f.total : "—";

async function load(file: string, signal: AbortSignal): Promise<unknown> {
  const response = await fetch("/benchmarks/" + file + ".json", { signal, redirect: "error" });
  if (!response.ok) throw new Error("Report unavailable");
  return response.json();
}

export default function Dashboard({ hasFinal, methods }: { hasFinal: boolean; methods: Methods }) {
  const [split, choose] = useState<"development" | "heldout">("development");
  const [dev, setDev] = useState<Development | null>();
  const [final, setFinal] = useState<Final | null | undefined>(hasFinal ? undefined : null);
  useEffect(() => {
    // Local static files only. A missing final report must leave development usable.
    const request = new AbortController();
    load("development", request.signal).then(json => {
      const current = developmentReport.parse(json);
      setDev(current);
      if (hasFinal) load("final", request.signal).then(data => {
        const result = finalReport.parse(data);
        setFinal(compatible(current, result) ? result : null);
      }).catch(() => { if (!request.signal.aborted) setFinal(null); });
    }).catch(() => { if (!request.signal.aborted) { setDev(null); setFinal(null); } });
    return () => request.abort();
  }, [hasFinal]);

  const report = split === "development" ? dev : final;
  return <Switcher label="Benchmark split" options={[["development","Development"],["heldout","Held out"]]}
      bar="mt-7" value={split} onChange={choose}>
    {report === undefined ? <p role="status" className="my-8">Loading saved measurements…</p> :
      !report ? <p role="status" className="notice">{split === "heldout"
        ? "No matching held-out report has been published. The 20 questions are reserved for final testing."
        : "No valid development report is available for this snapshot."}</p> :
        <Results key={split} report={report} methods={methods} />}
  </Switcher>;
}

function Results({ report, methods }: { report: Development | Final; methods: Methods }) {
  const { run, cases, approved_labels, variants, decision } = report;
  const keys = Object.keys(variants) as Variant[];
  const [variant, select] = useState<Variant>(keys.includes("B") ? "B" : "C");
  const measures = variants as Partial<Development["variants"]>;
  const metric = measures[variant]!;
  const delta = report.split === "development" ? report.comparisons.B_to_C : null;
  const rows = keys.map(key => ({
    name: key, first: measures[key]!.terminal_ms.p50, second: measures[key]!.terminal_ms.p95,
  }));
  return <>
    <section>
      <h2>{run.config.generator === "extractive-v1" ? "Offline fixture" : "Saved provider run"}
        {run.stage === "pilot" && " pilot"} · {cases} questions</h2>
      <p>Revision <code>{run.config.corpus.slice(0, 12)}</code> · {run.config.timing} connections · {approved_labels} of {cases} labels approved</p>
      {delta && <div className="notice"><div>
        <strong>Corrective search {decision.retry ? "recommended" : "off by default"}</strong>
        <p>Method C retried {measures.C!.retries} of {cases} questions. {delta.changed} outputs changed.
          The median paired time difference was {ms(delta.added_terminal_ms.p50)}.</p>
        {!approved_labels && <p>Answer quality is pending human review.{run.config.generator === "extractive-v1" && " The fixture cannot establish live costs."}</p>}
      </div></div>}
      <Chart rows={rows} labels={["Median", "95th percentile"]} />
      <table>
        <caption>Time to final event · {cases} samples per method</caption>
        <thead><tr><th scope="col">Method</th><th scope="col">Retries</th><th scope="col">Median</th><th scope="col">p95</th></tr></thead>
        <tbody>{keys.map(key => {
          const m = measures[key]!;
          return <tr key={key}><th scope="row">{key} · {names[key]}</th><td>{m.retries}</td>
            <td>{ms(m.terminal_ms.p50)}</td><td>{ms(m.terminal_ms.p95)}</td></tr>;
        })}</tbody>
      </table>
    </section>
    <section>
      <Switcher label="Variant" options={keys.map(k => [k, "Method " + k] as const)}
        heading={<h2>Outcomes and usage</h2>} value={variant} onChange={select}>
      <h3>{names[variant]} · {cases} questions</h3>
      <dl className="facts">
        {[
          ["Answers", metric.answered], ["Abstentions", metric.abstained],
          ["Clarifications", metric.clarification], ["Service errors", metric.service_errors],
          ["Valid citations", ratio(metric.scores?.valid_citations)], ["Supported claims", ratio(metric.scores?.supported_claims)],
          ["Required facts", ratio(metric.scores?.required_facts)], ["Correct refusals", ratio(metric.scores?.correct_refusals)],
          ["False refusals", ratio(metric.scores?.false_refusals)], ["Provider calls per question", (metric.provider_calls / cases).toFixed(2)],
          ["Tokens per question", metric.tokens === null ? "—" : (metric.tokens / cases).toFixed(2)],
          ["First claim median (" + metric.first_claim_ms.n + " samples)", ms(metric.first_claim_ms.p50)],
        ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
      </dl>
      </Switcher>
      <p className="my-4 text-sm">A dash indicates an unmeasured or unreviewed result. Run <code>{run.id.slice(0,12)}</code>
        {" · "}Commit <code>{run.commit.slice(0, 10)}</code>{run.dirty && " with local changes"}</p>
      <a className="link" href={report.split === "development" ? "/benchmarks/development.json" : "/benchmarks/final.json"} download>
        <Download size={16} /> Download report (JSON)</a>
    </section>
    {report.split === "development" && <section>
      <h2>Retrieval quality</h2>
      {!methods.length ? <p>Section recall and complete coverage are unavailable until the 30 answerable development cases have a reviewed baseline.</p> : <>
        <Chart rows={methods} labels={["Section recall", "Complete coverage"]} percent />
        <table><caption>Top eight passages · 30 answerable questions</caption>
          <thead><tr><th scope="col">Method</th><th scope="col">Recall</th><th scope="col">Complete coverage</th></tr></thead>
          <tbody>{methods.map(row => <tr key={row.name}><th scope="row">{row.name}</th><td>{row.first.toFixed(1)}%</td>
            <td>{row.second.toFixed(1)}% ({row.count}/30)</td></tr>)}</tbody>
        </table>
      </>}
      <details><summary>Regression example · page selection</summary>
        <p>Removing the page filter in a rollback-only test let case D31 retrieve outside the selection. Restoring the filter before ranking produced zero leaks across 120 searches.</p>
      </details>
    </section>}
  </>;
}
