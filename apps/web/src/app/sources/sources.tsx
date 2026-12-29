"use client";

import { useState } from "react";
import { ExternalLink, Search } from "lucide-react";
import { NewTab } from "@/components/new-tab";
import { Switcher } from "@/components/ui/tabs";
import { origin, useDocuments } from "@/components/live";
import { manifest } from "@/lib/replay";

const views = [["snapshot", "Bundled snapshot"], ["live", "Live"]] as const;

export default function SourceBrowser() {
  const [mode, setMode] = useState<"snapshot" | "live">("snapshot");
  const [term, setTerm] = useState("");
  const { data, message, retry } = useDocuments(mode === "live");
  const headingsAvailable = data?.revision === manifest.revision;
  const matches = (title: string) => title.toLowerCase().includes(term.trim().toLowerCase());
  const results = data?.documents.map(page => {
    const headings = headingsAvailable ? manifest.documents.find(p => p.id === page.id)?.headings : undefined;
    return { ...page, headings };
  }).filter(p => matches(p.title) || matches(p.id) || p.headings?.some(h => matches(h.title)));

  return <Switcher options={origin ? views : views.slice(0, 1)} label="Source list"
      heading={<h1>Sources</h1>} value={mode} onChange={setMode}>
    {message && <p role="status">{message} {retry && <button className="link" onClick={retry}>Try again</button>}</p>}
    {data && results && <>
      <p>{data.documents.length} FastAPI pages · {data.documents.reduce((n, p) => n + p.chunks, 0)} passages
        {" · "}Revision <code>{data.revision.slice(0,12)}</code></p>
      <p>Page and heading links open the FastAPI docs in a new tab.</p>
      {mode === "live" && <p>{headingsAvailable ? "Headings come from the matching snapshot." :
        "Headings are unavailable for this live revision."}</p>}
      <label className="filter"><Search size={20} />
        <input type="search" aria-label="Search sources" placeholder={headingsAvailable
          ? "Search page titles and headings" : "Search page titles"} value={term} onChange={e => setTerm(e.target.value)} />
      </label>
      {!results.length && <p role="status">No matching pages. <button className="link" onClick={() => setTerm("")}>Clear search</button></p>}
      <div className="index">
        {results.map(p => <details key={p.id + term} open={!!term.trim() && !matches(p.title)}>
          <summary>{p.title}<span>{p.chunks} passages</span></summary>
          <a className="link" href={p.url} target="_blank" rel="noreferrer">Open FastAPI page<NewTab /> <ExternalLink size={15} /></a>
          <ul>{p.headings?.filter(h => matches(p.title) || matches(p.id) || matches(h.title)).map(h =>
            <li key={h.anchor + h.title}><a href={p.url + "#" + h.anchor} target="_blank" rel="noreferrer">{h.title}</a></li>)}</ul>
        </details>)}
      </div>
    </>}
  </Switcher>;
}
