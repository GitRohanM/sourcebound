"use client";

import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { z } from "zod";
import { jsonClient } from "@/lib/client";
import { manifest } from "@/lib/replay";

const base = process.env.NEXT_PUBLIC_API_ORIGIN;
export const origin = base && /^(https:\/\/[a-z\d.-]+|http:\/\/(localhost|127\.0\.0\.1))(:\d+)?$/i.test(base)
  ? base : "";
const api = jsonClient(origin);
const documents = z.object({
  revision: z.string().regex(/^[a-f0-9]{64}$/),
  documents: z.array(z.object({
    id: z.string().regex(/^[a-z0-9-]{1,96}$/), title: z.string().trim().min(1),
    url: z.string().regex(/^https:\/\/fastapi\.tiangolo\.com\/tutorial\/[\w/-]+\/$/),
    chunks: z.number().int().positive(),
  })).min(1).max(20),
}).refine(d => new Set(d.documents.map(p => p.id)).size === d.documents.length);

const Mode = createContext({ live: false, select: (_: boolean) => {} });
export const useMode = () => useContext(Mode);

export function Providers({ children }: { children: ReactNode }) {
  const [client] = useState(() => new QueryClient({
    defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false, refetchOnReconnect: false } },
  }));
  const [live, select] = useState(false);
  return <QueryClientProvider client={client}>
    <Mode.Provider value={{ live, select }}>{children}</Mode.Provider>
  </QueryClientProvider>;
}

function bounded(signal: AbortSignal, timeout = 12000) {
  return AbortSignal.any([signal, AbortSignal.timeout(timeout)]);
}

export function useDocuments(enabled: boolean) {
  const client = useQueryClient();
  useEffect(() => {
    if (!enabled) {
      void client.cancelQueries({ queryKey: ["ready", origin] });
      void client.cancelQueries({ queryKey: ["documents", origin] });
    }
  }, [enabled, client]);
  const ready = useQuery({
    enabled: enabled && !!origin, queryKey: ["ready", origin],
    queryFn: async ({ signal }) => {
      // A sleeping host can need a minute to boot. Only the readiness GET waits.
      const { data, response } = await api.ready(bounded(signal, 75000));
      if (data?.status !== "ready") throw new Error("Not ready");
      return {
        pilot: response.headers.get("X-Sourcebound-Access") === "pilot",
        feedback: response.headers.get("X-Sourcebound-Feedback") === "enabled",
      };
    },
  });
  const docs = useQuery({
    enabled: enabled && ready.isSuccess && !ready.isFetching, queryKey: ["documents", origin],
    queryFn: async ({ signal }) => documents.parse((await api.documents(bounded(signal))).data),
  });
  if (!enabled) return { data: manifest };
  if (!origin) return { message: "Live mode is unavailable in this build. Use the bundled snapshot and replay." };
  if (ready.isError || docs.isError) return {
    message: "The live service is unavailable. Try again or switch back to the saved example.",
    retry: () => ready.isError ? ready.refetch() : docs.refetch(),
  };
  if (ready.isFetching) return { message: "Connecting to the assistant. A cold start can take about a minute." };
  if (docs.isFetching || !docs.data) return { message: "Loading the available pages…" };
  return { data: docs.data, pilot: ready.data?.pilot, feedback: ready.data?.feedback, refresh: () => docs.refetch() };
}
