"use client";

import { useState } from "react";
import { ArrowLeft, ArrowRight } from "lucide-react";
import { Answer } from "@/components/answer";
import { Button } from "@/components/ui/button";
import { Switcher } from "@/components/ui/tabs";
import { pageTitle, replay, scopeOptions, type Scope } from "@/lib/replay";
import type { StreamEvent } from "@/lib/events";

const stages = {
  prepare: ["Prepare", "Pin the selected pages and corpus revision for the whole request."],
  retrieve: ["Search", "Combine vector, keyword and symbol ranks. Each search is limited to the selected pages before ranking."],
  grade: ["Grade", "Check up to eight passages for both parts of the question. Keep only the ones needed to cover every part."],
  correct: ["Second search", "Search again for the missing validation evidence. It can still only read the streaming page. This example turns the step on. The app leaves it off."],
  generate: ["Generate", "Check each proposed quote against the selected passage, its revision and exact character offsets."],
};

function step(event: StreamEvent) {
  switch (event.type) {
    case "status": return stages[event.stage];
    case "retrieval": return ["Select evidence", "Keep the following saved passages for this request."];
    case "claim": return ["Claim " + event.citations[0]!.id.slice(1), "Open the citation to inspect its exact source."];
    case "done": return event.outcome === "answered"
      ? ["Answer", "Both parts have supporting passages."] : ["Abstain", "The second search could not fill the gap."];
    case "error": return ["Service error", "An upstream error interrupted the request."];
  }
}

export default function Walkthrough() {
  const [scope, setScope] = useState<Scope>("both");
  const [index, go] = useState(0);
  const { turn, events } = replay(scope);
  const event = events[index]!;
  const pages = turn.query.document_ids!.map(pageTitle);
  return <Switcher label="Walkthrough pages" options={scopeOptions} value={scope} bar="heading mt-8"
      heading={<strong>Scripted example · {pages.length === 2 ? "Two cited claims" : "Missing evidence"}</strong>}
      onChange={value => { setScope(value); go(0); }}>
    <p className="question mb-6">{turn.query.question}</p>
    <div className="steps">
      <ol>{events.map((row, i) => <li key={row.seq}>
        <button aria-current={index === i ? "step" : undefined} onClick={() => go(i)}>
          <span>{row.seq}</span>{step(row)[0]}{row.type === "status" && row.attempt === 2 ? " again" : ""}
        </button>
      </li>)}</ol>
      <div className="step-panel">
        <div aria-live="polite">
          <p className="scope">Event {event.seq} of {events.length} · Attempt {event.attempt}</p>
          <h2>{step(event)[0]}</h2>
          <p>{step(event)[1]}</p>
          {event.type === "status" && <p className="mt-5"><strong>In scope</strong><br />{pages.join(" · ")}</p>}
          {event.type === "retrieval" && event.passages.map(p =>
            <p className="mt-4" key={p.id}>Rank {p.rank} · {p.heading}</p>)}
          {event.type === "claim" && <Answer turn={{ ...turn, claims: [event] }} />}
          {event.type === "done" && <Answer turn={turn} />}
        </div>
        <div className="actions justify-between">
          <Button variant="outline" onClick={() => go(index - 1)} disabled={!index}><ArrowLeft /> Back</Button>
          <Button onClick={() => go((index + 1) % events.length)}>
            {index + 1 === events.length ? "Restart" : "Next event"} <ArrowRight />
          </Button>
        </div>
      </div>
    </div>
    <p className="mt-6">A refusal means the selected pages lacked evidence. A failed request to Gemini is a service error instead.
      The app can still show retrieved excerpts, but it withholds the answer.</p>
  </Switcher>;
}
