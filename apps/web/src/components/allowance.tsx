"use client";

import { useEffect, useRef, useState } from "react";
import { Gauge } from "lucide-react";
import { readAllowance, StreamUnavailable } from "@/lib/client";
import { origin } from "./live";

type Balance = Awaited<ReturnType<typeof readAllowance>>;

export function useAllowance() {
  const [balance, setBalance] = useState<Balance>();
  const [message, setMessage] = useState("");
  const [checking, setChecking] = useState(false);
  const active = useRef<AbortController | null>(null);

  // The code never becomes React state, a query key, or part of a URL.
  function clear() {
    active.current?.abort();
    active.current = null;
    setChecking(false);
    setMessage("");
    setBalance(undefined);
  }

  useEffect(() => () => active.current?.abort(), []);
  useEffect(() => {
    if (!balance) return;
    const expiry = Date.parse(balance.resets_at) - Date.now();
    const timer = setTimeout(() => setBalance(undefined), Math.max(0, expiry));
    return () => clearTimeout(timer);
  }, [balance]);

  async function check(code: string) {
    clear();
    if (!/^[a-zA-Z0-9_-]{43}$/.test(code)) {
      setMessage("Enter your 43-character code to check your allowance.");
      return;
    }
    const request = new AbortController();
    active.current = request;
    setChecking(true);
    try {
      const result = await readAllowance(origin, code, request.signal);
      if (!request.signal.aborted) setBalance(result);
    } catch (error) {
      if (!request.signal.aborted) setMessage(error instanceof StreamUnavailable && error.status === 401
        ? "This code was rejected. Check your invitation."
        : "Allowance unavailable. Checking uses no AI calls.");
    } finally {
      if (active.current === request) {
        active.current = null;
        setChecking(false);
      }
    }
  }

  const exhausted = !!balance && (balance.shared_exhausted || !balance.calls_remaining || !balance.tokens_remaining);
  return { balance, message, checking, exhausted, clear, check };
}

export function Allowance({ usage, readCode, busy }: {
  usage: ReturnType<typeof useAllowance>; readCode: () => string; busy: boolean;
}) {
  const { balance, message, checking } = usage;
  return <div className="allowance">
    <button type="button" className="link" disabled={busy || checking}
      onClick={() => void usage.check(readCode())}>
      <Gauge size={17} aria-hidden />{checking ? "Checking…" : balance ? "Refresh allowance" : "Check allowance"}
    </button>
    <p role="status">{balance ? <>
      <strong>{balance.calls_remaining} {balance.calls_remaining === 1 ? "call" : "calls"} left</strong>
      {" · "}{balance.tokens_remaining.toLocaleString("en-US")} tokens left on this code.{" "}
      {balance.shared_exhausted ? "The shared limit has been reached. " :
        balance.calls_remaining > 0 && balance.calls_remaining < 3 ? "A full answer may need 3 calls. " : ""}
      Resets at 00:00 UTC.
    </> : message || (busy ? "Check again after the question finishes." : "Checking uses no AI calls.")}</p>
  </div>;
}
