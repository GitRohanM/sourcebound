import { expect, test } from "vitest";
import report from "../../public/benchmarks/development.json";
import indexes from "../../../../retrieval/indexes.json";
import { developmentReport } from "./benchmark";

test("the bundled report is development-only and omits unmeasured scores", () => {
  const current = developmentReport.parse(report);
  expect(current.split).toBe("development");
  if (!current.approved_labels) {
    expect(current.variants.C.scores).toBeNull();
    expect(current.decision.retry).toBe(false);
  }
});

test("the static view rejects private fields, invalid samples and stale versions", () => {
  for (const change of [
    { question: "unapproved" }, { schema_version: 2 }, { split: "heldout" },
    { cases: 10 }, { approved_labels: 99 },
    { run: { ...report.run, config: { ...report.run.config, corpus: "0".repeat(64) } } },
    { variants: { ...report.variants, B: { ...report.variants.B, prompt_text: "private" } } },
    { variants: { ...report.variants, A: { ...report.variants.A, terminal_ms: { n: 5, p50: 8, p95: 2 } } } },
  ]) {
    expect(developmentReport.safeParse({ ...report, ...change }).success).toBe(false);
  }
});

test("a pilot cannot authorize corrective search", () => {
  expect(developmentReport.safeParse({
    ...report, run: { ...report.run, stage: "pilot" }, decision: { retry: true, reasons: [] },
  }).success).toBe(false);
});

test("provider reports bind each live encoder to its own index", () => {
  const config = {
    ...report.run.config, encoder: "gemini-embedding-2", generator: "gemini-helium",
    grader: "gemini-3.5-flash-lite", max_output_tokens: 3072,
  };
  const accepts = (corpus: string) => developmentReport.safeParse({
    ...report, run: { ...report.run, config: { ...config, corpus } },
  }).success;
  expect(accepts(indexes["gemini-embedding-2"])).toBe(true);
  expect(accepts(indexes["gemini-embedding-001"])).toBe(false);
  expect(accepts(indexes["fixture-words-v3"])).toBe(false);
});
