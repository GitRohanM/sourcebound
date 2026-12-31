// Copies of the first public results, for tests that expect their exact numbers. A newly published
// result can't change them. They are read, not imported, because site uploads leave tests out.
import { readFileSync } from "node:fs";
import split from "../../../evals/data/split.json" with { type: "json" };
import indexes from "../../../retrieval/indexes.json" with { type: "json" };

const read = (name: string) => JSON.parse(readFileSync("../../tests/fixtures/" + name + ".json", "utf8"));

/** A fresh copy each time, so one test can't change what the next one sees. */
export function pinned() {
  const { final, recorded } = read("first-results");
  const { development, semantic } = read("first-reports");
  // The site only accepts reports about today's index and questions. Those IDs aren't scores.
  Object.assign(semantic, { revision: indexes["gemini-embedding-2"], split_id: split.split_id });
  Object.assign(development.run.config, {
    corpus: indexes["fixture-words-v3"], split_id: split.split_id, dataset: split.development_hash,
  });
  return { final, recorded, development, semantic };
}
