"use client";

import dynamic from "next/dynamic";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { developmentReport, recovery, type Development } from "@/lib/benchmark";
import { ratio, ms } from "@/lib/wording";
import { Switcher } from "@/components/ui/tabs";

// The empty box keeps its place, so a link to a section further down still ends up in the right spot.
export const Chart = dynamic(() => import("./chart"), { ssr: false, loading: () => <div className="chart chart-wait needs-script" /> });
const names = { A: "Hybrid search", B: "With grading", C: "With a second search" } as const;
type Variant = keyof typeof names;
const reasons = {
  pilot_only: "Pilot sample only", fixture_only: "Offline test only", labels_pending: "Labels pending",
  audits_pending: "Answer audits pending", missing_usage: "Token usage unavailable",
  no_net_recovery: "No net gain in complete answers", new_unsupported: "New unsupported content or overturned refusal",
  over_budget: "Over the configured limits", no_budget: "No budget for a second search", service_failure: "Service failure",
};

type Loaded = Development | null | undefined;  // Null when it can't be used, undefined while it loads
const Report = createContext<Loaded>(undefined);

/** Loads the numbers for the interactive parts below. The text around them never waits for this. */
export function Measurements({ run, integrity, children }: { run: string; integrity: string; children: ReactNode }) {
  const [report, setReport] = useState<Loaded>();
  useEffect(() => {
    // Even the same run can be re-reviewed. Only display the file used to build this page.
    const request = new AbortController();
    fetch("/benchmarks/development.json", { signal: request.signal, redirect: "error", integrity })
      .then(response => { if (!response.ok) throw new Error("Report unavailable"); return response.json(); })
      .then(json => {
        const found = developmentReport.parse(json);
        // The text was written from one run, so charts of another one would contradict it.
        setReport(found.run.id === run ? found : null);
      })
      .catch(() => { if (!request.signal.aborted) setReport(null); });
    return () => request.abort();
  }, [run, integrity]);
  return <Report value={report}>{children}</Report>;
}

export function Comparison() {
  const report = useContext(Report);
  if (report) return <Steps report={report} />;
  return report === null
    ? <p role="status" className="notice">The interactive comparison isn’t available right now. The scores and text on this page don’t depend on it.</p>
    : <p role="status" className="my-8 needs-script">Loading saved measurements…</p>;
}

function Steps({ report }: { report: Development }) {
  const [pair, select] = useState<keyof Development["comparisons"]>("B_to_C");
  const { variants, cases, decision } = report;
  const delta = report.comparisons[pair];
  const change = delta.added_terminal_ms.p50;
  const recovered = recovery(report, pair);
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
    <p className="text-sm">These counts show when each method answered, not whether it was right.</p>
    <div className="pair-comparison">
      <Switcher label="Compare steps" options={[["A_to_B","Add grading"],["B_to_C","Add second search"]]}
        heading={<h3>What changed?</h3>} value={pair} onChange={select}>
        <p>{pair === "B_to_C" ? "B → C · Method C repeated the search on " + variants.C.retries + " of " + cases + " questions."
          : "A → B · Method B checked the evidence before answering."} The two outputs are compared question by question.</p>
        <dl className="pair-stats">
          <div><dt>Outputs changed</dt><dd>{delta.changed} / {cases}</dd></div>
          <div><dt>Median time change</dt><dd>{change !== null && change > 0 && "+"}{ms(change)}</dd></div>
          {recovered && <div><dt>Answers recovered</dt><dd>{ratio(recovered)}</dd></div>}
          {delta.lost !== null && <div><dt>Complete answers lost</dt><dd>{delta.lost}</dd></div>}
        </dl>
        <details><summary>How to read these changes</summary>
          <p>A recovery is a complete, supported answer to a question the earlier method wrongly declined.
            Recoveries and losses appear only after both outputs have been reviewed.</p>
          <p>{delta.audited_changes} of {delta.changed} changed outputs audited · {delta.extra_calls} additional provider calls
            {" · "}p95 time change {ms(delta.added_terminal_ms.p95)}</p>
          {decision.reasons.length > 0 && <p>Why the second search is off · {decision.reasons.map(r => reasons[r]).join(" · ")}</p>}
        </details>
      </Switcher>
    </div>
  </>;
}

export function RawNumbers() {
  const report = useContext(Report);
  return report ? <Tables report={report} /> : null;
}

function Tables({ report }: { report: Development }) {
  const { run, cases, variants } = report;
  const offline = run.config.generator === "extractive-v1";
  const keys = Object.keys(variants) as Variant[];
  const [variant, select] = useState<Variant>("B");
  const metric = variants[variant];
  const rows = keys.map(key => ({
    name: key, first: variants[key].terminal_ms.p50, second: variants[key].terminal_ms.p95,
  }));
  return <>
    <details><summary>Response time by method</summary>
      {offline && <p className="mt-2">These local timings exclude live model calls and network delays.</p>}
      <Chart rows={rows} labels={["Median", "95th percentile"]} />
      <table>
        <caption>Time to final event · {cases} samples per method</caption>
        <thead><tr><th scope="col">Method</th><th scope="col">Second searches</th><th scope="col">Median</th><th scope="col">p95</th></tr></thead>
        <tbody>{keys.map(key => {
          const m = variants[key];
          return <tr key={key}><th scope="row">{key} · {names[key]}</th><td>{m.retries}</td>
            <td>{ms(m.terminal_ms.p50)}</td><td>{ms(m.terminal_ms.p95)}</td></tr>;
        })}</tbody>
      </table>
    </details>
    <details><summary>Outcomes and usage by method</summary>
      <Switcher label="Variant" options={keys.map(k => [k, "Method " + k] as const)}
        heading={<h3>{names[variant]}</h3>} value={variant} onChange={select}>
      <dl className="facts">
        {([
          ["Answers", metric.answered], ["Abstentions", metric.abstained],
          ["Clarifications", metric.clarification], ["Service errors", metric.service_errors],
          ["Provider calls per question", (metric.provider_calls / cases).toFixed(2)],
          ["Tokens per question", metric.tokens === null ? null : (metric.tokens / cases).toFixed(2)],
          ["First claim median (" + metric.first_claim_ms.n + " samples)",
            metric.first_claim_ms.p50 === null ? null : ms(metric.first_claim_ms.p50)],
        ] as const).filter(([, value]) => value !== null)
          .map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
      </dl>
      </Switcher>
    </details>
  </>;
}
