import type { Query, TurnState } from "./events";

export type Entry = {
  key: number;
  turn: TurnState;
  failure?: "unavailable" | "stale" | "quota" | "access";
  elapsed?: number;
};

type Action =
  | { type: "reset" }
  | { type: "start"; entry: Entry }
  | { type: "progress"; key: number; turn: TurnState; elapsed?: number }
  | { type: "cancel"; key: number }
  | { type: "fail"; key: number; reason: Entry["failure"] };

function pending(item: Entry) {
  return !item.failure && !item.turn.terminal;
}

export function conversation(entries: Entry[], action: Action): Entry[] {
  if (action.type === "reset") return [];
  const last = entries.at(-1);
  if (action.type === "start") {
    const prior = last && pending(last)
      ? conversation(entries, { type: "cancel", key: last.key }) : entries;
    return [...prior, action.entry];
  }
  if (!last || last.key !== action.key || !pending(last)) return entries;
  const previous = entries.slice(0, -1);
  if (action.type === "fail") return [...previous, { ...last, failure: action.reason }];
  if (action.type === "cancel") {
    return [...previous, { ...last, turn: { ...last.turn, terminal: "cancelled" } }];
  }
  const { turn } = action;
  if ((last.turn.id && turn.id !== last.turn.id) || turn.seq < last.turn.seq ||
      turn.query !== last.turn.query) return entries;
  return [...previous, { key: action.key, turn, elapsed: action.elapsed }];
}

// A follow-up may use only completed questions whose entire scope is still selected.
export function history(entries: Entry[], revision: string, pages: string[]): Query["history"] {
  return entries.flatMap(({ turn: { terminal, query } }) =>
    typeof terminal === "object" && terminal.type === "done" &&
    query.expected_revision === revision && query.document_ids?.every(id => pages.includes(id))
      ? [{ question: query.question, document_ids: query.document_ids, revision }] : []
  ).slice(-4);
}
