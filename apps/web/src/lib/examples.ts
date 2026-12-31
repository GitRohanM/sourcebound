import { readdirSync, readFileSync } from "node:fs";
import { evaluation, finalTest, recorded, searchReviewer, standing } from "./benchmark";
import { releasedTurn, type Example } from "./replay";
import { finalWords, recordedWords } from "./wording";

// Build-time only. A missing or invalid file must stop the build instead of hiding a result.
const read = (path: string): unknown => JSON.parse(readFileSync(path, "utf8"));

export function recordedExamples(): Example[] {
  return readdirSync("public/replays").filter(name => name.endsWith(".json")).sort()
    .map(name => ({ name: name.slice(0, -5), turn: releasedTurn(read("public/replays/" + name), name) }));
}

const app = () => evaluation.parse(read("../../evals/data/evaluation.json"));

export function recordedScore() {
  const result = recorded.parse(read("public/benchmarks/recorded.json"));
  const historical = standing(result, app()) === "historical";
  return { ...result, historical, words: recordedWords(result, historical, searchReviewer) };
}

export function finalScore() {
  const result = finalTest.parse(read("../../evals/data/final.json"));
  return { ...result, right: result.answered + result.declined, asked: result.answerable + result.unanswerable,
    historical: standing(result, app()) === "historical", words: finalWords(result) };
}
