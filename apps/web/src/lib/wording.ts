import type { FinalTest, Recorded, Reviewer } from "./benchmark";

// What the pages say about a result comes from its saved fields. A story about one run is
// shown only for that run, so a new result can't inherit it.
export const told = { final: "35b11cc7b44944418d7f7e90ce248afe", recording: "b2bcacef8dc34534a4f188c375b519ea" };

const words = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"];
const word = (n: number) => words[n] ?? String(n);
const capital = (text: string) => text[0]!.toUpperCase() + text.slice(1);
const list = (items: string[]) => items.length < 2 ? items.join("")
  : items.slice(0, -1).join(", ") + " and " + items.at(-1);
const sentences = (...parts: (string | false)[]) => parts.filter(Boolean).join(" ");

export const by: Record<Reviewer, string> = { ai: "an AI", person: "a person", mixed: "a person and an AI" };

const causes: Record<string, string> = {
  provider_error: "a request to Gemini failed",
  quota: "a usage limit was reached",
  timeout: "it took too long",
  citation: "a quote didn’t match its page",
  generation: "writing the answer failed",
  unavailable: "a service was unavailable",
};
const cause = (reason: string) => causes[reason] ?? "the evidence check failed";

function failures(reasons: Record<string, number>) {
  const counts = new Map<string, number>();
  for (const [reason, n] of Object.entries(reasons)) counts.set(cause(reason), (counts.get(cause(reason)) ?? 0) + n);
  const [first, ...rest] = [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  if (!first) return "";
  return rest.length ? ": " + list([first, ...rest].map(([text, n]) => word(n) + " because " + text)) : ", because " + first[0];
}

export function finalWords(result: FinalTest) {
  const known = result.run_id === told.final;
  const asked = result.answerable + result.unanswerable;
  const right = result.answered + result.declined;
  const replies = asked - result.errors;
  const wrong = replies - right;
  const { errors, left_out: left, labels_pointed_out: helped } = result;
  return {
    known,
    outcome: sentences(
      !replies ? "The app gave no reply to any question." : !wrong ? "Every reply the app gave was right."
        : `${capital(word(wrong))} of the ${word(replies)} replies ${wrong === 1 ? "was" : "were"} wrong.`,
      !errors ? "Every question got a reply." : `${replies ? "The other " + (errors === 1 ? "question" : word(errors) + " questions") :
        "All " + word(errors)} got no reply${failures(result.reasons)}${known ? " and the app didn’t try again" : ""}. ${
        errors === 1 ? "It counts" : "They count"} as wrong.`,
      left > 0 && `${capital(word(left))} more ${left === 1 ? "question was" : "questions were"} left out before the test, because ${
        left === 1 ? "its expected answer wasn’t" : "their expected answers weren’t"} approved.`,
    ),
    checked: known ? "I checked every reply by hand." : "A person checked every reply by hand.",
    review: known
      ? "I checked the expected answers before the run and the app’s replies after it. Claude, an AI, explained the technical parts in plain words. Each time, four wrong answers were mixed in to test my attention. Among the expected answers I found two, and Claude pointed out the other two. Among the replies I found all four."
      : sentences("A person checked the expected answers before the run and the app’s replies after it. Each time, four wrong answers were mixed in, and the check counted only if all four were turned down.",
        helped > 0 && `Among the expected answers, ${word(helped)} of the four had to be pointed out.`),
    reviewer: "Checked by a person" + (known || helped > 0 ? ", with an AI’s help" : ""),
  };
}

export function recordedWords(result: Recorded, historical: boolean, search: Reviewer) {
  const known = result.run_id === told.recording;
  const total = result.answerable + result.unanswerable;
  const { errors, answers_checked_by: answers, labels_checked_by: labels } = result;
  const wrong = total - result.correct.length - errors;
  const person = answers === "person";
  return {
    known,
    title: historical ? "Earlier recording" : "Recording",
    verdict: { person: "handled correctly", ai: "passed an AI check", mixed: "passed a check" }[answers],
    answered: person ? "Answered correctly" : "Answers that passed",
    declined: person ? "Declined correctly" : "Refusals that passed",
    review: {
      person: known ? "I compared every answer with its quotes by hand, with four wrong ones mixed in here too."
        : "A person compared every answer with its quotes by hand, with four wrong ones mixed in here too.",
      ai: "Another AI, Claude, compared every answer with its quotes. No person has checked them yet, so this score is provisional.",
      mixed: "A person checked some of the answers and an AI checked the rest, so this score is provisional.",
    }[answers],
    outcome: sentences(
      wrong > 0 && `${capital(word(wrong))} ${wrong === 1 ? "reply" : "replies"} didn’t pass.`,
      errors > 0 ? `${capital(word(errors))} ${errors === 1 ? "question" : "questions"} failed before getting an answer, and ${
        errors === 1 ? "it counts" : "they count"} as wrong.` : "Every question got a reply.",
    ),
    labels: labels === "ai" ? `So far only an AI has checked the expected answers for this test${search === "ai" ? " and the ones below" : ""}.`
      : labels === "mixed" ? "A person checked some of the expected answers for this test and an AI checked the rest." : "",
  };
}

export const ms = (value: number | null) => value === null ? "—" : value.toFixed(1) + " ms";
export const ratio = (f?: { count: number; total: number } | null) => f?.total
  ? (100 * f.count / f.total).toFixed(1) + "% (" + f.count + "/" + f.total + ")" : "—";
