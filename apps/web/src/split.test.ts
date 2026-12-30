import { expect, test } from "vitest";
import split from "../../../evals/data/split.json";
import { benchmark, summarize } from "./split";

test("the sealed split exposes only aggregate counts and fingerprints", () => {
  expect(Object.keys(split).sort()).toEqual([
    "counts", "development_hash", "heldout_hash", "revision", "split_id", "version",
  ]);
  expect(benchmark).toMatchObject({ development: 40, heldout: 20, total: 60 });
  expect(benchmark.rows.map((row) => row.total)).toEqual([20, 15, 10, 15]);
});

test("invalid counts cannot silently turn into zeros", () => {
  const counts = structuredClone(split.counts);
  counts.heldout.exact = -1;
  expect(() => summarize(counts)).toThrow("Invalid benchmark counts");
});
