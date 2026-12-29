import { expect, test } from "vitest";
import fixture from "../../../../fixtures/walkthrough.json";
import indexes from "../../../../retrieval/indexes.json";
import { groupExamples, origins, releasedTurn, replay, twoPages } from "./replay";

// Simulated recordings. They exercise the public export format, not a real Gemini run.
function recording(scope: "both" | "streaming", id: string, mode: "live" | "fixture") {
  const revision = mode === "live" ? indexes["gemini-embedding-2"] : fixture.revision;
  const events = fixture[scope].map(event => ({
    ...event, revision,
    ...("mode" in event && { mode }),
    ...("provider" in event && { provider: mode === "live" ? "gemini" : "fixture" }),
    ...("passages" in event && { passages: event.passages!.map(p => ({ ...p, revision })) }),
  }));
  const name = id + "-B";
  return { name, turn: releasedTurn({
    version: 1, mode: "replay", run_id: "a".repeat(32), case_id: id, variant: "B", question: fixture.question,
    document_ids: scope === "both" ? twoPages : twoPages.slice(0, 1), revision, events,
  }, name + ".json") };
}

test("recordings are grouped by outcome without empty groups", () => {
  const answered = recording("both", "D01", "live");
  const refused = recording("streaming", "D31", "live");
  expect(groupExamples([refused, answered]).map(g => [g.title, g.items.map(i => i.name)]))
    .toEqual([["Answered", ["D01-B"]], ["Declined", ["D31-B"]]]);
  expect(groupExamples([refused]).map(g => g.title)).toEqual(["Declined"]);
  expect(groupExamples([])).toEqual([]);
});

test("only live recordings are credited to Gemini", () => {
  expect(origins(recording("both", "D01", "live").turn, false)).toBe("Recorded Gemini answer");
  expect(origins(recording("streaming", "D31", "live").turn, false)).toBe("Recorded Gemini refusal");
  expect(origins(recording("both", "D01", "fixture").turn, false)).toBe("Recorded offline test");
  expect(origins(replay("both").turn, true)).toBe("Scripted example");
});
