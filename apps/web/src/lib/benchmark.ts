import { z } from "zod";
import split from "../../../../evals/split.json";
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
  retrieval_k: z.literal(8), selected_k: z.literal(5),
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
  if (r.variants.A.retries || r.variants.B.retries || r.variants.C.retries > n ||
      Object.values(r.comparisons).some(change => change.changed > n ||
        change.audited_changes > change.changed || change.added_terminal_ms.n !== n)) return false;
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
    (!m.scores || (m.scores.retrieval_n <= r.approved_labels &&
      m.scores.complete_coverage_at_8.total === m.scores.retrieval_n &&
      (m.scores.section_recall_at_8 === null) === (m.scores.retrieval_n === 0))) &&
    m.terminal_ms.n === n && m.first_claim_ms.n <= n &&
    (!fixture || (m.provider_calls === 0 && m.tokens === null)) &&
    (!r.decision.retry || (m.audited === n && m.service_errors + m.timed_errors === 0)));
});

export type Development = z.infer<typeof developmentReport>;

export const finalReport = z.strictObject({
  ...developmentReport.shape,
  split: z.literal("heldout"), cases: z.literal(20), approved_labels: z.literal(20),
  run: developmentReport.shape.run.extend({ stage: z.literal("heldout") }),
  projection: z.null(), comparisons: z.strictObject({}),
  variants: z.union([z.strictObject({ B: measures }), z.strictObject({ C: measures })]),
}).refine(r => {
  const m = "C" in r.variants ? r.variants.C : r.variants.B;
  return r.run.config.generator === "gemini-helium" && r.decision.retry === ("C" in r.variants) &&
    m.audited === 20 && m.terminal_ms.n === 20 && m.first_claim_ms.n <= 20 &&
    m.answered + m.abstained + m.clarification + m.service_errors === 20 &&
    m.scores?.correct_refusals?.total === 5 && m.scores.false_refusals?.total === 15;
});

export type Final = z.infer<typeof finalReport>;

export function compatible(dev: Development, final: Final) {
  return dev.run.stage === "development" && dev.approved_labels === 40 &&
    JSON.stringify(dev.run.config) === JSON.stringify(final.run.config) &&
    JSON.stringify(dev.decision) === JSON.stringify(final.decision);
}

const overall = z.object({ overall: z.object({
  n: z.literal(30), section_recall_at_8: z.number().min(0).max(1),
  complete_coverage_at_8: z.number().min(0).max(1), complete_count: count.max(30),
}) });

// Only these aggregate fields may cross from the optional baseline into static HTML.
export const baseline = z.object({
  schema: z.literal(1), revision: z.literal(split.revision), split_id: z.literal(split.split_id),
  approved_answerable: z.literal(30), encoder: z.literal("fixture-words-v3"),
  methods: z.object({ vector: overall, lexical: overall, hybrid: overall }),
});
