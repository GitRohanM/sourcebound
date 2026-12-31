import { readFileSync } from "node:fs";
import { expect, test } from "vitest";
import report from "../../public/benchmarks/development.json";
import indexes from "../../../../retrieval/indexes.json";
import split from "../../../../evals/data/split.json";
import publicRecording from "../../public/benchmarks/recorded.json";
import scores from "../../../../evals/data/semantic.json";
import publicFinal from "../../../../evals/data/final.json";
import app from "../../../../evals/data/evaluation.json";
import { developmentReport, evaluation, finalTest, recorded, recovery, semantic, standing } from "./benchmark";

// The two results from before fingerprints. Tests about old results use this copy, so a newly
// published one can't break them. Read, not imported, because uploads leave test files out.
const { final: finalRun, recorded: recordedRun }: { final: typeof publicFinal; recorded: typeof publicRecording } =
  JSON.parse(readFileSync("../../tests/fixtures/first-results.json", "utf8"));

test("the results on the site pass their own checks", () => {
  expect(finalTest.safeParse(publicFinal).success).toBe(true);
  expect(recorded.safeParse(publicRecording).success).toBe(true);
});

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

test("reviewed search scores must match their denominator and complete count", () => {
  const row = { overall: { n: 30, section_recall_at_8: 0.8, complete_coverage_at_8: 0.666667, complete_count: 20 } };
  const ids = Array.from({ length: 30 }, (_, i) => "D" + String(i + 1).padStart(2, "0"));
  const snapshot = { schema: 1, revision: indexes["gemini-embedding-2"], split_id: split.split_id, approved_answerable: 30,
    development_count: 40, approved_count: 30, approved_ids: ids, scored_ids: ids,
    encoder: "gemini-embedding-2", methods: { vector: row, lexical: row, hybrid: row } };
  expect(semantic.safeParse(snapshot).success).toBe(true);
  for (const id of ["D32", "D01", "H01"]) {
    expect(semantic.safeParse({ ...snapshot, scored_ids: [...ids.slice(0, 29), id] }).success).toBe(false);
  }
  row.overall.complete_count = 19;
  expect(semantic.safeParse(snapshot).success).toBe(false);
});

test("recovery uses false refusals and requires a reviewed pair", () => {
  const run = developmentReport.parse(report);
  const delta = run.comparisons.B_to_C;
  run.approved_labels = 40;
  for (const [key, m] of Object.entries(run.variants)) {
    m.audited = 40;
    m.scores = {
      retrieval_n: 30, section_recall_at_8: 0.9, complete_coverage_at_8: { count: 25, total: 30 },
      false_refusals: { count: key === "A" ? 0 : key === "B" ? 20 : 19, total: 30 },
      correct_refusals: { count: key === "A" ? 0 : 9, total: 10 },
      supported_claims: null, required_facts: null, valid_citations: { count: 0, total: 0 },
    };
  }
  for (const d of Object.values(run.comparisons)) {
    d.audited_changes = d.changed;
    d.recovered = d.lost = d.overturned_refusals = d.newly_unsupported_answers =
      d.newly_unsupported_claims = d.prevented_unsupported_answers = 0;
  }
  delta.changed = delta.audited_changes = 2;
  delta.recovered = 1;
  expect(recovery(developmentReport.parse(run), "B_to_C")).toEqual({ count: 1, total: 20 });
  expect(recovery(run, "A_to_B")).toBeNull();
  delta.audited_changes = 1;
  expect(developmentReport.safeParse(run).success).toBe(false);
  delta.audited_changes = 2;
  delta.extra_calls = 1;
  expect(developmentReport.safeParse(run).success).toBe(false);
  delta.extra_calls = 0;
  run.variants.B.audited = 0;
  expect(developmentReport.safeParse(run).success).toBe(false);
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

test("the story told about the first final test is true of its record", () => {
  const run = finalTest.parse(finalRun);
  // Every reply was right. Both misses were failed Gemini requests. Two of the four planted answers were pointed out.
  expect(run.answered + run.declined + run.errors).toBe(run.answerable + run.unanswerable);
  expect(run.reasons).toEqual({ provider_error: 2 });
  expect(run).toMatchObject({ labels_planted: 4, labels_pointed_out: 2 });
  for (const change of [
    { answered: run.answered + 2 }, { errors: 0 }, { reasons: {} }, { left_out: 1 }, { split_id: "0" }, { schema_version: 2 }, { schema_version: 3 },
    { answers_checked_by: "ai" }, { labels_checked_by: "ai" }, { labels_pointed_out: undefined }, { question: "private" },
  ]) expect(finalTest.safeParse({ ...finalRun, ...change }).success).toBe(false);
});

// Read, not imported, so neither the site nor its uploads ever depend on a test file.
type Row = { name: string; accept: boolean; counts: object };
const rows: Row[] = JSON.parse(readFileSync("../../tests/fixtures/final-counts.json", "utf8"));

test.each(rows)("final-minimum matches Python: $name", ({ accept, counts }) => {
  const second = { schema_version: 2, run_id: "f".repeat(32), evaluation: app };
  for (const version of [{}, second]) {
    expect(finalTest.safeParse({ ...finalRun, ...version, ...counts }).success).toBe(accept);
  }
});

test("published search scores and recorded answers match their review rules", () => {
  expect(semantic.safeParse(scores).success).toBe(true);
  const run = recorded.parse(recordedRun);
  expect(run.answered + run.declined).toBe(run.correct.length);
  for (const change of [
    { answered: run.answered + 1 }, { errors: 12 }, { correct: [...run.correct.slice(1), run.correct[1]] },
    { answerable: 7 }, { answers_checked_by: "claude" }, { labels_checked_by: undefined }, { corpus: indexes["fixture-words-v3"] }, { reviewer: "private" },
  ]) expect(recorded.safeParse({ ...recordedRun, ...change }).success).toBe(false);
});

test("a score is current only when it was measured on exactly today's app", () => {
  const now = evaluation.parse(app);
  const old = finalTest.parse(finalRun);
  expect(old.evaluation).toBeUndefined();
  expect(standing(old, now)).toBe("historical");
  const fresh = finalTest.parse({ ...finalRun, schema_version: 2, evaluation: now });
  expect(standing(fresh, now)).toBe("current");
  // A changed prompt, setting or question set keeps the result but makes it an earlier version's.
  const zero = "0".repeat(64);
  for (const part of ["prompts", "models", "app", "questions"]) {
    const changed = evaluation.parse({ ...now, digest: zero, parts: { ...now.parts, [part]: zero } });
    expect(standing(fresh, changed)).toBe("historical");
  }
  expect(() => standing({ ...fresh, split_id: zero }, now)).toThrow("something else");
  expect(() => standing(fresh, { ...now, parts: { ...now.parts, prompts: zero } })).toThrow("something else");
  for (const change of [{ version: 2 }, { digest: "short" }, { parts: {} }, { path: "C:/private" }]) {
    expect(evaluation.safeParse({ ...now, ...change }).success).toBe(false);
  }
  // A fingerprint can't be added to an older record, or left out of a newer one.
  expect(finalTest.safeParse({ ...finalRun, evaluation: now }).success).toBe(false);
  expect(recorded.safeParse({ ...recordedRun, schema_version: 2, evaluation: now }).success).toBe(false);
  expect(recorded.safeParse({ ...recordedRun, schema_version: 2, evaluation: now, commit: finalRun.commit }).success).toBe(true);
});
