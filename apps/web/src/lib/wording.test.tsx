import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, test, vi } from "vitest";
import app from "../../../../evals/data/evaluation.json";
import attribution from "../../../../evals/data/attribution.json";
import { evaluation, finalTest, recorded, searchReviewer, standing } from "./benchmark";
import { finalWords, recordedWords } from "./wording";

// A pinned copy, so a newly published result can't break these tests or inherit this story.
const { final: finalRun, recorded: recordedRun } = JSON.parse(readFileSync("../../tests/fixtures/first-results.json", "utf8"));
const now = evaluation.parse(app);
const zero = "0".repeat(64);
const older = { ...now, digest: zero, parts: { ...now.parts, app: zero } };
const fresh = { schema_version: 2, run_id: "f".repeat(32), evaluation: now };
const finalOf = (change: object) => finalTest.parse({ ...finalRun, ...fresh, ...change });
const recordedOf = (change: object) => recorded.parse({ ...recordedRun, ...fresh, commit: finalRun.commit, ...change });
const all = [...recordedRun.correct, "D29"].sort();

test("the published results keep their own words and reviewers", () => {
  const words = finalWords(finalTest.parse(finalRun));
  expect(words.outcome).toBe("Every reply the app gave was right. The other two questions got no reply, because a request to Gemini failed and the app didn’t try again. They count as wrong.");
  expect(words.review).toContain("Among the expected answers I found two, and Claude pointed out the other two.");
  const score = recordedWords(recorded.parse(recordedRun), true, "ai");
  expect(score).toMatchObject({ title: "Earlier recording", verdict: "handled correctly",
    outcome: "One question failed before getting an answer, and it counts as wrong.",
    labels: "So far only an AI has checked the expected answers for this test and the ones below." });
  expect(score.review).toContain("by hand");
});

test("a published result cannot be given another reviewer", () => {
  for (const change of [{ labels_checked_by: "person" }, { labels_checked_by: "mixed" }, { answers_checked_by: "ai" }, { run_id: "f".repeat(32) }]) {
    expect(recorded.safeParse({ ...recordedRun, ...change }).success).toBe(false);
  }
  expect(finalTest.safeParse({ ...finalRun, run_id: "f".repeat(32) }).success).toBe(false);
});

test("the search test follows today's reviews, not the recording's", () => {
  // Read, not imported: the site's own build never receives these two files.
  const data = (name: string) => JSON.parse(readFileSync("../../evals/data/" + name + ".json", "utf8"));
  const development: { cases: { id: string; expected: string }[] } = data("development");
  const reviews: Record<string, { reviewer: string }> = data("reviews");
  const answerable = development.cases.filter(c => c.expected === "answer").map(c => c.id);
  const names = new Set(answerable.map(id => reviews[id]!.reviewer));
  const kinds = new Set([...names].map(name => name === "claude (AI)" ? "ai" : "person"));
  expect(searchReviewer).toBe(kinds.size > 1 ? "mixed" : [...kinds][0]);
  expect(attribution.search_labels).toBe(searchReviewer);
});

test.each([
  [{ answered: 15, declined: 5, errors: 0, reasons: {} }, "Every reply the app gave was right. Every question got a reply."],
  [{ answered: 15, declined: 4, errors: 1, reasons: { quota: 1 } },
    "Every reply the app gave was right. The other question got no reply, because a usage limit was reached. It counts as wrong."],
  [{ answered: 11, declined: 5, errors: 4, reasons: { provider_error: 2, timeout: 1, invalid_json: 1 } },
    "Every reply the app gave was right. The other four questions got no reply: two because a request to Gemini failed, one because it took too long and one because the evidence check failed. They count as wrong."],
  [{ answered: 14, declined: 5, errors: 0, reasons: {} }, "One of the 20 replies was wrong. Every question got a reply."],
  [{ answered: 12, declined: 4, errors: 1, reasons: { unavailable: 1 } },
    "Three of the 19 replies were wrong. The other question got no reply, because a service was unavailable. It counts as wrong."],
  [{ answered: 13, declined: 5, answerable: 13, left_out: 2, errors: 0, reasons: {} },
    "Every reply the app gave was right. Every question got a reply. Two more questions were left out before the test, because their expected answers weren’t approved."],
  [{ answered: 0, declined: 0, errors: 20, reasons: { provider_error: 20 } },
    "The app gave no reply to any question. All 20 got no reply, because a request to Gemini failed. They count as wrong."],
])("final test words follow the counts %#", (change, outcome) => {
  const words = finalWords(finalOf(change));
  expect(words.outcome).toBe(outcome);
  // Stories about the published run stay with it.
  expect(words.outcome + words.review + words.checked).not.toMatch(/\bI\b|Claude|try again/);
});

test("help given to a reviewer is always mentioned", () => {
  expect(finalWords(finalOf({ labels_pointed_out: 0 }))).toMatchObject({ reviewer: "Checked by a person" });
  const helped = finalWords(finalOf({ labels_pointed_out: 3 }));
  expect(helped.review).toContain("three of the four had to be pointed out");
  expect(helped.reviewer).toContain("with an AI’s help");
});

test("an AI's check is never credited to a person", () => {
  const ai = recordedWords(recordedOf({ answers_checked_by: "ai" }), false, "person");
  expect(ai).toMatchObject({ title: "Recording", verdict: "passed an AI check", answered: "Answers that passed" });
  expect(ai.review).toContain("No person has checked them yet");
  expect(ai.labels).toBe("So far only an AI has checked the expected answers for this test.");
  const mixed = recordedWords(recordedOf({ answers_checked_by: "mixed", labels_checked_by: "mixed" }), false, "ai");
  for (const text of [mixed.review, mixed.labels]) expect(text).toMatch(/person checked some .*an AI checked the rest/);
  expect(mixed.verdict).toBe("passed a check");
  const person = recordedWords(recordedOf({ labels_checked_by: "person" }), false, "ai");
  expect(person.labels).toBe("");
  expect(person.review).toMatch(/^A person compared/);
});

test("recorded words count wrong replies apart from errors", () => {
  const words = (change: object) => recordedWords(recordedOf(change), false, "ai").outcome;
  expect(words({ answered: 8, errors: 0, correct: all })).toBe("Every question got a reply.");
  expect(words({ errors: 0 })).toBe("One reply didn’t pass. Every question got a reply.");
  expect(words({ answered: 5, correct: recordedRun.correct.slice(2), errors: 2 }))
    .toBe("One reply didn’t pass. Two questions failed before getting an answer, and they count as wrong.");
  for (const change of [{ errors: 2 }, { answered: 8 }, { correct: recordedRun.correct.slice(1) }]) {
    expect(() => recordedOf(change)).toThrow();
  }
  for (const change of [{ reasons: { provider_error: 1 } }, { reasons: { provider_error: 2, quota: 0 } }, { answered: 15 }]) {
    expect(() => finalOf(change)).toThrow();
  }
});

async function render(final: ReturnType<typeof finalOf>, score: ReturnType<typeof recordedOf>) {
  vi.resetModules();
  const past = (r: { evaluation?: typeof now }) => standing(r, now) === "historical";
  vi.doMock("@/lib/examples", () => ({
    finalScore: () => ({ ...final, right: final.answered + final.declined, asked: final.answerable + final.unanswerable,
      historical: past(final), words: finalWords(final) }),
    recordedScore: () => ({ ...score, historical: past(score), words: recordedWords(score, past(score), searchReviewer) }),
  }));
  const pages = [await import("@/app/benchmarks/page"), await import("@/app/about/page")];
  return pages.map(({ default: Page }) => renderToStaticMarkup(<Page />).replace(/<[^>]*>/g, "").replace(/\s+/g, " "));
}

test("the pages describe a perfect new result without the old one's story", async () => {
  const perfect = { answered: 15, declined: 5, errors: 0, reasons: {}, labels_pointed_out: 0 };
  const [benchmarks, about] = await render(finalOf(perfect),
    recordedOf({ answered: 8, errors: 0, correct: all, labels_checked_by: "person" }));
  expect(benchmarks).toContain("Final test: 20 of 20 handled correctly");
  expect(benchmarks).toContain("Recording: 12 of 12 handled correctly");
  expect(benchmarks).toContain("Current version");
  for (const text of [benchmarks!, about!]) {
    expect(text).toContain("Every question got a reply.");
    expect(text).not.toMatch(/Earlier recording|got no reply|Claude pointed|Both misses|one miss|app has changed|an earlier set/);
  }
});

test("the pages describe a worse, older result truthfully", async () => {
  const [benchmarks, about] = await render(
    finalOf({ evaluation: older, answered: 10, declined: 4, errors: 3, reasons: { quota: 2, provider_error: 1 } }),
    recordedOf({ evaluation: older, answers_checked_by: "mixed" }));
  expect(benchmarks).toContain("Final test: 14 of 20 handled correctly");
  expect(benchmarks).toContain("Earlier recording: 11 of 12 passed a check");
  expect(benchmarks).toContain("Answers checked by a person and an AI");
  for (const text of [benchmarks!, about!]) {
    expect(text).toContain("Three of the 17 replies were wrong.");
    expect(text).toContain("two because a usage limit was reached and one because a request to Gemini failed");
    expect(text).toContain("The app has changed since");
    expect(text).not.toMatch(/Every reply|all of them were right|Both misses/);
  }
});
