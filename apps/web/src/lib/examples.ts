import { readdirSync, readFileSync } from "node:fs";
import { finalTest, recorded } from "./benchmark";
import { releasedTurn, type Example } from "./replay";

// Build-time only. A missing or invalid file must stop the build instead of hiding a result.
const read = (path: string): unknown => JSON.parse(readFileSync(path, "utf8"));

export function recordedExamples(): Example[] {
  return readdirSync("public/replays").filter(name => name.endsWith(".json")).sort()
    .map(name => ({ name: name.slice(0, -5), turn: releasedTurn(read("public/replays/" + name), name) }));
}

export const recordedScore = () => recorded.parse(read("public/benchmarks/recorded.json"));

export function finalScore() {
  const result = finalTest.parse(read("../../evals/data/final.json"));
  return { ...result, right: result.answered + result.declined, asked: result.answerable + result.unanswerable };
}
