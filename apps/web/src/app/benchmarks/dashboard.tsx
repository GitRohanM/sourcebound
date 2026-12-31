"use client";

import dynamic from "next/dynamic";
import { Download } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { developmentReport, recovery, type Development } from "@/lib/benchmark";
import { Switcher } from "@/components/ui/tabs";

const Chart = dynamic(() => import("./chart"), { ssr: false });
const names = { A: "Hybrid search", B: "With grading", C: "With a second search" } as const;
type Variant = keyof typeof names;
type Methods = { name: string; first: number; second: number; count: number }[];
const ms = (value: number | null) => value === null ? "—" : value.toFixed(1) + " ms";
const ratio = (f?: { count: number; total: number } | null) => f?.total
  ? (100 * f.count / f.total).toFixed(1) + "% (" + f.count + "/" + f.total + ")" : "—";
const methodsByName = { vector: "Gemini only", lexical: "Keywords only", hybrid: "Both combined" };
const reasons = {
  pilot_only: "Pilot sample only", fixture_only: "Offline test only", labels_pending: "Labels pending",
  audits_pending: "Answer audits pending", missing_usage: "Token usage unavailable",
  no_net_recovery: "No net gain in complete answers", new_unsupported: "New unsupported content or overturned refusal",
  over_budget: "Over the configured limits", no_budget: "No budget for a second search", service_failure: "Service failure",
};

function Comparison({ report }: { report: Development }) {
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

type Props = { methods: Methods; children: ReactNode; population: ReactNode; explained: boolean };

export default function Dashboard({ methods, children, population, explained }: Props) {
  const [report, setReport] = useState<Development | null>();
  useEffect(() => {
    // A local static file only. If it's missing or invalid, the rest of the page still works.
    const request = new AbortController();
    fetch("/benchmarks/development.json", { signal: request.signal, redirect: "error" })
      .then(response => { if (!response.ok) throw new Error("Report unavailable"); return response.json(); })
      .then(json => setReport(developmentReport.parse(json)))
      .catch(() => { if (!request.signal.aborted) setReport(null); });
    return () => request.abort();
  }, []);

  if (report) return <Results report={report} methods={methods} population={population} explained={explained}>{children}</Results>;
  return <>
    {report === null ? <p role="status" className="notice">No valid development report is available for this snapshot.</p>
      : <p role="status" className="my-8 needs-script">Loading saved measurements…</p>}
    <noscript>
      <style>{".needs-script { display: none }"}</style>
      <div className="notice"><p>The charts need JavaScript. You can
        also <a className="link" href="/benchmarks/development.json">download the numbers</a>.</p></div>
    </noscript>
    {children}
  </>;
}

function Retrieval({ methods, explained }: Pick<Props, "methods" | "explained">) {
  const found = (name: string) => methods.find(m => m.name === name)!.count;
  return <section>
    <h2 id="search-title">{found("vector") > found("lexical") ? "Gemini search beat keywords" : "Gemini search didn’t beat keywords"}</h2>
    <p>This test looks at whether the first eight results hold everything needed to answer each of 30 questions. Gemini search did
      for {found("vector")}, keywords for {found("lexical")}. The app combines both and managed {found("hybrid")}.</p>
    <p className="mt-3">{found("vector") > found("hybrid") ? "Combining them came out slightly behind Gemini alone. A gap this small could be chance, so the app still uses both: keywords catch exact names."
      : "Combining them did at least as well as either one alone."}</p>
    <Chart rows={methods.map(row => ({ ...row, name: methodsByName[row.name as keyof typeof methodsByName] }))}
      labels={["Average share found", "Questions with everything found"]} percent />
    <table><caption>Top eight results · 30 answerable development questions</caption>
      <thead><tr><th scope="col">Search</th><th scope="col">Recall@8</th><th scope="col">Everything found</th></tr></thead>
      <tbody>{methods.map(row => <tr key={row.name}>
        <th scope="row">{methodsByName[row.name as keyof typeof methodsByName]}</th>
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

export function Results({ report, methods, population, explained, children }: Props & { report: Development }) {
  const { run, cases, variants } = report;
  const offline = run.config.generator === "extractive-v1";
  const keys = Object.keys(variants) as Variant[];
  const [variant, select] = useState<Variant>("B");
  const metric = variants[variant];
  const rows = keys.map(key => ({
    name: key, first: variants[key].terminal_ms.p50, second: variants[key].terminal_ms.p95,
  }));
  const rescued = recovery(report, "B_to_C");
  return <>
    <Retrieval methods={methods} explained={explained} />
    <section>
      <h2 id="second-title">{report.decision.retry ? "When a second search helps" : "A second search didn’t help"}</h2>
      <p>If the first search missed part of a question, the app could search once more for just that part.
        It did so on {report.variants.C.retries} of {cases} questions and
        changed {report.comparisons.B_to_C.changed || "none"} of the results.{rescued && <> It
        rescued {rescued.count || "none"} of the {rescued.total} questions the app had wrongly declined.</>} The median cost
        was {ms(report.comparisons.B_to_C.added_terminal_ms.p50)} per question
        {report.decision.retry ? "." : ", so it stays off."}</p>
      {offline && <p className="mt-3">This one was an offline test. Simple text matching stood in for Gemini, so it
        shows how the step behaves, not how good Gemini’s answers are.</p>}
      <p className="mt-3">A second search is not the same as asking Gemini again after a failed request. This test says
        nothing about that.</p>
      <Comparison report={report} />
    </section>
    {children}
    <section>
      <h2>Methods and raw numbers</h2>
      <details><summary>How the questions are split</summary>{population}</details>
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
      <p className="my-4 text-sm">{offline ? "Offline test" : "Saved provider run"}{run.stage === "pilot" && " pilot"}
        {" · "}{run.config.timing} connections · Docs snapshot <code>{run.config.corpus.slice(0, 12)}</code>
        {" · "}Run <code>{run.id.slice(0, 12)}</code> · Commit <code>{run.commit.slice(0, 10)}</code>{run.dirty && " with local changes"}</p>
      <a className="link" href="/benchmarks/development.json" download>
        <Download size={16} /> Download report (JSON)</a>
    </section>
  </>;
}
