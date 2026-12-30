"use client";

import { useEffect, useReducer, useRef, useState } from "react";
import { ArrowUp, Bot, CirclePlay, FileText, Files, Square } from "lucide-react";
import { Answer } from "@/components/answer";
import { Allowance, useAllowance } from "@/components/allowance";
import { Feedback } from "@/components/feedback";
import { origin, useDocuments, useMode } from "@/components/live";
import { Button } from "@/components/ui/button";
import { Switcher } from "@/components/ui/tabs";
import { ask, StreamUnavailable } from "@/lib/client";
import { conversation, history, type Entry } from "@/lib/conversation";
import { startTurn, type TurnState } from "@/lib/events";
import { groupExamples, origins, pageScope, prompt, replay, twoPages, type Example } from "@/lib/replay";

const initial: Entry = { key: 0, turn: replay("both").turn };
const modes = [["replay", "Replay"], ["live", "Live"]] as const;
const betaExamples = [
  { title: "Both pages", ids: twoPages, Icon: Files,
    hint: "Check the quotes against the streaming and error handling pages.",
    check: "Open each citation. Does the passage support the claim about streaming or invalid requests?" },
  { title: "Streaming only", ids: twoPages.slice(0, 1), Icon: FileText,
    hint: "See what the assistant can establish with the error handling page removed.",
    check: "Can the selected page answer both parts? A refusal is appropriate if evidence is missing." },
];

function ConnectionWait() {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setSlow(true), 8000);
    return () => clearTimeout(timer);
  }, []);
  return <p aria-live="polite">{slow
    ? "The free host may be waking up. This can take about a minute. You can use Replay while the service starts."
    : "Checking the service before loading pages. This uses no AI calls."}</p>;
}

function Response({ entry, live, scripted = false, readCode }: {
  entry: Entry; live: boolean; scripted?: boolean; readCode?: () => string;
}) {
  const { turn } = entry;
  return <article className="turn" aria-label={live ? "Live turn" : "Recorded turn"}>
    <div className="flex items-center gap-2 text-sm font-semibold text-brand">
      {live ? <Bot size={18} /> : <CirclePlay size={18} />}
      {live ? turn.mode === "fixture" ? "Live API · fixture response" : "Live API" :
        origins(turn, scripted)}
    </div>
    <h2>{turn.query.question}</h2>
    <p className="scope">{pageScope(turn.query.document_ids ?? [])} · <span className="sr-only">Docs snapshot </span>{turn.query.expected_revision.slice(0, 12)}</p>
    <Answer turn={turn} elapsed={entry.elapsed} failure={entry.failure} recorded={!live} />
    {readCode && turn.mode === "live" && typeof turn.terminal === "object" && turn.terminal.type === "done" &&
      <Feedback id={turn.id} cited={turn.claims.length > 0} readCode={readCode} />}
  </article>;
}

export default function Chat({ examples }: { examples: Example[] }) {
  const groups = groupExamples(examples);
  const [example, setExample] = useState(groups[0]?.items[0]?.name ?? "");
  const released = examples.find(item => item.name === example);
  const { live, select } = useMode();
  const { data, message, retry, refresh, pilot, feedback, connecting } = useDocuments(live);
  const access = useRef<HTMLInputElement>(null);
  const [entries, dispatch] = useReducer(conversation, []);
  const [recordings, setRecordings] = useState([initial]);
  const [both, setBoth] = useState(true);
  const [scope, setScope] = useState<{ revision: string; ids: string[] }>();
  const [question, setQuestion] = useState("");
  const key = useRef(0);
  const request = useRef<AbortController | null>(null);
  const thread = useRef<HTMLDivElement>(null);
  const scrollRequested = useRef(false);
  const last = entries.at(-1);
  const busy = !!last && !last.failure && !last.turn.terminal;
  const pages = data?.documents ?? [];
  const selected = scope && scope.revision === data?.revision
    ? scope.ids.filter(id => pages.some(p => p.id === id))
    : pages.filter(p => twoPages.includes(p.id)).map(p => p.id);
  const choose = (ids: string[]) => data && setScope({ revision: data.revision, ids });
  const beta = pilot && feedback;
  const sample = betaExamples.find(({ ids }) =>
    question === prompt && selected.length === ids.length && ids.every(id => selected.includes(id)));
  const usage = useAllowance();

  function changeMode(mode: string) {
    if (mode === "replay") {
      cancel();
      usage.clear();
      if (feedback) {
        dispatch({ type: "reset" });
        setQuestion("");
      }
    }
    select(mode === "live");
  }

  function loadExample(ids: string[]) {
    choose(ids);
    setQuestion(prompt);
  }

  function cancel() {
    if (!request.current) return;
    request.current.abort();
    request.current = null;
    dispatch({ type: "cancel", key: key.current });
  }

  useEffect(() => {
    if (!live) cancel();
    return () => cancel();
  }, [live]);

  useEffect(() => {
    if (!scrollRequested.current) return;
    thread.current?.lastElementChild?.scrollIntoView({ block: "nearest" });
    scrollRequested.current = false;
  }, [entries.length, recordings.length, example]);

  async function send() {
    if (request.current || !data || !selected.length || !question.trim()) return;
    const token = pilot ? access.current?.value.trim() : undefined;
    if (pilot && !token) return;
    if (beta && (usage.exhausted || usage.checking)) return;
    usage.clear();
    const query = {
      question: question.trim(), expected_revision: data.revision, document_ids: selected,
      history: history(entries, data.revision, selected),
    };
    const controller = new AbortController();
    request.current = controller;
    const id = ++key.current;
    const start = performance.now();
    scrollRequested.current = true;
    dispatch({ type: "start", entry: { key: id, turn: startTurn("", query) } });
    setQuestion("");
    try {
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(90000)]);
      const update = (turn: TurnState) => dispatch({
        type: "progress", key: id, turn,
        elapsed: turn.terminal ? Math.round(performance.now() - start) : undefined,
      });
      const result = await ask(origin, query, signal, update, token, beta);
      if (signal.aborted && !controller.signal.aborted) update({ ...result, terminal: "interrupted" });
      // Reading the balance never asks the question again and uses no AI calls.
      if (beta && token && !controller.signal.aborted) void usage.check(token);
    } catch (error) {
      const status = error instanceof StreamUnavailable ? error.status : null;
      if (status === 401 && access.current) {
        access.current.value = "";
        access.current.focus();
        setQuestion(current => current || query.question);
      }
      const reason = status === 401 ? "access" : status === 409 ? "stale" : status === 429 ? "quota" : "unavailable";
      dispatch({ type: "fail", key: id, reason });
    } finally {
      if (request.current === controller) request.current = null;
    }
  }

  function pick(name: string) {
    setExample(name);
    scrollRequested.current = true;
  }

  function repeat() {
    const next = replay(both ? "both" : "streaming").turn;
    scrollRequested.current = true;
    setRecordings(prior => [...prior, { key: prior.length, turn: next }]);
  }

  return <Switcher label="Demo mode" options={origin ? modes : modes.slice(0, 1)} value={live ? "live" : "replay"}
      heading={<h1>Demo</h1>} onChange={changeMode}>
    {!live && <p className="intro">These are saved responses, so nothing here calls an AI model.
      Open a numbered citation to read the exact passage behind a claim.</p>}
    <div className="chat-layout">
      <aside className="picker" aria-label={live || !groups.length ? "Page selection" : "Questions"}>
        {(live || !groups.length) && <h2><FileText size={20} /> Selected pages</h2>}
        {live ? <>
          {data && <>
            <div className="flex justify-between items-center gap-3">
              <p className="text-sm">{selected.length} of {pages.length} selected</p>
              <button className="link py-2" disabled={busy}
                onClick={() => choose(selected.length === pages.length ? [] : pages.map(p => p.id))}>
                {selected.length === pages.length ? "Clear all" : "Select all"}
              </button>
            </div>
            <div className="page-list">
              {pages.map(p => <label key={p.id}><input type="checkbox" checked={selected.includes(p.id)}
                disabled={busy} onChange={e => choose(e.target.checked ? [...selected, p.id] : selected.filter(id => id !== p.id))} />
                {p.title}</label>)}
            </div>
            <button className="link mt-3" disabled={busy} onClick={() => {
              usage.clear();
              refresh?.();
            }}>Refresh page list</button>
          </>}
          {!data && <p>Live pages load when the API is ready.</p>}
        </> : <>
          {groups.length > 0 && <div className="questions">
            {[...groups.map(group => ({ title: group.title, items: group.items.map(item =>
              ({ name: item.name, text: item.turn.query.question })) })),
              { title: "Scripted", items: [{ name: "", text: "See what changes when you remove a page" }] },
            ].map(group => <section key={group.title} aria-label={group.title}>
              <h2>{group.title}</h2>
              <ul>{group.items.map(item => <li key={item.name}>
                <button type="button" aria-current={item.name === example || undefined}
                  onClick={() => pick(item.name)}>{item.text}</button>
              </li>)}</ul>
            </section>)}
          </div>}
          {!released && <>
          <label><input type="checkbox" checked disabled />Server-Sent Events (SSE)</label>
          <label><input type="checkbox" checked={both} onChange={e => setBoth(e.target.checked)} />Handling Errors</label>
          <p className="my-4 text-sm">Remove Handling Errors and replay the question to see what changes.
            These replies are hand-written. Their passages and citations come from the saved docs.</p>
          <Button onClick={repeat}><CirclePlay /> Replay question</Button>
          </>}
        </>}
      </aside>
      <div className="thread">
        {live && !entries.length && data && (beta ? <div className="empty">
          <h2>Try a source check</h2>
          <p>Choose an example or write your own question. Enter your code and select <strong>Check allowance</strong>.
            Only <strong>Ask</strong> sends the question. One question can use your daily allowance.</p>
          <div role="group" aria-label="Beta examples" className="grid gap-3 sm:grid-cols-2">
            {betaExamples.map(({ title, ids, Icon, hint }) =>
              <button key={title} type="button" aria-label={title}
                aria-pressed={sample?.title === title}
                disabled={ids.some(id => !pages.some(page => page.id === id))}
                onClick={() => loadExample(ids)}
                className="rounded-xl border border-rule p-4 text-left hover:border-brand aria-pressed:border-brand aria-pressed:bg-tint disabled:opacity-50">
                <span className="flex items-center gap-2 font-semibold text-brand"><Icon size={18} aria-hidden />{title}</span>
                <span className="mt-1 block text-sm">{hint}</span>
              </button>)}
          </div>
          {sample && <p aria-live="polite" className="border-l-2 border-brand pl-3 text-sm">
            <strong>What to check · </strong>{sample.check}
            {" "}You can rate the result after checking it.</p>}
          <p className="text-sm">Google may review questions, conversation context, evidence and replies to improve its models. Keep personal data and secrets out of the chat.</p>
        </div> : <div className="empty">
          <h2>Ask about the selected pages</h2>
          <p>{pilot
            ? "The pilot sends your question, relevant earlier questions and selected evidence to the configured AI providers. Keep personal information and secrets out of your questions."
            : "Live questions go to the configured API. Keep personal information and secrets out of your question."}</p>
          <Button variant="outline" onClick={() => setQuestion(prompt)}>Use example question</Button>
        </div>)}
        <div className="turns" ref={thread} aria-live="polite">
          {!live && released ? <Response key={example} entry={{ key: 0, turn: released.turn }} live={false} /> :
            (live ? entries : recordings).map(entry => <Response key={entry.key} entry={entry} live={live} scripted
              readCode={live && pilot && feedback ? () => access.current?.value.trim() ?? "" : undefined} />)}
        </div>
        {live && !data && <div className="empty">
          <h2 role="status">{message}</h2>
          {connecting && <ConnectionWait />}
          <div className="actions">
            {retry && <Button onClick={retry}>Try again</Button>}
            <Button variant="outline" onClick={() => changeMode("replay")}>Back to replay</Button>
          </div>
        </div>}
        {live && data && <form className="composer" onSubmit={event => { event.preventDefault(); void send(); }}>
          {pilot && <div className="pilot-access">
            <label htmlFor="pilot-token">Private pilot access code</label>
            <input id="pilot-token" ref={access} type="password" autoComplete="off" required
              onChange={() => {
                usage.clear();
                if (feedback && entries.length) dispatch({ type: "reset" });
              }}
              minLength={beta ? 43 : 32} maxLength={256}
              pattern={beta ? "[A-Za-z0-9_\\-]{43}" : undefined}
              readOnly={busy} aria-describedby="pilot-help" />
            <p id="pilot-help">{feedback
              ? "Use your 43-character personal code. Changing it or switching to Replay clears the conversation. The host records usage, timings and optional ratings."
              : "Use the code from your host. Switching to Replay clears it."}</p>
            {beta && <Allowance usage={usage} busy={busy} readCode={() => access.current?.value.trim() ?? ""} />}
            {beta && !busy && (usage.exhausted || last?.failure || last?.turn.terminal === "interrupted" ||
              (typeof last?.turn.terminal === "object" && last.turn.terminal.type === "error")) &&
              <button type="button" className="link mt-2 py-2" onClick={() => changeMode("replay")}>
                <CirclePlay size={17} /> Clear chat and switch to Replay
              </button>}
          </div>}
          <textarea aria-label="Question" maxLength={1200} rows={2} value={question}
            placeholder="Ask about FastAPI…" onChange={e => setQuestion(e.target.value)}
            onKeyDown={e => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                if (!busy) e.currentTarget.form?.requestSubmit();
              }
            }} />
          <div className="flex items-center justify-between gap-2">
            <p className="text-sm">{data && !selected.length ? "Select at least one page." : "Live mode · " + question.length + "/1200"}</p>
            {busy ? <Button type="button" onClick={cancel}><Square /> Cancel</Button> :
              <Button type="submit" disabled={!data || !selected.length || !question.trim() ||
                (beta && (usage.exhausted || usage.checking))}>Ask <ArrowUp /></Button>}
          </div>
        </form>}
      </div>
    </div>
  </Switcher>;
}
