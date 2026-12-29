"use client";

import dynamic from "next/dynamic";
import { Download } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { compatible, developmentReport, finalReport, recovery, reviewProgress, type Development, type Final } from "@/lib/benchmark";
import { Switcher } from "@/components/ui/tabs";

const Chart = dynamic(() => import("./chart"), { ssr: false });
const names = { A: "Hybrid search", B: "With grading", C: "With grading and retry" } as const;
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
  over_budget: "Over the configured limits", no_budget: "No retry budget", service_failure: "Service failure",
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
      <Switcher label="Compare steps" options={[["A_to_B","Add grading"],["B_to_C","Add retry"]]}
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
          {decision.reasons.length > 0 && <p>Why retry is off · {decision.reasons.map(r => reasons[r]).join(" · ")}</p>}
        </details>
      </Switcher>
    </div>
  </>;
}

async function load(file: string, signal: AbortSignal): Promise<unknown> {
  const response = await fetch("/benchmarks/" + file + ".json", { signal, redirect: "error" });
  if (!response.ok) throw new Error("Report unavailable");
  return response.json();
}

export default function Dashboard({ hasFinal, methods, children, split: population }: {
  hasFinal: boolean; methods: Methods; children: ReactNode; split: ReactNode;
}) {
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
  return <Switcher label="Benchmark split" options={hasFinal ? splits : splits.slice(0, 1)}
      bar="mt-7" value={split} onChange={choose}>
    {report === undefined ? <p role="status" className="my-8">Loading saved measurements…</p> :
      !report ? <p role="status" className="notice">{split === "heldout"
        ? "No matching held-out report has been published. The 20 questions are reserved for final testing."
        : "No valid development report is available for this snapshot."}</p> :
        <Results key={split} report={report} methods={methods} population={population}>{children}</Results>}
    {!report && children}
  </Switcher>;
}

const splits = [["development", "Development"], ["heldout", "Held out"]] as const;

const qualityRows = [
  ["Valid citations", "valid_citations"],
  ["Supported claims", "supported_claims"],
  ["Required facts covered", "required_facts"],
  ["Correct refusals", "correct_refusals"],
  ["False refusals", "false_refusals"],
] as const;

function Quality({ report }: { report: Development | Final }) {
  const { outputs, audited, complete } = reviewProgress(report);
  const variants = Object.entries(report.variants);
  const rows = qualityRows.filter(([, field]) => variants.some(([, m]) => m.scores?.[field]?.total));
  // Wait for a reviewed measurement. A table of blanks tells the reader nothing.
  if (!audited || !rows.length) return null;
  return <section aria-labelledby="quality-title">
    <h2 id="quality-title">Answer quality</h2>
    <p>{complete ? "Review complete for this sample." : "Review of this sample is still in progress."}
      {" "}{report.run.config.generator === "extractive-v1"
        ? "This comparison uses an offline generator. Live Gemini quality requires separate testing."
        : "These scores describe only this saved provider run."}</p>
    <div className="review-progress">
      {([["Labels approved", report.approved_labels, report.cases], ["Outputs audited", audited, outputs]] as const)
        .map(([label, value, total]) => <label key={label}>
          <span>{label}</span><strong>{value} / {total}</strong>
          <progress value={value} max={total} aria-label={label} />
        </label>)}
    </div>
    <table className="quality-table">
      <caption>Scores by method · Counts show the sample behind each rate.</caption>
      <thead><tr><th scope="col">Measure</th>{variants.map(([key]) =>
        <th key={key} scope="col">{key}<span className="sr-only"> · {names[key as Variant]}</span></th>)}</tr></thead>
      <tbody>
        <tr><th scope="row">Outputs audited</th>{variants.map(([key, m]) =>
          <td key={key}>{m.audited}/{report.cases}</td>)}</tr>
        {rows.map(([title, field]) => <tr key={field}>
          <th scope="row">{title}</th>
          {variants.map(([key, m]) => {
            const fraction = m.scores?.[field];
            return <td key={key}>{fraction?.total
              ? <><b>{(100 * fraction.count / fraction.total).toFixed(1)}%</b>
                <small>{fraction.count}/{fraction.total}</small></>
              : <span aria-label="No measurement">—</span>}</td>;
          })}
        </tr>)}
      </tbody>
    </table>
    <p className="text-sm mt-3">A dash means there are no reviewed measurements or no eligible examples. A zero is a measured result.</p>
    <details><summary>What counts as a correct answer?</summary>
      <p>Exact quotes establish citation validity. Reviewers check whether those quotes support each claim and whether the answer includes every required fact.</p>
      <p className="mt-2">Correct refusals use audited questions with missing evidence. False refusals count approved, answerable questions the assistant declined. Lower is better for false refusals.</p>
      {report.split === "development" && <p className="mt-2">Each question contributes an output for A, B and C. When B and C share a result, one judgment counts toward both methods.</p>}
    </details>
  </section>;
}

function Retrieval({ methods }: { methods: Methods }) {
  const found = (name: string) => methods.find(m => m.name === name)!.count;
  return <section>
    <h2>Gemini search beat keywords</h2>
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
  </section>;
}

function Results({ report, methods, population, children }: {
  report: Development | Final; methods: Methods; population: ReactNode; children: ReactNode;
}) {
  const { run, cases, variants } = report;
  const offline = run.config.generator === "extractive-v1";
  const keys = Object.keys(variants) as Variant[];
  const [variant, select] = useState<Variant>(keys.includes("B") ? "B" : "C");
  const measures = variants as Partial<Development["variants"]>;
  const metric = measures[variant]!;
  const rows = keys.map(key => ({
    name: key, first: measures[key]!.terminal_ms.p50, second: measures[key]!.terminal_ms.p95,
  }));
  const rescued = report.split === "development" ? recovery(report, "B_to_C") : null;
  return <>
    {report.split === "development" && methods.length > 0 && <Retrieval methods={methods} />}
    {report.split === "development" && <section>
      <h2>{report.decision.retry ? "When a second search helps" : "A second search didn’t help"}</h2>
      <p>If the first search missed part of a question, the app could search once more for just that part.
        It did so on {report.variants.C.retries} of {cases} questions and
        changed {report.comparisons.B_to_C.changed || "none"} of the results.{rescued && <> It
        rescued {rescued.count || "none"} of the {rescued.total} questions the app had wrongly declined.</>} The median cost
        was {ms(report.comparisons.B_to_C.added_terminal_ms.p50)} per question
        {report.decision.retry ? "." : ", so it stays off."}</p>
      {offline && <p className="mt-3">This one was an offline test. Simple text matching stood in for Gemini, so it
        shows how the step behaves, not how good Gemini’s answers are.</p>}
      <Comparison report={report} />
    </section>}
    {children}
    <Quality report={report} />
    <section>
      <h2>Methods and raw numbers</h2>
      <details><summary>How the questions are split</summary>{population}</details>
      <details><summary>Response time by method</summary>
        {offline && <p className="mt-2">These local timings exclude live model calls and network delays.</p>}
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
      <a className="link" href={report.split === "development" ? "/benchmarks/development.json" : "/benchmarks/final.json"} download>
        <Download size={16} /> Download report (JSON)</a>
    </section>
  </>;
}
