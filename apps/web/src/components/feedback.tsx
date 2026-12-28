"use client";

import { useState } from "react";
import { Check, ThumbsDown, ThumbsUp } from "lucide-react";
import { origin } from "@/components/live";
import { Button } from "@/components/ui/button";
import { rateResponse, StreamUnavailable } from "@/lib/client";

type Props = { id: string; cited: boolean; readCode: () => string };

export function Feedback({ id, cited, readCode }: Props) {
  const [helpful, setHelpful] = useState<boolean>();
  const [supported, setSupported] = useState<boolean | null>(null);
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "failed" | "access">("idle");

  async function submit() {
    if (helpful === undefined || status === "saving") return;
    const code = readCode();
    if (!code) return setStatus("access");
    setStatus("saving");
    try {
      await rateResponse(origin, { request_id: id, helpful, supported }, code);
      setStatus("saved");
    } catch (error) {
      setStatus(error instanceof StreamUnavailable && error.status === 401 ? "access" : "failed");
    }
  }

  if (status === "saved") return <div className="mt-5 flex flex-wrap items-center gap-2 text-sm text-brand">
    <Check size={16} aria-hidden /><span role="status">Feedback saved</span>
    <Button size="sm" variant="ghost" onClick={() => setStatus("idle")}>Edit rating</Button>
  </div>;

  return <fieldset className="mt-5 border-t border-rule pt-4 text-sm" disabled={status === "saving"}>
    <div role="group" aria-label="Was this response helpful?" className="flex flex-wrap items-center gap-2">
      <span className="mr-1 font-semibold">Was this response helpful?</span>
      {[true, false].map(value => {
        const Icon = value ? ThumbsUp : ThumbsDown;
        return <Button key={String(value)} size="sm" variant={helpful === value ? "default" : "outline"}
          aria-pressed={helpful === value} onClick={() => setHelpful(value)}>
          <Icon aria-hidden />{value ? "Helpful" : "Not helpful"}
        </Button>;
      })}
    </div>
    {helpful !== undefined && <>
      {cited && <div role="group" aria-label="Citation support" className="mt-3 flex flex-wrap items-center gap-2">
        <span className="mr-1">Do the cited passages support the answer?</span>
        {[true, false, null].map(value => <Button key={String(value)} size="sm"
          aria-pressed={supported === value} variant={supported === value ? "default" : "outline"}
          onClick={() => setSupported(value)}>{value === null ? "Unsure" : value ? "Yes" : "No"}</Button>)}
      </div>}
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <Button size="sm" onClick={submit}>{status === "saving" ? "Saving…" : "Save feedback"}</Button>
        <p role="status">{status === "failed" ? "Could not save. Try again later."
          : status === "access" ? "Check your pilot code." : "Your rating is linked to your invitation. Saving it uses no AI calls."}</p>
      </div>
    </>}
  </fieldset>;
}
