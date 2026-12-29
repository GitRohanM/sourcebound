import Link from "next/link";
import { CodeXml, ExternalLink } from "lucide-react";
import { NewTab } from "@/components/new-tab";
import { Button } from "@/components/ui/button";
import { recordedScore } from "@/lib/examples";
import { repository } from "@/lib/site";

export const metadata = { title: "About" };
const score = recordedScore();
const person = score.answers_checked_by === "person";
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
    <p>Twelve questions were fixed in advance, and Gemini was asked each one once. {person
      ? "I checked every answer by hand, and " : "Another AI, Claude, compared the answers with their quotes, and "}
      {score.correct.length} {person ? "were right" : "passed"}: {score.answered} of {score.answerable} answers to questions
      the docs cover, and {score.declined} of {score.unanswerable} refusals where they don’t. {!person && "No person has checked the answers yet, so the score is provisional. "}You can <Link href="/chat/">read the answers</Link> or see
      the <Link href="/benchmarks/">full results</Link>.</p>
    <p>The other question failed at the evidence check and counts as wrong.{explained && <> Asked again later, it passed
      that check all eight times. It had failed in a minute when Gemini took more than twice as long as usual, so a brief
      problem at Google is the likely cause.</>}</p>

    <h2>What didn’t work</h2>
    <h3>Searching a second time</h3>
    <p>A second search was meant to fill gaps left by the first. In an offline test it ran on 29 of 40 questions,
      rescued none of the 19 the app had wrongly declined and added about 15 milliseconds. It stays off.</p>
    <h3>Asking the model to copy quotes</h3>
    <p>At first Gemini had to copy each quote word for word. In testing, a phrase that appeared twice in a passage was
      enough to reject the whole reply, even when the evidence was good. Now it picks numbered lines and the server
      fetches the text.</p>
    <h3>Using the bigger model to write</h3>
    <p>Two of four live answers from a larger Gemini model never arrived within 45 seconds. Writing only means turning
      checked quotes into short sentences, so that job moved to the faster model that was already checking the evidence.
      The next live answer was written in about three seconds.</p>

    <h2>What’s next</h2>
    <p>{person ? "The next step is" : "First, a person needs to check the recorded answers. Then comes"} a final test on the 20
      questions kept sealed, which haven’t influenced any decision so far. Twelve answers are a good sign, not proof.</p>

    <h2>Limits</h2>
    <p>This site replays saved responses and never calls an AI model. The live version is private. The docs are a
      saved copy of 20 FastAPI tutorial pages, so today’s pages may differ. A quote can also be real and still not
      prove a claim, so open the citation and judge for yourself.</p>
    <a className="link" href="https://github.com/fastapi/fastapi/tree/a2041abbd9a840b67d3e0567852ac548303bbdde"
      target="_blank" rel="noreferrer">The FastAPI version used here<NewTab /> <ExternalLink size={16} /></a>
  </article>;
}
