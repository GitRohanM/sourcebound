/** Run on Node 24 against the local fixture API. No provider keys required. */
import assert from "node:assert/strict";
import { ask, jsonClient } from "../src/lib/client.ts";
import { evidenceFor } from "../src/lib/events.ts";

const url = process.env.SOURCEBOUND_TEST_API ?? "http://127.0.0.1:8000";
const { data } = await jsonClient(url).documents();
assert(data?.revision, "Publish a fixture corpus first");
const question = "In FastAPI's POST chat stream example, which response class streams events, " +
  "and which exception should I handle for invalid request bodies?";
const query = {
  question,
  document_ids: ["server-sent-events","handling-errors"],
  expected_revision: data.revision,
};
const both = await ask(url, query, AbortSignal.timeout(20000), () => {});
assert.equal(both.mode,"fixture");
assert.deepEqual(both.claims.map(c => c.provider),["fixture","fixture"]);
assert(both.terminal && typeof both.terminal !== "string" && both.terminal.type === "done");
assert.equal(both.terminal.outcome, "answered");
for (const [i, claim] of both.claims.entries()) {
  const ref = claim.citations[0]!;
  const p = both.retrieval?.passages.find(p => p.id === ref.passage_id);
  assert(p && p.source === query.document_ids[i]);
  const term = i === 0 ? "EventSourceResponse" : "RequestValidationError";
  assert(claim.text.includes(term) && evidenceFor(p,ref).quote.includes(term));
}
const narrowed = await ask(url,{
  ...query, document_ids: ["server-sent-events"],
  history: [{ question, document_ids: query.document_ids,revision:data.revision }],
},AbortSignal.timeout(20000), () => {});
assert.notEqual(narrowed.id,both.id);
assert.equal(narrowed.claims.length,0);
assert(narrowed.retrieval?.passages.every(p => p.source === "server-sent-events"));
assert(narrowed.terminal && typeof narrowed.terminal !== "string" && narrowed.terminal.type === "done");
assert.equal(narrowed.terminal.outcome,"abstained");
assert.match(narrowed.terminal.message,/invalid request bodies/);
assert(!narrowed.terminal.message.includes("RequestValidationError"));
console.log("Two verified citations. Narrowed scope abstained without the removed fact.");
