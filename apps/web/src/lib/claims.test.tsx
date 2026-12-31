import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, describe, expect, test, vi } from "vitest";
import app from "../../../../evals/data/evaluation.json";
import attribution from "../../../../evals/data/attribution.json";
import publicFinal from "../../../../evals/data/final.json";
import scores from "../../../../evals/data/semantic.json";
import report from "../../public/benchmarks/development.json";
import publicRecording from "../../public/benchmarks/recorded.json";
import { discrepancies, regions, type Data, type Seen } from "../../e2e/claims";
import { pinned } from "../../e2e/pinned";
import { developmentReport, evaluation, finalTest, recorded, standing, type Reviewer } from "./benchmark";
import { finalWords, recordedWords } from "./wording";

// Every result here is invented or a pinned copy, so its numbers can be written out below.
// Only the isolated-reports test about today's files reads them, and it expects no fixed number.
const first = pinned();
const now = evaluation.parse(app);
const zero = "0".repeat(64);
const older = { ...now, digest: zero, parts: { ...now.parts, app: zero } };
const fresh = { schema_version: 2, run_id: "f".repeat(32), evaluation: now };
const old = { ...fresh, evaluation: older };
const all = [...first.recorded.correct, "D29"].sort();

type Case = { final?: object; recorded?: object; search?: Reviewer; missed?: object; count?: number; recovery?: "some" | "none" | "unreviewed" | "unscored" | "uncounted"; retry?: boolean };

function data(change: Case): Data {
  const { development, semantic }: { development: Data["report"]; semantic: Data["semantic"] } = pinned();
  const { B_to_C } = development.comparisons;
  if (change.recovery === "some") B_to_C.recovered = 4;
  if (change.recovery === "unreviewed") B_to_C.recovered = null;
  if (change.recovery === "none") development.variants.B.scores = { false_refusals: { count: 0 } };
  if (change.recovery === "uncounted") development.variants.B.scores = { false_refusals: null };
  if (change.recovery === "unscored") development.variants.B.scores = null;
  if (change.retry) development.decision.retry = true;
  if (change.missed) semantic.methods.hybrid.missing_sections = change.missed;
  if (change.count !== undefined) {
    const { overall } = semantic.methods.hybrid as { overall: Record<string, number> };
    overall.complete_count = change.count;
    overall.complete_coverage_at_8 = change.count / 30;
    overall.section_recall_at_8 = Math.max(overall.section_recall_at_8!, change.count / 30);
  }
  return {
    app, semantic, report: development, attribution: { search_labels: change.search ?? "ai" },
    final: finalTest.parse({ ...first.final, ...change.final }),
    recorded: recorded.parse({ ...first.recorded, ...change.recorded }),
  };
}

const plain = (html: string) => html.replace(/<!-- -->/g, "").replace(/<[^>]*>/g, "").replace(/&#x27;/g, "'").replace(/&amp;/g, "&");

async function render(shown: Data): Promise<Seen> {
  vi.resetModules();
  const search = shown.attribution.search_labels as Reviewer;
  const past = (result: { evaluation?: unknown }) => standing(result as never, now) === "historical";
  vi.doMock("@/lib/examples", async original => ({
    ...await original<object>(),
    finalScore: () => ({ ...shown.final, right: shown.final.answered + shown.final.declined,
      asked: shown.final.answerable + shown.final.unanswerable, historical: past(shown.final), words: finalWords(shown.final as never) }),
    recordedScore: () => ({ ...shown.recorded, historical: past(shown.recorded),
      words: recordedWords(shown.recorded as never, past(shown.recorded), search) }),
  }));
  vi.doMock("@/lib/benchmark", async original => ({ ...await original<object>(), searchReviewer: search,
    // The invented reports below change one number, so the full audit rules don't apply to them.
    developmentReport: { parse: () => shown.report } }));
  vi.doMock("node:fs", async original => {
    const real = await original<typeof import("node:fs")>();
    const readFileSync = (path: string, ...rest: []) =>
      String(path).endsWith("semantic.json") ? JSON.stringify(shown.semantic) : real.readFileSync(path, ...rest);
    return { ...real, readFileSync, default: { ...real, readFileSync } };
  });
  // The browser loads this report itself. Render the same component with it directly.
  vi.doMock("@/app/benchmarks/dashboard", async original => {
    const { Results } = await original<typeof import("@/app/benchmarks/dashboard")>();
    return { default: (props: object) => <Results {...props as Parameters<typeof Results>[0]} report={shown.report as never} /> };
  });
  const [Home, About, Benchmarks] = [await import("@/app/page"), await import("@/app/about/page"), await import("@/app/benchmarks/page")];
  const html = renderToStaticMarkup(<Benchmarks.default />);
  const sections = html.split("<section").slice(1);
  const ledger = sections.find(part => part.includes('id="tests-title"'))!.split('<p class="ledger-score">').slice(1);
  const seen = { home: plain(renderToStaticMarkup(<Home.default />).split('class="example-foot">')[1]!), about: plain(renderToStaticMarkup(<About.default />)),
    rows: {}, headings: {}, sections: {} } as Seen;
  for (const name of regions) {
    seen.rows[name] = plain("<p>" + (ledger.find(part => part.includes(`href="#${name}-title"`)) ?? ""));
    seen.headings[name] = plain(new RegExp(`id="${name}-title">(.*?)</h2>`).exec(html)?.[1] ?? "");
    seen.sections[name] = plain("<section" + (sections.find(part => part.includes(`id="${name}-title"`)) ?? ">"));
  }
  return seen;
}

const cases: Record<string, Case> = {
  "the first results": {},
  "a current final test with an older recording": { final: { ...fresh, labels_pointed_out: 0 } },
  "an older final test with a current recording": { recorded: { ...fresh, commit: first.final.commit } },
  "a perfect current pair": {
    final: { ...fresh, answered: 15, declined: 5, errors: 0, reasons: {} },
    recorded: { ...fresh, commit: first.final.commit, answered: 8, errors: 0, correct: all, labels_checked_by: "person" }, search: "person" },
  "one error": { final: { ...fresh, declined: 5, errors: 1, reasons: { quota: 1 } } },
  "wrong replies and several errors": { final: { ...old, answered: 10, errors: 3, reasons: { quota: 2, timeout: 1 } } },
  "five questions left out": { final: { ...fresh, answerable: 11, answered: 11, unanswerable: 4, declined: 4, left_out: 5, errors: 0, reasons: {} } },
  "nothing answered": { final: { ...fresh, answered: 0, declined: 0, errors: 20, reasons: { provider_error: 20 } } },
  "answers and labels checked by an AI": { recorded: { ...fresh, commit: first.final.commit, answers_checked_by: "ai" } },
  "answers checked by an AI, labels by a person": { recorded: { ...old, commit: first.final.commit, answers_checked_by: "ai", labels_checked_by: "person" }, search: "person" },
  "mixed answers": { recorded: { ...fresh, commit: first.final.commit, answers_checked_by: "mixed", labels_checked_by: "person" }, search: "mixed" },
  "mixed labels": { recorded: { ...old, commit: first.final.commit, labels_checked_by: "mixed" }, search: "person" },
  "other searches missed": { missed: { D27: ["body-updates"] }, count: 29 },
  "one of the two still missed": { missed: { D30: ["path-params"] }, count: 29 },
  "nothing missed": { missed: {}, count: 30 },
  "four recovered": { recovery: "some", retry: true },
  "no wrong refusals to recover": { recovery: "none" },
  "recovery not reviewed": { recovery: "unreviewed" },
  "no answers scored": { recovery: "unscored" },
  "wrong refusals not counted": { recovery: "uncounted" },
};

test.each(Object.entries(cases))("report-aware pages stay truthful with %s", async (_, change) => {
  const shown = data(change);
  expect(discrepancies(await render(shown), shown)).toEqual([]);
});

test("report-aware rows keep a real zero and leave out what was not measured", async () => {
  const zero = await render(data({}));
  expect(zero.rows.second).toMatch(/^0 of 19/);
  for (const recovery of ["none", "unreviewed", "unscored", "uncounted"] as const) {
    const page = await render(data({ recovery }));
    expect(page.rows.second).toBe("");
  }
});

test("isolated-reports today's public files say what the pages say", async () => {
  const shown = { app, attribution, semantic: scores, report,
    final: publicFinal, recorded: publicRecording } as unknown as Data;
  expect(discrepancies(await render(shown), shown)).toEqual([]);
  expect(developmentReport.safeParse(report).success).toBe(true);
});

test("isolated-reports a new search score needs no change to the pinned one", async () => {
  const [before, after] = [data({}), data({ missed: { D12: ["cors"] }, count: 29 })];
  const [old, next] = [await render(before), await render(after)];
  expect(old.rows.search).toMatch(/^28 of 30/);
  expect(next.rows.search).toMatch(/^29 of 30/);
  // Each page is true of its own report and false of the other one.
  expect(discrepancies(old, after).join()).toMatch(/Search row should say: 29 of 30/);
  expect(discrepancies(next, before).join()).toMatch(/Search row should say: 28 of 30/);
  expect(data({})).toEqual(before);
});

describe("report-aware checks notice", () => {
  let seen: Seen;
  const truth = data({});
  beforeAll(async () => { seen = await render(truth); });
  const edit = (change: (page: Seen) => void) => {
    const page = structuredClone(seen);
    change(page);
    return discrepancies(page, truth);
  };
  const swap = (text: string, from: string, to: string) => {
    expect(text).toContain(from);
    return text.replace(from, to);
  };

  test.each<[string, (page: Seen) => void, RegExp]>([
    ["a wrong final score", p => { p.rows.final = swap(p.rows.final, "18 of 20", "19 of 20"); }, /Final test row.*18 of 20/],
    ["a longer number that contains the right one", p => { p.rows.final = swap(p.rows.final, "18 of 20", "118 of 20"); }, /Final test row/],
    ["a wrong heading", p => { p.headings.final = swap(p.headings.final, "18", "20"); }, /Final test heading/],
    ["a wrong count of declined questions", p => { p.sections.final = swap(p.sections.final, "4 of 5", "5 of 5"); }, /Declined correctly 4 of 5/],
    ["a wrong recording score", p => { p.headings.recorded = swap(p.headings.recorded, "11 of 12", "12 of 12"); }, /Recording heading.*11 of 12/],
    ["a wrong search score", p => { p.rows.search = swap(p.rows.search, "28 of 30", "29 of 30"); }, /Search row.*28 of 30/],
    ["a wrong recovery score", p => { p.rows.second = swap(p.rows.second, "0 of 19", "10 of 19"); }, /Second search row.*0 of 19/],
    ["an old score shown as current", p => { p.sections.final = swap(p.sections.final, "Historical", "Current version"); }, /should not say: Current version/],
    ["a home page without the qualifier", p => { p.home = swap(p.home, " by an earlier version", ""); }, /Home should say: by an earlier version/],
    ["a person credited for an AI's labels", p => { p.rows.recorded = swap(p.rows.recorded, "Expected answers checked by an AI", "Expected answers checked by a person"); }, /Recording row.*by an AI/],
    ["a person credited for the search labels", p => { p.rows.search = swap(p.rows.search, "by an AI", "by a person"); }, /Search row.*by an AI/],
    ["a missing row", p => { p.rows.second = ""; }, /Second search row/],
    ["an invented reason to keep searching", p => { p.headings.second = "When a second search helps"; }, /Second search heading should not say/],
  ])("%s", (_, change, message) => {
    expect(edit(change).join("\n")).toMatch(message);
  });

  test("an old story told about a new result", async () => {
    const shown = data({ final: fresh, recorded: { ...fresh, commit: first.final.commit, answers_checked_by: "ai" } });
    const problems = discrepancies(seen, shown).join("\n");
    expect(problems).toMatch(/Final test should not say: Claude pointed out/);
    expect(problems).toMatch(/Recording should not say: with its quotes by hand/);
    expect(problems).toMatch(/About should not say: Both misses in the final test/);
  });
});

test("report-aware pages refuse a matching fingerprint on other parts", () => {
  const forged = { ...now, parts: { ...now.parts, prompts: zero } };
  expect(() => standing(finalTest.parse({ ...first.final, ...fresh, evaluation: forged }), now)).toThrow("something else");
  expect(() => standing(finalTest.parse({ ...first.final, ...fresh, split_id: zero }), now)).toThrow("something else");
});
