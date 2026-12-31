import { z } from "zod";
import attribution from "../../../../evals/data/attribution.json";
import split from "../../../../evals/data/split.json";
import indexes from "../../../../retrieval/indexes.json";

const count = z.number().int().nonnegative();
const ms = z.number().nonnegative();
const digest = z.string().regex(/^[0-9a-f]{64}$/);
const distribution = z.strictObject({
  n: count,
  p50: z.number().nullable(),
  p95: z.number().nullable(),
}).refine(({ n, p50, p95 }) => n === 0
  ? p50 === null && p95 === null
  : p50 !== null && p95 !== null && p50 <= p95);
const fraction = z.strictObject({ count, total: count })
  .refine((x) => x.count <= x.total);
const metrics = z.strictObject({
  retrieval_n: count,
  section_recall_at_8: z.number().min(0).max(1).nullable(),
  complete_coverage_at_8: fraction,
  valid_citations: fraction,
  supported_claims: fraction.nullable(),
  required_facts: fraction.nullable(),
  correct_refusals: fraction.nullable(),
  false_refusals: fraction.nullable(),
});
const measures = z.strictObject({
  answered: count, abstained: count, clarification: count, service_errors: count,
  timed_errors: count, retries: count, searches: count, grades: count, generations: count,
  provider_calls: count, tokens: count.nullable(), audited: count, scores: metrics.nullable(),
  first_claim_ms: distribution, terminal_ms: distribution,
}).refine(m => {
  if ((m.terminal_ms.p50 ?? 0) < 0 || (m.first_claim_ms.p50 ?? 0) < 0) return false;
  const s = m.scores;
  return !s || (s.complete_coverage_at_8.total === s.retrieval_n &&
    (s.section_recall_at_8 === null) === (s.retrieval_n === 0) &&
    (s.false_refusals?.total ?? 0) === s.retrieval_n &&
    (s.false_refusals?.count ?? 0) <= m.abstained &&
    (s.correct_refusals?.total ?? 0) <= m.audited &&
    (m.audited > 0 || (!s.supported_claims && !s.required_facts && !s.correct_refusals)));
});
const changes = z.strictObject({
  changed: count, audited_changes: count, recovered: count.nullable(), lost: count.nullable(),
  overturned_refusals: count.nullable(), newly_unsupported_answers: count.nullable(),
  newly_unsupported_claims: count.nullable(), prevented_unsupported_answers: count.nullable(),
  extra_calls: z.number().int(), extra_tokens: z.number().int().nullable(),
  added_terminal_ms: distribution,
});
const config = z.strictObject({
  corpus: digest, dataset: z.literal(split.development_hash),
  split_id: z.literal(split.split_id), code: digest, prompt: digest,
  encoder: z.enum(["fixture-words-v3", "gemini-embedding-2", "gemini-embedding-001"]),
  generator: z.enum(["extractive-v1", "gemini-helium"]),
  grader: z.enum(["overlap-v1", "gemini-3.5-flash-lite"]),
  retrieval_k: z.literal(8), selected_k: z.union([z.literal(5), z.literal(8)]),
  max_output_tokens: z.literal(3072).nullable(),
  fallback: z.literal(false), cache: z.literal(false),
  timing: z.enum(["cold", "warm"]), timeout_seconds: ms,
  limits: z.strictObject({ extra_calls: count, extra_tokens: count, p95_added_ms: ms }).nullable(),
}).refine(c => c.corpus === indexes[c.encoder] && indexes["fixture-words-v3"] === split.revision &&
  (c.generator === "gemini-helium") === (c.encoder !== "fixture-words-v3") &&
  (c.generator === "gemini-helium") === (c.grader === "gemini-3.5-flash-lite") &&
  (c.generator === "gemini-helium") === (c.max_output_tokens !== null));
const reason = z.enum([
  "pilot_only", "fixture_only", "labels_pending", "audits_pending", "missing_usage",
  "no_net_recovery", "new_unsupported", "over_budget", "no_budget", "service_failure",
]);

export const developmentReport = z.strictObject({
  schema_version: z.literal(1),
  split: z.literal("development"),
  run: z.strictObject({
    id: z.string().regex(/^[0-9a-f]{32}$/), commit: z.string().regex(/^[0-9a-f]{40}$/),
    stage: z.enum(["pilot", "development"]), dirty: z.boolean(), config,
  }),
  cases: count, approved_labels: count,
  variants: z.strictObject({ A: measures, B: measures, C: measures }),
  comparisons: z.strictObject({ A_to_B: changes, B_to_C: changes }),
  decision: z.strictObject({ retry: z.boolean(), reasons: z.array(reason) }),
  projection: z.strictObject({
    sample: count, target_cases: z.literal(40), calls: count, tokens: count.nullable(),
    reserved_tokens: count.nullable(),
  }),
}).refine((r) => {
  const n = r.cases;
  const fixture = r.run.config.generator === "extractive-v1";
  const delta = r.comparisons.B_to_C;
  const limits = r.run.config.limits;
  if (n !== (r.run.stage === "pilot" ? 5 : 40) || r.projection.sample !== n ||
      r.approved_labels > n || r.decision.retry !== !r.decision.reasons.length) return false;
  const { A, B, C } = r.variants;
  if (A.retries || A.grades || B.retries || C.retries > n) return false;
  for (const [change, before, after] of [[r.comparisons.A_to_B, A, B], [delta, B, C]] as const) {
    const tokens = before.tokens === null || after.tokens === null ? null : after.tokens - before.tokens;
    if (change.changed > n || change.audited_changes > Math.min(change.changed, before.audited, after.audited) ||
        change.added_terminal_ms.n !== n || change.extra_calls !== after.provider_calls - before.provider_calls ||
        change.extra_tokens !== tokens) return false;
    const reviewed = r.approved_labels === n && change.audited_changes === change.changed;
    const counts = [change.recovered, change.lost, change.overturned_refusals, change.newly_unsupported_answers,
      change.prevented_unsupported_answers, change.newly_unsupported_claims];
    if (counts.some(value => (value !== null) !== reviewed) ||
        (change.recovered ?? 0) + (change.lost ?? 0) > change.changed ||
        (change.recovered ?? 0) > (before.scores?.false_refusals?.count ?? 0) ||
        (change.newly_unsupported_answers ?? 0) > change.changed) return false;
  }
  if (r.decision.retry && (fixture || r.approved_labels !== 40 || !limits ||
      delta.recovered === null || delta.lost === null || delta.recovered <= delta.lost ||
      delta.newly_unsupported_answers !== 0 || delta.newly_unsupported_claims !== 0 ||
      delta.overturned_refusals !== 0 || delta.extra_calls > limits.extra_calls ||
      delta.extra_tokens === null || delta.extra_tokens > limits.extra_tokens ||
      delta.added_terminal_ms.p95 === null || delta.added_terminal_ms.p95 > limits.p95_added_ms)) {
    return false;
  }
  return Object.values(r.variants).every((m) =>
    m.answered + m.abstained + m.clarification + m.service_errors === n &&
    m.audited <= r.approved_labels && Boolean(m.scores) === Boolean(r.approved_labels) &&
    (!m.scores || m.scores.retrieval_n + (m.scores.correct_refusals?.total ?? 0) <= r.approved_labels) &&
    m.terminal_ms.n === n && m.first_claim_ms.n <= n &&
    (!fixture || (m.provider_calls === 0 && m.tokens === null)) &&
    (!r.decision.retry || (m.audited === n && m.service_errors + m.timed_errors === 0)));
});

export type Development = z.infer<typeof developmentReport>;

export function recovery(report: Development, comparison: keyof Development["comparisons"]) {
  const before = comparison === "B_to_C" ? report.variants.B : report.variants.A;
  const total = before.scores?.false_refusals?.count;
  const count = report.comparisons[comparison].recovered;
  return total && count !== null ? { count, total } : null;
}

const overall = z.object({ overall: z.object({
  n: z.literal(30), section_recall_at_8: z.number().min(0).max(1),
  complete_coverage_at_8: z.number().min(0).max(1), complete_count: count.max(30),
}).refine(m => Math.abs(m.complete_count / 30 - m.complete_coverage_at_8) <= 0.0000005 &&
  m.complete_coverage_at_8 <= m.section_recall_at_8) });

const caseIds = z.array(z.string().regex(/^D(?:0[1-9]|[1-3][0-9]|40)$/)).max(40);

// Verify the approved population, then pass only numeric aggregates to the page.
export const semantic = z.object({
  schema: z.literal(1), revision: z.literal(indexes["gemini-embedding-2"]), split_id: z.literal(split.split_id),
  approved_answerable: z.literal(30), encoder: z.literal("gemini-embedding-2"),
  development_count: z.literal(40), approved_count: count.min(30).max(40),
  approved_ids: caseIds, scored_ids: caseIds.length(30),
  methods: z.object({ vector: overall, lexical: overall, hybrid: overall }),
}).refine(b => b.approved_ids.length === b.approved_count && new Set(b.approved_ids).size === b.approved_count &&
  new Set(b.scored_ids).size === 30 && b.scored_ids.every(id => b.approved_ids.includes(id)));

// Hashes of the app a result was measured on. Only equal ones may be shown as today's score.
export const evaluation = z.strictObject({
  version: z.literal(1), digest,
  parts: z.strictObject({ app: digest, prompts: digest, models: digest, search: digest,
    corpus: digest, questions: digest, policy: digest }),
});

export type Evaluation = z.infer<typeof evaluation>;

export function standing(result: { evaluation?: Evaluation; split_id?: string }, now: Evaluation) {
  // Results from before fingerprints existed stay valid, but never count as today's.
  if (result.evaluation?.digest !== now.digest) return "historical";
  const parts = Object.keys(now.parts) as (keyof Evaluation["parts"])[];
  if (parts.some(part => result.evaluation?.parts[part] !== now.parts[part]) ||
      (result.split_id && result.split_id !== split.split_id)) {
    throw new Error("A result names today's app but was measured on something else");
  }
  return "current";
}

const reviewer = z.enum(["ai", "person", "mixed"]);
export type Reviewer = z.infer<typeof reviewer>;

// The two oldest results keep the reviewers they were published with. Later ones carry a record
// that was saved before their first question. The search test follows today's reviews instead.
const reviewers = z.strictObject({
  runs: z.record(z.string().regex(/^[a-f0-9]{32}$/), z.strictObject({ answers: reviewer, labels: reviewer })),
  search_labels: reviewer,
}).parse(attribution);
export const searchReviewer = reviewers.search_labels;

function attributed(result: { schema_version: number; run_id: string; answers_checked_by: Reviewer; labels_checked_by: Reviewer }) {
  const pinned = reviewers.runs[result.run_id];
  return pinned ? pinned.answers === result.answers_checked_by && pinned.labels === result.labels_checked_by
    : result.schema_version !== 1;
}

const schema = z.union([z.literal(1), z.literal(2)]);
const commit = z.string().regex(/^[a-f0-9]{40}$/);

// One attempt per preselected question. Errors and rejected answers stay in the denominator.
export const recorded = z.strictObject({
  schema_version: schema, run_id: z.string().regex(/^[a-f0-9]{32}$/),
  commit: commit.optional(), evaluation: evaluation.optional(),
  writer: z.literal("gemini-3.5-flash-lite"), grader: z.literal("gemini-3.5-flash-lite"),
  encoder: z.literal("gemini-embedding-2"), corpus: z.literal(indexes["gemini-embedding-2"]),
  answered: count.max(8), declined: count.max(4), answerable: z.literal(8), unanswerable: z.literal(4),
  errors: count.max(12), median_ms: z.number().nonnegative(), correct: caseIds.max(12),
  // Who did the checking decides what the pages may claim. An AI check is never shown as a person's.
  answers_checked_by: reviewer, labels_checked_by: reviewer,
}).refine(attributed).refine(r => new Set(r.correct).size === r.correct.length && r.answered + r.declined === r.correct.length &&
  r.correct.length + r.errors <= 12 &&
  (r.schema_version === 2) === Boolean(r.evaluation) && (r.schema_version === 2) === Boolean(r.commit));

export type Recorded = z.infer<typeof recorded>;

// evals/final.py sets the same two numbers. A shared table of examples keeps them equal.
const QUESTIONS = 20;
const MINIMUM = 15; // Fewer usable questions would say little about the app.

// The sealed questions, asked once after the code was frozen. Failed ones stay in the count.
export const finalTest = z.strictObject({
  schema_version: schema, evaluation: evaluation.optional(),
  run_id: z.string().regex(/^[a-f0-9]{32}$/), recording: z.string().regex(/^[a-f0-9]{32}$/),
  commit, split_id: digest,
  writer: z.literal("gemini-3.5-flash-lite"), grader: z.literal("gemini-3.5-flash-lite"),
  encoder: z.literal("gemini-embedding-2"),
  answerable: count, answered: count, unanswerable: count, declined: count,
  left_out: count.max(QUESTIONS - MINIMUM),
  errors: count, reasons: z.record(z.string(), count.positive()), median_ms: ms,
  answers_checked_by: z.literal("person"), labels_checked_by: z.literal("person"),
  labels_planted: z.literal(4), labels_pointed_out: count.max(4),
}).refine(attributed).refine(r => (r.schema_version === 2) === Boolean(r.evaluation) &&
  r.answerable + r.unanswerable + r.left_out === QUESTIONS && r.answered <= r.answerable &&
  r.declined <= r.unanswerable && r.answered + r.declined + r.errors <= r.answerable + r.unanswerable &&
  Object.values(r.reasons).reduce((sum, n) => sum + n, 0) === r.errors);

export type FinalTest = z.infer<typeof finalTest>;
