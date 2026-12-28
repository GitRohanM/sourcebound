"use client";

import dynamic from "next/dynamic";
import { Download } from "lucide-react";
import { useEffect, useState } from "react";
import { compatible, developmentReport, finalReport, recovery, type Development, type Final } from "@/lib/benchmark";
import { Switcher } from "@/components/ui/tabs";

const Chart = dynamic(() => import("./chart"), { ssr: false });
const names = { A: "Hybrid search", B: "With grading", C: "With grading and retry" } as const;
type Variant = keyof typeof names;
type Methods = { name: string; first: number; second: number; count: number }[];
const ms = (value: number | null) => value === null ? "—" : value.toFixed(1) + " ms";
const ratio = (f?: { count: number; total: number } | null) => f?.total
  ? (100 * f.count / f.total).toFixed(1) + "% (" + f.count + "/" + f.total + ")" : "—";
const methodsByName = { vector: "Vector", lexical: "Keyword", hybrid: "Hybrid" };
const reasons = {
  pilot_only: "Pilot sample only", fixture_only: "Offline test only", labels_pending: "Labels pending",
  audits_pending: "Answer audits pending", missing_usage: "Token usage unavailable",
  no_net_recovery: "No net gain in complete answers", new_unsupported: "New unsupported content or overturned refusal",
  over_budget: "Over the configured limits", no_budget: "No retry budget", service_failure: "Service failure",
};

function Comparison({ report }: { report: Development }) {
  const [pair, select] = useState<keyof Development["comparisons"]>("B_to_C");
  const { variants, cases, decision } = report;
  const delta = report.comparisons[pair];
  const change = delta.added_terminal_ms.p50;
  return <>
    <div className="outcome-bars">
      {(["A", "B", "C"] as const).map(key => {
        const m = variants[key];
        const parts = [m.answered, m.abstained, m.clarification, m.service_errors];
        return <div key={key}>
          <div className="flex flex-wrap justify-between gap-x-4">
            <strong>{key} · {names[key]}</strong>
            <span className="outcome-counts"><span>{m.answered} answered</span> · <span>{m.abstained} declined</span>
              {!!m.clarification && " · " + m.clarification + " clarifications"}
              {!!m.service_errors && " · " + m.service_errors + " errors"}</span>
          </div>
          <div className="outcome-track" aria-hidden="true">
            {parts.map((n, i) => <span key={i} style={{ width: (100 * n / cases) + "%" }} />)}
          </div>
        </div>;
      })}
    </div>
    <p className="text-sm">These counts show when each method answered. Correctness needs a separate review.</p>
    <div className="pair-comparison">
      <Switcher label="Compare steps" options={[["A_to_B","Add grading"],["B_to_C","Add retry"]]}
        heading={<h3>What changed?</h3>} value={pair} onChange={select}>
        <p>{pair === "B_to_C" ? "B → C · Method C repeated the search on " + variants.C.retries + " of " + cases + " questions."
          : "A → B · Method B checked the evidence before answering."} We compare the two outputs for each question.</p>
        <dl className="pair-stats">
          <div><dt>Outputs changed</dt><dd>{delta.changed} / {cases}</dd></div>
          <div><dt>Median time change</dt><dd>{change !== null && change > 0 && "+"}{ms(change)}</dd></div>
          <div><dt>Answers recovered</dt><dd>{ratio(recovery(report, pair))}</dd></div>
          <div><dt>Complete answers lost</dt><dd>{delta.lost ?? "—"}</dd></div>
        </dl>
        <details><summary>How to read these changes</summary>
          <p>A recovery is a complete, supported answer to a question the earlier method wrongly declined.
            The rate uses all such mistaken refusals as its denominator. A dash means review is pending or there were no eligible cases.</p>
          <p>{delta.audited_changes} of {delta.changed} changed outputs audited · {delta.extra_calls} additional provider calls
            {" · "}p95 time change {ms(delta.added_terminal_ms.p95)}</p>
        </details>
      </Switcher>
    </div>
    <p className="mt-4"><strong>Corrective search {decision.retry ? "recommended" : "off by default"}</strong>
      {decision.reasons.length > 0 && <span className="block text-sm">{decision.reasons.map(r => reasons[r]).join(" · ")}</span>}</p>
  </>;
}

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
  const { run, cases, approved_labels, variants } = report;
  const keys = Object.keys(variants) as Variant[];
  const [variant, select] = useState<Variant>(keys.includes("B") ? "B" : "C");
  const measures = variants as Partial<Development["variants"]>;
  const metric = measures[variant]!;
  const rows = keys.map(key => ({
    name: key, first: measures[key]!.terminal_ms.p50, second: measures[key]!.terminal_ms.p95,
  }));
  return <>
    <section>
      <h2>{run.config.generator === "extractive-v1" ? "Offline fixture" : "Saved provider run"}
        {run.stage === "pilot" && " pilot"} · {cases} questions</h2>
      <p>Revision <code>{run.config.corpus.slice(0, 12)}</code> · {run.config.timing} connections · {approved_labels} of {cases} labels approved</p>
      {report.split === "development" && <Comparison report={report} />}
    </section>
    <section>
      <h2>Response time</h2>
      {run.config.generator === "extractive-v1" && <p>These local timings exclude live model calls and network delays.</p>}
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
      <p>{metric.audited} of {cases} outputs audited. {approved_labels === 0 && "Answer quality is pending human review. "}
        Citation checks verify the quoted text. Reviewers judge whether that text supports the claim.</p>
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
      <p>Recall averages the fraction of required sections found per question. Coverage counts questions where the first eight passages include every required section.</p>
      {!methods.length ? <p className="mt-3">Pending a reviewed offline baseline for all 30 answerable cases.</p> :
        <Chart rows={methods.map(row => ({ ...row, name: methodsByName[row.name as keyof typeof methodsByName] }))}
          labels={["Section recall", "Complete coverage"]} percent />}
      <table><caption>Offline retrieval · 30 answerable development questions</caption>
        <thead><tr><th scope="col">Method</th><th scope="col">Recall@8</th><th scope="col">Coverage@8</th></tr></thead>
        <tbody>{Object.entries(methodsByName).map(([name, title]) => {
          const row = methods.find(m => m.name === name);
          return <tr key={name}><th scope="row">{title}</th>
            <td>{row ? row.first.toFixed(1) + "%" : "Pending"}</td>
            <td>{row ? ratio({ count: row.count, total: 30 }) : "Pending"}</td></tr>;
        })}</tbody>
      </table>
      <details><summary>Regression example · page selection</summary>
        <p>Removing the page filter in a rollback-only test let case D31 retrieve outside the selection. Restoring the filter before ranking produced zero leaks across 120 searches.</p>
      </details>
    </section>}
  </>;
}
