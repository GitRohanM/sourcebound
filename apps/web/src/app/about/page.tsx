import Link from "next/link";
import { CodeXml, ExternalLink } from "lucide-react";
import { NewTab } from "@/components/new-tab";
import { Button } from "@/components/ui/button";
import { finalScore, recordedScore } from "@/lib/examples";
import { repository } from "@/lib/site";

export const metadata = { title: "About" };
const final = finalScore();
const score = recordedScore();
// True of this recording only, so a new one drops the explanation instead of inheriting it.
const explained = score.run_id === "b2bcacef8dc34534a4f188c375b519ea";

export default function Page() {
  return <article className="frame work prose">
    <h1>About Sourcebound</h1>
    <p className="intro">Sourcebound answers questions about FastAPI, shows the exact passage behind each claim,
      and declines when the pages you picked don’t support an answer.</p>
    <p>It’s built with Python, FastAPI, LangGraph, PostgreSQL with pgvector, Gemini and Next.js.</p>
    <div className="actions">
      <Button asChild><a href={repository} target="_blank" rel="noreferrer"><CodeXml /> View code<NewTab /></a></Button>
      <Button asChild variant="outline"><Link href="/chat/">Try the demo</Link></Button>
    </div>

    <h2>The problem</h2>
    <p>An AI answer can sound certain while leaving out the part it couldn’t find. A citation can look right and
      still point at text that says something else. Sourcebound is built so a reader can catch both.</p>

    <h2>Key decisions</h2>
    <h3>The server checks every quote</h3>
    <p>Gemini chooses which lines support an answer, but it never supplies the quote. The server looks up the saved
      text and checks its page, version and exact position. If anything doesn’t match, no answer is sent.</p>
    <h3>Pages are filtered before ranking</h3>
    <p>Search only looks inside the pages you picked, so a better match elsewhere can’t slip in. One test removes
      that filter on purpose to prove a leak would be caught.</p>
    <h3>Three kinds of search work together</h3>
    <p>Search by meaning finds passages that use different words. Keyword search and exact name matching
      catch identifiers such as <code>response_model</code>. Their rankings are combined into one list.</p>
    <h3>A missing part stops the answer</h3>
    <p>If a question has two parts and the pages cover only one, Sourcebound names the gap instead of answering
      half. You can <Link href="/chat/">see this in the demo</Link> under “Declined”.</p>

    <h2>How it did</h2>
    <p>The final test used {final.asked} questions that stayed sealed while I built the app. Once the code was frozen,
      Gemini was asked each one once. The app handled {final.right} correctly: {final.answered} of {final.answerable} answers
      to questions the docs cover, and {final.declined} of {final.unanswerable} refusals where they don’t.{final.historical && " The app has changed since, so that score belongs to the version I tested."}</p>
    <p>I checked every reply by hand, and all of them were right. The other two questions got no reply. A request to
      Gemini failed during the evidence check, and the app didn’t try again. See
      the <Link href="/benchmarks/">full results</Link>, or <Link href="/chat/">read the answers</Link> from an earlier set
      of twelve questions.</p>

    <h2>What didn’t work</h2>
    <h3>Searching a second time</h3>
    <p>A second search was meant to fill gaps left by the first. In an offline test it ran on 29 of 40 questions,
      rescued none of the 19 the app had wrongly declined and added about 15 milliseconds. It stays off. It would look for
      new passages, which is different from asking Gemini again after a failed request.</p>
    <h3>Asking the model to copy quotes</h3>
    <p>At first Gemini had to copy each quote word for word. In testing, a phrase that appeared twice in a passage was
      enough to reject the whole reply, even when the evidence was good. Now it picks numbered lines and the server
      fetches the text.</p>
    <h3>Using the bigger model to write</h3>
    <p>Two of four live answers from a larger Gemini model never arrived within 45 seconds. Writing only means turning
      checked quotes into short sentences, so that job moved to the faster model that was already checking the evidence.
      The next live answer was written in about three seconds.</p>

    <h2>What’s next</h2>
    <p>Finding out whether trying a failed Gemini request once more helps. Both misses in the final test came from a
      single failed request. The app can now try once more, but only when Gemini says the problem is temporary and there’s
      time and allowance left. It stays off until real failures show that it would help.{explained && <> The earlier set had one miss, at the same step, and that question passed all eight times when
      it was asked again.</>} The sealed questions have been used now, so measuring the change fairly needs new ones.</p>

    <h2>Limits</h2>
    <p>This site replays saved responses and never calls an AI model. The live version is private. The docs are a
      saved copy of 20 FastAPI tutorial pages, so today’s pages may differ. An exact match
      proves where a quote came from, not that it supports the claim, so open the citation and judge for yourself.</p>
    <a className="link" href="https://github.com/fastapi/fastapi/tree/a2041abbd9a840b67d3e0567852ac548303bbdde"
      target="_blank" rel="noreferrer">The FastAPI version used here<NewTab /> <ExternalLink size={16} /></a>
  </article>;
}
