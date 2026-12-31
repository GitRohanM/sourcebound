// What the pages have to say about the saved results, worked out from the numbers alone.
// This never calls the site's own formatter, so a mistake there can't approve itself.

type Reviewer = "ai" | "person" | "mixed";
type Result = {
  schema_version: number; run_id: string; commit?: string; evaluation?: { digest: string };
  answered: number; answerable: number; declined: number; unanswerable: number; errors: number;
  answers_checked_by: string; labels_checked_by: string;
};
export type Data = {
  app: { digest: string };
  final: Result & { commit: string };
  recorded: Result & { correct: string[] };
  attribution: { search_labels: string };
  semantic: { methods: { hybrid: { overall: { n: number; complete_count: number }; missing_sections: object } } };
  report: {
    decision: { retry: boolean };
    comparisons: { B_to_C: { recovered: number | null } };
    variants: { B: { scores: { false_refusals: { count: number } | null } | null } };
  };
};
export const regions = ["final", "recorded", "search", "second"] as const;

// Each section is always present. Only a measured recovery rate gets a score link.
export function scoreTargets(report: Data["report"]) {
  const declined = report.variants.B.scores?.false_refusals?.count ?? 0;
  const measured = declined > 0 && report.comparisons.B_to_C.recovered !== null;
  return regions.filter(name => name !== "second" || measured).map(name => "#" + name + "-title");
}

type Region = (typeof regions)[number];
// Plain text, read by element ID or link target. A missing row or region is an empty string.
export type Seen = { home: string; about: string } & Record<"rows" | "headings" | "sections", Record<Region, string>>;

// These two runs have a story of their own. No other result may tell it.
const first = { final: "35b11cc7b44944418d7f7e90ce248afe", recorded: "b2bcacef8dc34534a4f188c375b519ea" };
const reviewers: Record<Reviewer, string> = { ai: "an AI", person: "a person", mixed: "a person and an AI" };
const verdicts: Record<Reviewer, string> = { ai: "passed an AI check", person: "handled correctly", mixed: "passed a check" };

const squash = (text: string) => text.replace(/\s+/g, "");
// Whitespace differs between a browser and static HTML. "8 of 20" must not match inside "18 of 20".
function says(text: string, claim: string) {
  const escaped = squash(claim).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp((/^\d/.test(escaped) ? "(?<!\\d)" : "") + escaped + (/\d$/.test(escaped) ? "(?!\\d)" : "")).test(squash(text));
}

export function discrepancies(seen: Seen, data: Data): string[] {
  const { app, final, recorded, semantic, report } = data;
  const found: string[] = [];
  const must = (where: string, text: string, ...claims: string[]) => {
    for (const claim of claims) if (!says(text, claim)) found.push(where + " should say: " + claim);
  };
  const never = (where: string, text: string, ...claims: string[]) => {
    for (const claim of claims) if (says(text, claim)) found.push(where + " should not say: " + claim);
  };
  // Say one thing, and never any of the others.
  const only = (where: string, text: string, right: string, all: string[]) => {
    must(where, text, right);
    never(where, text, ...all.filter(other => other !== right && !says(right, other)));
  };
  const old = (result: Result) => result.evaluation?.digest !== app.digest;
  const { rows, headings, sections, home, about } = seen;

  const asked = final.answerable + final.unanswerable;
  const right = final.answered + final.declined;
  const score = right + " of " + asked;
  const age = old(final) ? "Earlier version " : "Current version ";
  must("Final test row", rows.final, score, "Checked by a person", age + final.commit.slice(0, 7), "used up");
  must("Final test heading", headings.final, "Final test: " + score + " handled correctly");
  only("Final test", sections.final, old(final) ? "Historical · evaluated at" : "Current version · evaluated at",
    ["Historical · evaluated at", "Current version · evaluated at"]);
  must("Final test", sections.final, final.commit.slice(0, 7),
    "Answered correctly " + final.answered + " of " + final.answerable,
    "Declined correctly " + final.declined + " of " + final.unanswerable);
  must("Home", home, score + " final test questions were handled correctly");
  must("About", about, "used " + asked + " questions", "handled " + right + " correctly",
    final.answered + " of " + final.answerable + " answers", final.declined + " of " + final.unanswerable + " refusals");
  for (const [where, text, claim] of [["Home", home, "by an earlier version"],
    ["Final test", sections.final, "The app has changed since then"], ["About", about, "The app has changed since"]] as const) {
    (old(final) ? must : never)(where, text, claim);
  }
  const perfect = right + final.errors === asked && right > 0;
  for (const [where, text] of [["Final test", sections.final], ["About", about]] as const) {
    (perfect ? must : never)(where, text, "Every reply the app gave was right");
    (final.errors ? must : never)(where, text, "got no reply");
    if (final.errors) must(where, text, final.errors === 1 ? "It counts as wrong" : "They count as wrong");
  }
  const story = final.run_id === first.final ? must : never;
  story("Final test", sections.final, "Claude pointed out the other two", "I checked the expected answers");
  story("About", about, "Both misses in the final test", "I checked every reply by hand");

  const total = recorded.answerable + recorded.unanswerable;
  const recording = recorded.correct.length + " of " + total;
  const title = old(recorded) ? "Earlier recording" : "Recording";
  const answers = recorded.answers_checked_by as Reviewer;
  const labels = recorded.labels_checked_by as Reviewer;
  must("Recording row", rows.recorded, title, recording, "Answers checked by " + reviewers[answers] + (answers === "person" ? "Expected" : ""),
    "Expected answers checked by " + reviewers[labels] + "Gemini", old(recorded) ? "Earlier version" : "Current version", "built around these");
  must("Recording heading", headings.recorded, title + ": " + recording + " " + verdicts[answers]);
  if (!old(recorded)) never("Recording heading", headings.recorded, "Earlier");
  must("Recording", sections.recorded, recorded.answered + " of " + recorded.answerable, recorded.declined + " of " + recorded.unanswerable);
  if (recorded.commit) must("Recording", sections.recorded, recorded.commit.slice(0, 7));
  const checks: Record<Reviewer, string> = { person: "with its quotes by hand", ai: "No person has checked them yet",
    mixed: "A person checked some of the answers and an AI checked the rest" };
  only("Recording", sections.recorded, checks[answers], Object.values(checks));
  (answers === "person" ? never : must)("Recording", sections.recorded, "provisional");
  if (recorded.run_id !== first.recorded) never("Recording", sections.recorded, "I compared");
  const expected = ["only an AI has checked the expected answers", "A person checked some of the expected answers"];
  if (labels === "person") never("Recording", sections.recorded, ...expected);
  else only("Recording", sections.recorded, expected[labels === "ai" ? 0 : 1]!, expected);
  must("About", about, (old(recorded) ? "an earlier" : "a separate") + " set of twelve questions");
  (recorded.run_id === first.recorded ? must : never)("About", about, "that question passed all eight times");

  const { overall, missing_sections } = semantic.methods.hybrid;
  must("Search row", rows.search, overall.complete_count + " of " + overall.n,
    "Expected answers checked by " + reviewers[data.attribution.search_labels as Reviewer] + "Gemini", "written answer");
  must("Search", sections.search, "The app combines both and managed " + overall.complete_count);
  const explained = Object.keys(missing_sections).sort().join() === "D24,D30";
  (explained ? must : never)("Search", sections.search, "The two questions the combined search missed",
    "D24 asks for two web addresses", "D30 asks for a number limit");

  const wronged = report.variants.B.scores?.false_refusals?.count;
  const { recovered } = report.comparisons.B_to_C;
  if (wronged && recovered !== null) must("Second search row", rows.second, recovered + " of " + wronged, "not how good answers are");
  else if (rows.second) found.push("Second search row should be left out");
  only("Second search heading", headings.second, report.decision.retry ? "When a second search helps" : "A second search didn’t help",
    ["When a second search helps", "A second search didn’t help"]);
  return found;
}
