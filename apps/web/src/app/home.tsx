"use client";

import Link from "next/link";
import { ArrowRight, AudioLines, CirclePlay, CodeXml } from "lucide-react";
import { useState } from "react";
import { Answer } from "@/components/answer";
import { useMode, origin } from "@/components/live";
import { NewTab } from "@/components/new-tab";
import { Button } from "@/components/ui/button";
import { Switcher } from "@/components/ui/tabs";
import type { TurnState } from "@/lib/events";
import { origins } from "@/lib/replay";
import { repository } from "@/lib/site";
import Book from "./book";

const outcomes = [["answered", "Answered"], ["declined", "Declined"]] as const;
type Outcome = (typeof outcomes)[number][0];

export default function Home({ turns, right, asked, historical }: {
  turns: Record<Outcome, TurnState>; right: number; asked: number; historical: boolean;
}) {
  const [outcome, choose] = useState<Outcome>("answered");
  const turn = turns[outcome];
  const { select } = useMode();
  return <div className="frame">
    <section className="hero">
      <div>
        <h1>Ask FastAPI.<br /><em>Check the source.</em></h1>
        <p>An AI assistant for the FastAPI docs. Every claim opens the exact passage behind it, and if the pages you pick don’t cover your question, it says what’s missing.</p>
        <div className="actions">
          <Button asChild><Link href="/chat/" onClick={() => select(false)}>
            <CirclePlay /> Try the demo
          </Link></Button>
          {origin ? <Button asChild variant="outline"><Link href="/chat/" onClick={() => select(true)}>
            <AudioLines /> Ask live
          </Link></Button> : <Button asChild variant="outline"><a href={repository} target="_blank" rel="noreferrer">
            <CodeXml /> View code<NewTab />
          </a></Button>}
        </div>
      </div>
      <Book />
    </section>
    <section className="example">
      <Switcher label="Example outcome" options={outcomes} value={outcome} onChange={choose}
        bar="example-bar" heading={<h2><CirclePlay /> {origins(turn, false)}</h2>}>
      <div className="example-grid">
        <div>
          <h3>Question</h3>
          <p className="question">{turn.query.question}</p>
        </div>
        <div>
          <h3>{outcome === "answered" ? "Cited answer" : "Response"}</h3>
          <Answer turn={turn} recorded />
        </div>
      </div>
      <div className="example-foot">
        <span>{right} of {asked} final test questions were handled correctly{historical && " by an earlier version"}</span>
        <Link className="link" href="/benchmarks/">See how it was tested <ArrowRight size={16} /></Link>
      </div>
      </Switcher>
    </section>
  </div>;
}
