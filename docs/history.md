# How Sourcebound was built

Each row links to the pull requests with the full change.

| Step | What it added | Pull requests |
| --- | --- | --- |
| Search | Page import, hybrid search in PostgreSQL and versioned indexes | [#1](https://github.com/GitRohanM/sourcebound/pull/1) |
| Benchmark | 60 questions, with 20 sealed, and a check that catches page leaks | [#2](https://github.com/GitRohanM/sourcebound/pull/2) |
| Answers | Streamed answers whose quotes are checked by the server | [#3](https://github.com/GitRohanM/sourcebound/pull/3) |
| Second search | An experiment that compared three versions of the workflow | [#4](https://github.com/GitRohanM/sourcebound/pull/4) |
| Site | Six pages that work without a server, and repeatable releases | [#5](https://github.com/GitRohanM/sourcebound/pull/5), [#6](https://github.com/GitRohanM/sourcebound/pull/6) |
| Private version | Live questions for invited testers, with codes, limits and ratings | [#7](https://github.com/GitRohanM/sourcebound/pull/7), [#8](https://github.com/GitRohanM/sourcebound/pull/8), [#9](https://github.com/GitRohanM/sourcebound/pull/9), [#10](https://github.com/GitRohanM/sourcebound/pull/10) |
| Reviewing | Pages for checking questions and answers by hand | [#11](https://github.com/GitRohanM/sourcebound/pull/11), [#12](https://github.com/GitRohanM/sourcebound/pull/12) |
| Reliability | Evidence picked by line number, small slips forgiven, a faster writing model | [#13](https://github.com/GitRohanM/sourcebound/pull/13), [#14](https://github.com/GitRohanM/sourcebound/pull/14), [#16](https://github.com/GitRohanM/sourcebound/pull/16) |
| Portfolio | A new site and README, recorded answers and an accessibility check | [#15](https://github.com/GitRohanM/sourcebound/pull/15), [#17](https://github.com/GitRohanM/sourcebound/pull/17), [#18](https://github.com/GitRohanM/sourcebound/pull/18), [#19](https://github.com/GitRohanM/sourcebound/pull/19) |
| Honest review | Wording that says who checked what, and a real check by a person | [#20](https://github.com/GitRohanM/sourcebound/pull/20), [#21](https://github.com/GitRohanM/sourcebound/pull/21) |
| Final test | The 20 sealed questions, asked once | [#22](https://github.com/GitRohanM/sourcebound/pull/22), [#23](https://github.com/GitRohanM/sourcebound/pull/23), [#24](https://github.com/GitRohanM/sourcebound/pull/24), [#25](https://github.com/GitRohanM/sourcebound/pull/25) |
| Finishing answers | A question starts only if it can finish, its calls are set aside first, and failures say why | [#28](https://github.com/GitRohanM/sourcebound/pull/28), [#29](https://github.com/GitRohanM/sourcebound/pull/29), [#30](https://github.com/GitRohanM/sourcebound/pull/30) |
| Two-part questions | The server numbers each request, so none can be left out | [#31](https://github.com/GitRohanM/sourcebound/pull/31) |
| Search experiments | Eight other rankings, tried offline | [#32](https://github.com/GitRohanM/sourcebound/pull/32) |
| Traceable scores | Every score names the version that earned it | [#33](https://github.com/GitRohanM/sourcebound/pull/33) |
| Release checks | An upgrade rehearsal, safer uploads and four tests side by side | [#34](https://github.com/GitRohanM/sourcebound/pull/34), [#35](https://github.com/GitRohanM/sourcebound/pull/35) |

## What changed along the way

**More pages made search worse at first.** Going from four pages to 20 pushed two of the right sections out of the results. Keyword search now favors a page that the question names, and an exact name such as `--reload` always keeps a place. A test makes sure `--reload-dir` can't pass for it.

**A page filter needs a test that can fail.** If results were filtered after ranking, a better match from another page could take a place it shouldn't have. The filter runs before ranking. One test removes it on purpose, and CI fails unless the leak is caught.

**The second search wasn't worth it.** It was meant to fill gaps. In an offline test it ran on 29 of 40 questions, changed none of the results and added about 15 milliseconds each. It stays off, and the rule for turning it on was written down before the numbers were known.

**Models shouldn't copy quotes.** At first Gemini had to repeat each quote word for word. An identifier that appeared twice in a passage was enough to reject the whole reply. Now the server numbers the lines, Gemini picks the numbers and the server fetches the text.

**Strict checks can be too strict.** A different capital letter or a repeated line number used to stop an answer. The server now fixes slips it can settle with certainty and rejects the rest.

**The bigger model was slower, not better.** Two of four live answers from a larger Gemini model never arrived within 45 seconds. Writing only means turning checked quotes into short sentences, so the faster model does it.

**An approval has to mean something.** The site first credited a person with a check that only an AI had really done. The wording was corrected the same day. Every review since then mixes in wrong answers, and counts only if the reviewer turns them all down.

**One failed request can cost an answer.** In the recording, one question failed at the evidence check. Asked again eight times, it passed every time. In the final test, two questions failed the same way, because a request to Gemini failed and the app didn't try again. The logs now say how a request failed, and the app can try once more when the problem is temporary. That stays off until the logs show it would help.

**An allowance check at the start isn't enough.** Two people could both see three calls left, start together and strand each other halfway. Now a question sets aside what it needs before it begins and gives back what it didn't use.

**A score belongs to a version.** The app kept changing after the final test, but the site still showed the score as if nothing had. Now each result carries a fingerprint of the app it tested, and older ones are labelled historical.
