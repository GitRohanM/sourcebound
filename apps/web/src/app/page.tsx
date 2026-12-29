"use client";

import Link from "next/link";
import { ArrowRight, AudioLines, CirclePlay, CodeXml, Route } from "lucide-react";
import { useState } from "react";
import { Answer } from "@/components/answer";
import { useMode, origin } from "@/components/live";
import { Button } from "@/components/ui/button";
import { Switcher } from "@/components/ui/tabs";
import { replay, scopeOptions, type Scope } from "@/lib/replay";
import { repository } from "@/lib/site";
import Book from "./book";

export default function Home() {
  const [scope, setScope] = useState<Scope>("both");
  const { turn } = replay(scope);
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
            <CodeXml /> View code
          </a></Button>}
        </div>
      </div>
      <Book />
    </section>
    <section className="example">
      <Switcher label="Example pages" options={scopeOptions} value={scope} onChange={setScope}
        bar="example-bar" heading={<h2><CirclePlay /> Scripted example</h2>}>
      <div className="example-grid">
        <div>
          <h3>Question</h3>
          <p className="question">{turn.query.question}</p>
        </div>
        <div>
          <h3>{scope === "both" ? "Cited answer" : "Response"}</h3>
          <Answer turn={turn} />
        </div>
      </div>
      <div className="example-foot">
        <span>Hand-written replies with real passages from the FastAPI docs</span>
        <Link className="link" href="/architecture/"><Route size={16} /> Follow the request <ArrowRight size={16} /></Link>
      </div>
      </Switcher>
    </section>
  </div>;
}
