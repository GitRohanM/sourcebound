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

test("timeout excerpts require a live generation stage and exact Unicode evidence", async () => {
  const live = sample.slice(0, 3).map(e => e.type === "status" ? { ...e, mode: "live" } : e);
  const ref = sample[3]!.citations![0]!;
  const error = { request_id: id, revision: query.expected_revision, version: 1, attempt: 1,
    seq: 4, type: "error", code: "timeout", incomplete: false, excerpts: [ref] };
  const read = (data: unknown[]) => consume(stream(data), id, query, new AbortController().signal, () => {});
  const good = await read([...live, error]);
  expect(good.terminal).toEqual(error);
  expect(good.claims).toHaveLength(0);
  for (const patch of [
    { code: "quota" }, { incomplete: true }, { excerpts: [{ ...ref, start: 0 }] },
    { excerpts: [{ ...ref, quote: "invented" }] }, { excerpts: [{ ...ref, passage_id: "0".repeat(64) }] },
    { excerpts: [ref, { ...ref, id: "c2" }] },
  ]) expect((await read([...live, { ...error, ...patch }])).terminal).toBe("interrupted");
  expect((await read([...live.slice(0, 2), { ...error, seq: 3 }])).terminal).toBe("interrupted");
  expect((await read([...sample.slice(0, 3), error])).terminal).toBe("interrupted");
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

test("accepts one passage for each of eight parts and no more", () => {
  const event = sample.find(e => e.type === "retrieval")!;
  const passages = Array.from({ length: 9 }, () => event.passages![0]!);
  expect(eventSchema.safeParse({ ...event, passages: passages.slice(1) }).success).toBe(true);
  expect(eventSchema.safeParse({ ...event, passages }).success).toBe(false);
});

test("code from the docs must match a cited passage exactly", async () => {
  const text = sample[1]!.passages![0]!.text;
  const ref = sample[3]!.citations![0]!;
  const example = { passage_id: ref.passage_id, start: ref.start, end: ref.end, code: ref.quote };
  const read = (done: object) =>
    consume(stream([...sample.slice(0, -1), { ...sample.at(-1), ...done }]), id, query, new AbortController().signal, () => {});
  expect(Array.from(text).slice(example.start, example.end).join("")).toBe(example.code);
  expect((await read({ example })).terminal).toMatchObject({ outcome: "answered", example });
  for (const patch of [{ code: "invented" }, { start: 0 }, { end: 9999 }, { passage_id: "4".repeat(64) }]) {
    expect((await read({ example: { ...example, ...patch } })).terminal).toBe("interrupted");
  }
});

test("asks for code from the docs, which older services ignore", async () => {
  const post = vi.fn(async (_: URL) => new Response(null, { status: 503 }));
  vi.stubGlobal("fetch", post);
  try {
    await expect(ask("https://example.org", query, new AbortController().signal, vi.fn())).rejects.toThrow("503");
    expect(post.mock.calls[0]![0].searchParams.get("examples")).toBe("true");
  } finally {
    vi.unstubAllGlobals();
  }
});
