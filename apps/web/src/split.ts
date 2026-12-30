import split from "../../../evals/data/split.json";

const labels = {
  conceptual: "Conceptual paraphrases",
  exact: "Exact terms and flags",
  multi: "Multiple sections",
  insufficient: "Insufficient evidence",
} as const;

export function summarize(counts: typeof split.counts) {
  const rows = (Object.keys(labels) as (keyof typeof labels)[]).map((key) => {
    const development = counts.development[key];
    const heldout = counts.heldout[key];
    if (![development, heldout].every((n) => Number.isSafeInteger(n) && n >= 0)) {
      throw new Error("Invalid benchmark counts");
    }
    return { label: labels[key], development, heldout, total: development + heldout };
  });
  const development = rows.reduce((sum, row) => sum + row.development, 0);
  const heldout = rows.reduce((sum, row) => sum + row.heldout, 0);
  return { rows, development, heldout, total: development + heldout };
}

export const benchmark = summarize(split.counts);
export const revision = split.revision.slice(0, 12);
