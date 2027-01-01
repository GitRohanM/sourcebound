import createClient from "openapi-fetch";
import { z } from "zod";
import type { components, paths } from "./api.generated";
import { eventSchema, reduceTurn, startTurn, type Query, type TurnState } from "./events.ts";

export function jsonClient(baseUrl: string) {
  const api = createClient<paths>({ baseUrl });
  return {
    documents: (signal?: AbortSignal) => api.GET("/api/v1/documents", { signal, cache: "no-store" }),
    health: () => api.GET("/health"),
    ready: (signal?: AbortSignal) => api.GET("/ready", { signal, cache: "no-store", redirect: "error" }),
  };
}

// FastAPI sends JSON in data fields. Comments are heartbeats. Keep incomplete UTF-8
// characters, CRLF pairs and frames across reads without replaying the POST.
export async function* frames(stream: ReadableStream<Uint8Array>, signal: AbortSignal) {
  const reader = stream.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  const cancel = () => { void reader.cancel().catch(() => undefined); };
  signal.addEventListener("abort", cancel, { once: true });
  let pending = "";
  try {
    for (;;) {
      signal.throwIfAborted();
      const { done, value } = await reader.read();
      signal.throwIfAborted();
      pending += decoder.decode(value, { stream: !done });
      let end;
      while ((end = /\r?\n\r?\n/.exec(pending))) {
        const frame = pending.slice(0, end.index);
        pending = pending.slice(end.index + end[0].length);
        if (frame.length > 1_000_000) throw new Error("Frame too large");
        const lines = frame.split(/\r?\n/).filter(line => line.startsWith("data:"));
        if (lines.length) {
          signal.throwIfAborted();
          yield eventSchema.parse(JSON.parse(lines.map(line => line.slice(5)).join("\n")));
        }
      }
      if (pending.length > 1_000_000) throw new Error("Frame too large");
      if (done) {
        if (pending.trim()) throw new Error("Truncated frame");
        return;
      }
    }
  } finally {
    signal.removeEventListener("abort", cancel);
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

export async function consume(
  stream: ReadableStream<Uint8Array>, id: string, query: Query, signal: AbortSignal,
  update: (state: TurnState) => void,
): Promise<TurnState> {
  let state = startTurn(id, query);
  try {
    for await (const event of frames(stream, signal)) {
      state = reduceTurn(state, event);
      // Commit terminal state after EOF so duplicate terminals cannot mark a broken reply complete.
      if (!state.terminal) update(state);
    }
    if (!state.terminal) state = reduceTurn(state, "interrupted");
  } catch {
    state = { ...state, terminal: signal.aborted ? "cancelled" : "interrupted" };
  }
  if (signal.aborted) return { ...state, terminal: "cancelled" };
  update(state);
  return state;
}

export class StreamUnavailable extends Error {
  constructor(readonly status: number) {
    super("Stream unavailable (" + status + ")");
  }
}

const allowance = z.strictObject({
  calls_remaining: z.number().int().nonnegative(),
  tokens_remaining: z.number().int().nonnegative(),
  shared_exhausted: z.boolean(),
  resets_at: z.iso.datetime().refine(s => s.endsWith("T00:00:00Z")),
}) satisfies z.ZodType<components["schemas"]["Allowance"]>;

export async function readAllowance(baseUrl: string, code: string, signal: AbortSignal) {
  const response = await fetch(new URL("/api/v1/allowance", baseUrl), {
    method: "GET", cache: "no-store", redirect: "error", credentials: "omit",
    signal: AbortSignal.any([signal, AbortSignal.timeout(12000)]),
    headers: { Authorization: "Bearer " + code },
  });
  if (!response.ok) throw new StreamUnavailable(response.status);
  return allowance.parse(await response.json());
}

export async function rateResponse(baseUrl: string, vote: components["schemas"]["Feedback"], code: string) {
  const response = await fetch(new URL("/api/v1/feedback", baseUrl), {
    method: "POST", cache: "no-store", redirect: "error", credentials: "omit",
    signal: AbortSignal.timeout(12000),
    headers: { "Content-Type": "application/json", Authorization: "Bearer " + code },
    body: JSON.stringify(vote),
  });
  if (response.status !== 204) throw new StreamUnavailable(response.status);
}

export async function ask(
  baseUrl: string, query: Query, signal: AbortSignal, update: (state: TurnState) => void,
  pilotToken?: string, timeoutEvidence = false,
) {
  const url = new URL("/api/v1/query/stream", baseUrl);
  url.searchParams.set("examples", "true");
  if (timeoutEvidence) url.searchParams.set("timeout_evidence", "true");
  const response = await fetch(url, {
    method: "POST", signal, redirect: "error", cache: "no-store", credentials: "omit",
    headers: {
      "Content-Type": "application/json", Accept: "text/event-stream",
      ...(pilotToken ? { Authorization: "Bearer " + pilotToken } : {}),
    },
    body: JSON.stringify(query),
  });
  const id = response.headers.get("X-Request-ID");
  if (!response.ok || !id || !response.body ||
    !response.headers.get("Content-Type")?.startsWith("text/event-stream")) {
    await response.body?.cancel();
    throw new StreamUnavailable(response.status);
  }
  return consume(response.body, id, query, signal, update);
}
