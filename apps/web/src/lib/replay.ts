import snapshot from "../../../../fixtures/manifest.json";
import fixture from "../../../../fixtures/walkthrough.json";
import split from "../../../../evals/split.json";
import indexes from "../../../../retrieval/indexes.json";
import { z } from "zod";
import { eventSchema, reduceTurn, startTurn, type StreamEvent, type TurnState } from "./events";

export const manifest = snapshot;
export const prompt = fixture.question;
export const twoPages = ["server-sent-events", "handling-errors"];
export const scopeOptions = [["both", "Both pages"], ["streaming", "Streaming only"]] as const;
export type Scope = (typeof scopeOptions)[number][0];

export function pageTitle(id: string) {
  return manifest.documents.find(doc => doc.id === id)?.title ?? id;
}

export function pageScope(ids: string[]) {
  return ids.length === manifest.documents.length
    ? "All " + ids.length + " FastAPI pages" : ids.map(pageTitle).join(" · ");
}

function restore(question: string, pages: string[], events: StreamEvent[], revision = manifest.revision) {
  const first = events[0];
  if (!first || first.type !== "status" || manifest.revision !== split.revision ||
    pages.some(id => !manifest.documents.some(doc => doc.id === id))) {
    throw new Error("Missing or stale walkthrough");
  }
  const query = { question, expected_revision: revision, document_ids: pages };
  const turn = events.reduce((state, event) => reduceTurn(state, event),
    startTurn(first.request_id, query));
  const end = turn.terminal;
  if (!end || typeof end === "string" || end.type !== "done" ||
    end.outcome === "clarification" ||
    turn.retrieval?.passages.some(p => !manifest.documents.some(doc =>
      doc.id === p.source && doc.url === p.url && doc.headings.some(h => h.anchor === p.anchor)))) {
    throw new Error("Invalid walkthrough");
  }
  return { turn, events, outcome: end.outcome };
}

export function replay(scope: Scope, raw: unknown[] = fixture[scope]) {
  const recording = restore(prompt, scope === "both" ? twoPages : twoPages.slice(0, 1),
    raw.map(e => eventSchema.parse(e)));
  if (fixture.revision !== split.revision || recording.turn.mode !== "fixture" ||
      recording.outcome !== (scope === "both" ? "answered" : "abstained")) {
    throw new Error("Unexpected starter fixture");
  }
  return recording;
}

// Phase 4's release command is the review gate. Only consume its public export format.
const bundle = z.strictObject({
  version: z.literal(1), mode: z.literal("replay"),
  run_id: z.string().regex(/^[a-f0-9]{32}$/), case_id: z.string().regex(/^D(0[1-9]|[1-3]\d|40)$/),
  variant: z.enum(["A","B","C"]), question: z.string().trim().min(1).max(1200),
  document_ids: z.array(z.string()).max(20), revision: z.string().refine(value => Object.values(indexes).includes(value)),
  events: z.array(eventSchema).min(1),
});

export function releasedTurn(raw: unknown, file: string) {
  const data = bundle.parse(raw);
  if (file !== data.case_id + "-" + data.variant + ".json") throw new Error("Replay ID mismatch");
  return restore(data.question, data.document_ids, data.events, data.revision).turn;
}

export type Example = { name: string; turn: TurnState };

export function declined(turn: TurnState) {
  return typeof turn.terminal === "object" && turn.terminal.type === "done" && turn.terminal.outcome !== "answered";
}

// Say who wrote the words. A real quote does not make a scripted reply a model answer.
export function origins(turn: TurnState, scripted: boolean) {
  if (scripted) return "Scripted example";
  if (turn.mode !== "live") return "Recorded offline test";
  return declined(turn) ? "Recorded Gemini refusal" : "Recorded Gemini answer";
}

export function groupExamples(examples: Example[]) {
  return [
    { title: "Answered", items: examples.filter(item => !declined(item.turn)) },
    { title: "Declined", items: examples.filter(item => declined(item.turn)) },
  ].filter(group => group.items.length);
}
