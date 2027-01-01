import { z } from "zod";
import type { components } from "./api.generated";

type Schema = components["schemas"];
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const source = z.string().regex(/^[a-z0-9-]{1,96}$/);
const attempt = z.union([z.literal(1), z.literal(2)]);
const rank = z.number().int().positive().nullable();
const limitedText = (max: number) => z.string().refine(value =>
  value.trim().length > 0 && Array.from(value).length <= max);
const passage = z.strictObject({
  id: digest, revision: digest, source, heading: z.string(), anchor: z.string(),
  url: z.string().regex(/^https:\/\/fastapi\.tiangolo\.com\/tutorial\/[\w/-]+\/$/),
  text: limitedText(32000), attempt, rank: z.number().int().min(1).max(8),
  dense_rank: rank, lexical_rank: rank, symbol_rank: rank, score: z.number(), matched: z.array(z.string()),
});
const citation = z.strictObject({
  id: z.string().regex(/^c[1-9]\d*$/), passage_id: digest, quote: limitedText(600),
  start: z.number().int().nonnegative(), end: z.number().int().positive(),
});
const example = z.strictObject({
  passage_id: digest, code: limitedText(3000),
  start: z.number().int().nonnegative(), end: z.number().int().positive(),
});
const envelope = {
  request_id: z.string().regex(/^[a-f0-9]{32}$/), revision: digest, attempt,
  version: z.literal(1), seq: z.number().int().positive(),
};
export const eventSchema = z.discriminatedUnion("type", [
  z.strictObject({
    ...envelope, type: z.literal("status"), mode: z.enum(["fixture", "live"]),
    stage: z.enum(["prepare", "retrieve", "grade", "correct", "generate"]),
  }),
  z.strictObject({
    ...envelope, type: z.literal("retrieval"), document_ids: z.array(source).max(20),
    passages: z.array(passage).max(8), search: z.enum(["hybrid", "lexical", "none"]),
  }),
  z.strictObject({
    ...envelope, type: z.literal("claim"), text: limitedText(1200),
    citations: z.array(citation).min(1).max(5), provider: z.enum(["fixture","gemini","groq"]),
  }),
  z.strictObject({
    ...envelope, type: z.literal("done"),
    outcome: z.enum(["answered","abstained","clarification"]), message: z.string(),
    example: example.optional(),
  }),
  z.strictObject({
    ...envelope, type: z.literal("error"), incomplete: z.boolean(),
    excerpts: z.array(citation).min(1).max(8).optional(),
    code: z.enum(["quota","grader","generation","citation","unavailable","timeout"]),
  }),
]) satisfies z.ZodType<Schema["Claim" | "Retrieval" | "Done" | "Error" | "Status"]>;

export type StreamEvent = z.infer<typeof eventSchema>;
export type Query = Schema["Query"];
export type Passage = Schema["Passage"];
export type Citation = Schema["Citation"];
export type Example = Schema["Example"];

export function evidenceFor(p: Passage, ref: Omit<Citation, "id">) {
  // Python slices Unicode code points. JavaScript String.slice indexes UTF-16 units.
  const points = Array.from(p.text);
  const quote = points.slice(ref.start, ref.end).join("");
  if (p.id !== ref.passage_id || ref.end > points.length || !quote.trim() || quote !== ref.quote) {
    throw new Error("Invalid passage span");
  }
  const url = new URL(p.url);
  url.hash = p.anchor;
  return {
    before: points.slice(0, ref.start).join(""), quote,
    after: points.slice(ref.end).join(""), url: url.href,
  };
}

export type TurnState = {
  id: string;
  query: Query;
  seq: number;
  attempt: number;
  stage: Schema["Status"]["stage"] | null;
  mode?: "live" | "fixture";
  retrieval?: Schema["Retrieval"];
  claims: Schema["Claim"][];
  terminal?: Schema["Done"] | Schema["Error"] | "cancelled" | "interrupted";
};

export const startTurn = (id: string, query: Query): TurnState =>
  ({ id, query, seq: 0, attempt: 1, stage: null, claims: [] });

export function reduceTurn(state: TurnState, action: StreamEvent | "cancelled" | "interrupted"): TurnState {
  if (state.terminal === "cancelled" || state.terminal === "interrupted") return state;
  if (state.terminal) throw new Error("Unexpected event after terminal");
  if (typeof action === "string") return { ...state, terminal: action };
  const event = eventSchema.parse(action);
  if (event.request_id !== state.id || event.revision !== state.query.expected_revision ||
    event.seq !== state.seq + 1 || event.attempt < state.attempt ||
    (event.attempt > state.attempt && state.stage !== "correct")) {
    throw new Error("Out-of-order or unrelated event");
  }
  const next = { ...state, seq: event.seq, attempt: event.attempt };
  switch (event.type) {
    case "status":
      if ((state.mode && state.mode !== event.mode) || state.claims.length ||
        (state.retrieval && event.stage !== "generate") ||
        (event.stage === "generate" && (!state.retrieval || state.stage === "generate")) ||
        (event.stage === "correct" && (state.attempt !== 1 || state.stage !== "grade"))) {
        throw new Error("Unexpected status");
      }
      return { ...next, stage: event.stage, mode: event.mode };
    case "retrieval": {
      const pages = new Set(event.document_ids);
      const requested = state.query.document_ids;
      if (state.retrieval || pages.size !== event.document_ids.length ||
        (requested && (pages.size !== requested.length || requested.some((p) => !pages.has(p)))) ||
        new Set(event.passages.map((p) => p.id)).size !== event.passages.length ||
        event.passages.some((p) => !pages.has(p.source) || p.revision !== event.revision || p.attempt > event.attempt)) {
        throw new Error("Invalid evidence set");
      }
      return { ...next, retrieval: event };
    }
    case "claim": {
      if (!state.retrieval || state.stage !== "generate" || (state.claims[0] && state.claims[0].provider !== event.provider) ||
        (state.mode === "fixture") !== (event.provider === "fixture")) throw new Error("Invalid claim source");
      const seen = new Map(state.claims.flatMap(c => c.citations).map(c => [c.id, c]));
      for (const ref of event.citations) {
        const p = state.retrieval.passages.find(p => p.id === ref.passage_id);
        const other = seen.get(ref.id);
        if (!p || (other && JSON.stringify(other) !== JSON.stringify(ref))) throw new Error("Unknown citation");
        evidenceFor(p, ref);
        seen.set(ref.id, ref);
      }
      return { ...next, claims: [...state.claims, event] };
    }
    case "done":
      if (!state.retrieval || (event.outcome === "answered") !== Boolean(state.claims.length)) {
        throw new Error("Inconsistent answer");
      }
      if (event.example) {
        const { passage_id, start, end, code } = event.example;
        const p = state.retrieval.passages.find(p => p.id === passage_id);
        if (!p || !state.claims.some(c => c.citations.some(ref => ref.passage_id === passage_id))) {
          throw new Error("Code from an uncited passage");
        }
        evidenceFor(p, { passage_id, start, end, quote: code });
      }
      return { ...next, terminal: event };
    case "error":
      if (event.incomplete !== Boolean(state.claims.length)) throw new Error("Invalid failure state");
      if (event.excerpts) {
        if (event.code !== "timeout" || event.incomplete || state.mode !== "live" ||
          state.stage !== "generate" || !state.retrieval) throw new Error("Unexpected excerpts");
        const seen = new Set<string>();
        for (const [index, ref] of event.excerpts.entries()) {
          const p = state.retrieval.passages.find(row => row.id === ref.passage_id);
          const key = [ref.passage_id, ref.start, ref.end].join("/");
          if (!p || ref.id !== "c" + (index + 1) || seen.has(key)) throw new Error("Invalid excerpt");
          evidenceFor(p, ref);
          seen.add(key);
        }
      }
      return { ...next, terminal: event };
  }
}
