import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import sample from "../../../../fixtures/stream-v1.json";
import { eventSchema, reduceTurn, startTurn } from "@/lib/events";
import { Answer } from "./answer";

const events = sample.map(e => eventSchema.parse(e));
const first = events[0]!;
const query = { expected_revision: first.revision, document_ids: ["server-sent-events"], question: "Which statement repeats?" };
const ref = sample[3]!.citations![0]!;

function show(patch: object) {
  const done = eventSchema.parse({ ...sample.at(-1), ...patch });
  const turn = [...events.slice(0, -1), done].reduce(reduceTurn, startTurn(first.request_id, query));
  return renderToStaticMarkup(<Answer turn={turn} />);
}

test("an answer shows the docs' code with a link to its section", () => {
  const html = show({ example: { passage_id: ref.passage_id, start: ref.start, end: ref.end, code: ref.quote } });
  expect(html).toContain("Code from the docs");
  expect(html).toMatch(/href="https:\/\/fastapi\.tiangolo\.com\/tutorial\/[^"]+#example"/);
});

test("an answer without code says so, and never looks like a failure", () => {
  const html = show({ message: "The cited passages have no complete code example." });
  expect(html).toContain("no complete code example");
  expect(html).not.toContain("No complete answer");
  expect(show({})).not.toContain("Code from the docs");
});
