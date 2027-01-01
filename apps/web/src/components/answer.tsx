"use client";

import dynamic from "next/dynamic";
import { CodeXml, ExternalLink, FileText, CircleAlert, SearchX } from "lucide-react";
import { useEffect, useRef } from "react";
import Markdown from "react-markdown";
import { evidenceFor, type Citation, type Example, type Passage, type TurnState } from "@/lib/events";
import { pageTitle } from "@/lib/replay";
import type { Entry } from "@/lib/conversation";
import { NewTab } from "./new-tab";
import { Sheet } from "./ui/sheet";

const Python = dynamic(() => import("./code"));

function StoredText({ passage, citation }: { passage: Passage; citation: Citation }) {
  const mark = useRef<HTMLElement>(null);
  const span = evidenceFor(passage, citation);
  useEffect(() => {
    mark.current?.scrollIntoView({ block: "center" });
  }, []);
  return <>
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-sm">
      <strong>Saved passage</strong>
      <a className="link" href={span.url} target="_blank" rel="noopener noreferrer">
        Open FastAPI docs<NewTab /> <ExternalLink size={14} />
      </a>
    </div>
    <pre className="passage" tabIndex={0}>{span.before}<mark ref={mark}>{span.quote}</mark>{span.after}</pre>
  </>;
}

function Evidence({ turn, citation, provider, elapsed }: {
  turn: TurnState; citation: Citation; provider: string; elapsed?: number;
}) {
  const p = turn.retrieval!.passages.find(p => p.id === citation.passage_id)!;
  const number = citation.id.slice(1);
  return <Sheet
    trigger={<button className="citation" aria-label={"Open citation " + number + ", " + p.heading}>
      <FileText size={14} />{number}
    </button>}
    title={p.heading} description={pageTitle(p.source) + " · Citation " + number}>
    <StoredText passage={p} citation={citation} />
    <h3 className="mt-6">Evidence details</h3>
    <dl className="facts">
      {[
        ["Source", p.source], ["Revision", p.revision], ["Passage ID", p.id],
        ["Quote offsets", citation.start + "–" + citation.end + " (end excluded)"],
        ["Matched symbols", p.matched.join(", ") || "None"],
        ["Search", turn.retrieval!.search], ["Fused rank", p.rank],
        ["Vector rank", p.dense_rank], ["Keyword rank", p.lexical_rank], ["Symbol rank", p.symbol_rank],
        ["Fusion score", p.score.toFixed(6)], ["Grade", "No separate grade recorded"],
        ["Search attempt", p.attempt], ["Provider", provider],
        ["Response time", elapsed === undefined ? "Not recorded" : elapsed + " ms (browser)"],
      ].map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value ?? "—"}</dd></div>)}
    </dl>
    <p className="mt-4 text-sm">The highlighted text matches the saved quote. Check whether it supports the claim.</p>
  </Sheet>;
}

function DocsCode({ passage, example }: { passage: Passage; example: Example }) {
  const { passage_id, start, end, code } = example;
  const { url } = evidenceFor(passage, { passage_id, start, end, quote: code });
  return <figure className="docs-code">
    <figcaption>
      <span><CodeXml size={16} /> <strong>Code from the docs</strong></span>
      <a className="link" href={url} target="_blank" rel="noopener noreferrer">
        {passage.heading}<NewTab /> <ExternalLink size={14} />
      </a>
    </figcaption>
    <pre tabIndex={0}><Python code={code} /></pre>
  </figure>;
}

export function ClaimText({ text }: { text: string }) {
  return <Markdown skipHtml allowedElements={["p","strong","em","li","ul","ol","code","pre","a","br","blockquote"]}
    urlTransform={url => /^https:\/\/fastapi\.tiangolo\.com\/tutorial\//.test(url) ? url : ""}
    components={{
      a: ({ href, children }) => href
        ? <a className="link" href={href} target="_blank" rel="noopener noreferrer">{children}<NewTab /></a> : <>{children}</>,
      code: ({ className, children }) => /^language-(python|py)$/.test(className ?? "")
        ? <Python key={String(children)} code={String(children)} /> : <code>{children}</code>,
    }}>{text}</Markdown>;
}

const stages = {
  prepare: "Preparing the question", retrieve: "Searching selected pages", grade: "Checking evidence",
  correct: "Searching for missing evidence", generate: "Writing the answer and checking citations",
};

function notice(turn: TurnState, failure: Entry["failure"], recorded: boolean) {
  if (failure === "access") return "The access code was rejected. Check the code and submit again.";
  if (failure === "stale") return "The collection changed. Refresh the page list and select your sources again.";
  if (failure === "quota") return "The service reached its request limit. Wait a minute or switch to Replay.";
  if (failure) return "Live service unavailable. Try again or use replay.";
  const end = turn.terminal;
  if (end === "cancelled") return "Cancelled. This response is incomplete.";
  if (end === "interrupted") return "Stream interrupted. This response is incomplete. Submit again to retry.";
  if (end?.type === "error") {
    if (end.code === "grader" && !end.incomplete) {
      const guidance = turn.retrieval?.passages.length
        ? "You can read the retrieved excerpts below without another AI call. They may be unrelated to your question."
        : "You can browse Sources or switch to Replay.";
      return "The assistant couldn't verify the evidence, so it stopped before writing an answer. " +
        guidance + (turn.mode === "live" ? " This attempt may have used some of your daily allowance." : "");
    }
    if (end.excerpts) {
      return "The assistant timed out while writing the answer. These quotes match the selected pages exactly. Check whether they answer your question. This attempt may have used your daily allowance.";
    }
    if (end.code === "timeout" && turn.retrieval?.passages.length && !end.incomplete) {
      const reason = turn.stage === "grade"
        ? "The evidence check timed out. The excerpts below may be unrelated to your question."
        : "The assistant timed out while writing the answer.";
      return reason + " You can read the excerpts without another AI call. This attempt may have used your daily allowance.";
    }
    if (end.code === "quota" && turn.stage === "prepare") {
      return "Not enough of the allowance is left for a full answer, so the question stopped at the start. " +
        "Daily limits reset at 00:00 UTC. You can use Replay in the meantime.";
    }
    // An outage says nothing about the balance, so don't mention a reset or promise that it was free.
    if (end.code === "unavailable" && turn.mode === "live" && !end.incomplete) {
      return "The service is unavailable. Check your allowance before retrying.";
    }
    const detail = {
      grader: "The service could not grade the passages.",
      quota: "Live quota is unavailable. Switch to Replay or try later. Daily pilot limits reset at 00:00 UTC.",
      citation: "A citation failed validation.", generation: "Generation failed.",
      timeout: "The request timed out.", unavailable: "The service is unavailable.",
    };
    return "Service error. " + detail[end.code] + (end.incomplete ? " This response is incomplete." : "");
  }
  if (end?.outcome === "abstained" && turn.mode === "live" && !recorded && turn.query.document_ids?.length) {
    return end.message + " Check your selection or narrow the question to what these pages cover.";
  }
  return end?.message;
}

export function Answer({ turn, elapsed, failure, recorded = false }:
  Pick<Entry, "turn" | "elapsed" | "failure"> & { recorded?: boolean }) {
  const end = turn.terminal;
  const outcome = typeof end === "object" && end.type === "done" ? end.outcome : undefined;
  const quotes = typeof end === "object" && end.type === "error" ? end.excerpts : undefined;
  const example = typeof end === "object" && end.type === "done" ? end.example : undefined;
  const message = notice(turn, failure, recorded);
  return <div className="answer">
    {turn.claims.map(claim => <div key={claim.seq} className="claim">
      <ClaimText text={claim.text} />
      {/* The home page swaps answers in place. Without the turn, a panel would keep another quote's history. */}
      {claim.citations.map(ref => <Evidence key={turn.id + ref.id} turn={turn} provider={claim.provider}
        citation={ref} elapsed={elapsed} />)}
    </div>)}
    {!end && !failure && <p role="status">{stages[turn.stage ?? "prepare"]}…</p>}
    {example && <DocsCode example={example}
      passage={turn.retrieval!.passages.find(p => p.id === example.passage_id)!} />}
    {message && outcome === "answered" && <p className="code-note">{message}</p>}
    {message && outcome !== "answered" && <div className="notice" role="status">
      {outcome ? <SearchX /> : <CircleAlert />}
      <div><strong>{quotes ? "Source quotes only" :
        outcome === "abstained" ? "Missing evidence" : outcome === "clarification"
        ? "Clarification needed" : "No complete answer"}</strong><p>{message}</p></div>
    </div>}
    {quotes?.map(ref => {
      const p = turn.retrieval!.passages.find(p => p.id === ref.passage_id)!;
      return <figure key={turn.id + ref.id} className="source-quote">
        <figcaption>{pageTitle(p.source)} · {p.heading}</figcaption>
        <blockquote>{ref.quote}</blockquote>
        <Sheet title={p.heading} description={pageTitle(p.source) + " · Source quote"}
          trigger={<button className="link py-2" aria-label={"See quote in context · " + pageTitle(p.source)}>
            <FileText size={15} /> See quote in context
          </button>}>
          <StoredText passage={p} citation={ref} />
        </Sheet>
      </figure>;
    })}
    {outcome !== "answered" && (end || failure) && !quotes && turn.retrieval?.passages.map(p =>
      <details key={p.id}><summary>Retrieved excerpt · {pageTitle(p.source)} · {p.heading}</summary>
        <pre className="passage">{p.text}</pre>
      </details>)}
  </div>;
}
