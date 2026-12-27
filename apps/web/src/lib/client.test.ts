import { expect, test, vi } from "vitest";
import sample from "../../../../fixtures/stream-v1.json";
import { ask, consume } from "./client";
import { eventSchema, evidenceFor, reduceTurn, startTurn, type TurnState } from "./events";

const events = sample.map((e) => eventSchema.parse(e));
const id = events[0]!.request_id;
const query = {
  expected_revision: events[0]!.revision,
  document_ids: ["server-sent-events"], question: "Which statement repeats?",
};

function encode(data: unknown[]) {
  return new TextEncoder().encode(": heartbeat\r\n\r\n" +
    data.map((e) => "data: " + JSON.stringify(e) + "\r\n\r\n").join(""));
}

function stream(data: unknown[], split = false) {
  const bytes = encode(data);
  return new ReadableStream<Uint8Array>({
    start(controller) {
      if (split) for (const b of bytes) controller.enqueue(Uint8Array.of(b));
      else controller.enqueue(bytes);
      controller.close();
    },
  });
}

test.each([true,false])("multiple frames and UTF-8 boundaries, split=%s", async (split) => {
  const turns: TurnState[] = [];
  const result = await consume(stream(sample,split), id, query, new AbortController().signal, s => turns.push(s));
  expect(result.terminal).toMatchObject({ outcome: "answered" });
  expect(turns).toHaveLength(5);
  const ref = result.claims[0]!.citations[0]!;
  const evidence = evidenceFor(result.retrieval!.passages[0]!, ref);
  expect(evidence.before).toBe("😀\n    print('hi')\n");
  expect(evidence.quote).toBe("    print('hi')");
  expect(evidence.after).toBe("");
  expect(evidence.url).toMatch(/\/#example$/);
});

test("rejects malformed frames before exposing text", async () => {
  const invalid = [
    { version: 2 }, { seq: 1 }, { request_id: "0".repeat(32) }, { revision: "0".repeat(64) },
    { attempt: 2 }, { provider: "groq" }, { type: "unverified" },
  ];
  for (const patch of invalid) {
    const changed: unknown[] = [...sample];
    changed[3] = { ...sample[3]!, ...patch };
    const s = await consume(stream(changed), id, query, new AbortController().signal, () => {});
    expect(s.terminal).toBe("interrupted");
    expect(s.claims).toHaveLength(0);
  }
  for (const patch of [{ quote: "invented" }, { start: 0 }, { end: 9999 }, { passage_id: "4".repeat(64) }]) {
    const changed = structuredClone(sample);
    Object.assign(changed[3]!.citations![0]!,patch);
    const s = await consume(stream(changed), id, query, new AbortController().signal, () => {});
    expect(s.terminal).toBe("interrupted");
    expect(s.claims).toHaveLength(0);
  }
});

test("rejects stale or out-of-scope passages and changes of origin", () => {
  for (const patch of [{ revision: "a".repeat(64) },{ source: "outside" },{url:"https://example.org/"}]) {
    const changed = structuredClone(sample);
    Object.assign(changed[1]!.passages![0]!, patch);
    expect(() => reduceTurn(startTurn(id,query),eventSchema.parse({ ...changed[1],seq:1 }))).toThrow();
  }
});

test("early EOF and duplicate terminals never report success", async () => {
  for (const data of [sample.slice(0,-1), [...sample, sample.at(-1)]]) {
    const s = await consume(stream(data),id,query,new AbortController().signal,()=>{});
    expect(s.terminal).toBe("interrupted");
    expect(s.claims.length).toBe(1);
  }
});

test("cancellation ignores later events even in the same read", async () => {
  const controller = new AbortController();
  const update = vi.fn(() => controller.abort());
  const s = await consume(stream(sample),id,query,controller.signal,update);
  expect(update).toHaveBeenCalledOnce();
  expect(s.terminal).toBe("cancelled");
  expect(reduceTurn(s,events[3]!)).toBe(s);
});

test("a stale revision does not cause an automatic resubmission", async () => {
  const post = vi.fn(async () => new Response(null,{ status:409 }));
  vi.stubGlobal("fetch",post);
  try {
    await expect(ask("https://example.org",query,new AbortController().signal,vi.fn())).rejects.toThrow("409");
    expect(post).toHaveBeenCalledOnce();
  } finally {
    vi.unstubAllGlobals();
  }
});
