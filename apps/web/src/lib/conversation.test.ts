import { expect, test } from "vitest";
import { conversation, history } from "./conversation";
import { manifest, releasedTurn, replay, twoPages } from "./replay";
import { startTurn } from "./events";
import fixture from "../../../../fixtures/walkthrough.json";

const { turn, events } = replay("both");
const entry = { key: 1, turn: startTurn("", turn.query) };

test("public replay imports require a development ID, matching file, scope and supported stream version", () => {
  const data = {
    version: 1, mode: "replay", run_id: "1".repeat(32), case_id: "D01", variant: "B",
    question: fixture.question, document_ids: twoPages, revision: manifest.revision, events,
  };
  expect(releasedTurn(data, "D01-B.json")).toEqual(turn);
  expect(() => releasedTurn(data, "D01-C.json")).toThrow();
  expect(() => releasedTurn({ ...data, case_id: "H01" }, "H01-B.json")).toThrow();
  expect(() => releasedTurn({ ...data, version: 2 }, "D01-B.json")).toThrow();
  expect(() => releasedTurn({ ...data, document_ids: [twoPages[0]] }, "D01-B.json")).toThrow();
});

test("the two public scopes are independently checked against the same manifest", () => {
  expect(manifest.documents).toHaveLength(20);
  expect(turn.claims).toHaveLength(2);
  expect(turn.retrieval?.passages.map(p => p.source)).toEqual(twoPages);
  const partial = replay("streaming").turn;
  expect(partial.terminal).toMatchObject({ outcome: "abstained", attempt: 2 });
  expect(JSON.stringify(partial)).not.toContain("RequestValidationError");
  expect(() => replay("both", fixture.streaming)).toThrow();
  expect(() => replay("both", events.slice(0, -1))).toThrow();
  expect(() => replay("both", [{ ...events[0], revision: "0".repeat(64) }, ...events.slice(1)])).toThrow();
});

test("a cancelled or superseded request cannot replace a later reply", () => {
  const started = conversation([], { type: "start", entry });
  const progress = { type: "progress", key: 1, turn } as const;
  const cancelled = conversation(started, { type: "cancel", key: 1 });
  expect(conversation(cancelled, progress)).toBe(cancelled);
  const next = conversation(started, { type: "start", entry: { ...entry, key: 2 } });
  expect(next[0]?.turn.terminal).toBe("cancelled");
  expect(conversation(next, progress)).toBe(next);
  const pending = conversation(started, { ...progress, turn: { ...turn, terminal: undefined } });
  expect(conversation(pending, { ...progress, turn: { ...turn, id: "other" } })).toBe(pending);
  expect(conversation(pending, progress).at(-1)?.turn.terminal).toMatchObject({ outcome: "answered" });
});

test("history excludes removed scopes, old revisions and incomplete turns", () => {
  const entries = Array.from({ length: 6 }, (_, key) => ({ key, turn }));
  expect(history(entries, manifest.revision, twoPages)).toHaveLength(4);
  expect(history(entries, manifest.revision, twoPages.slice(0,1))).toEqual([]);
  expect(history(entries, "0".repeat(64), twoPages)).toEqual([]);
  expect(history([entry], manifest.revision, twoPages)).toEqual([]);
});
