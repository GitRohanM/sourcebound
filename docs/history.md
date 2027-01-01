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
| Tidying up | Unused test code and stage notes removed, and the docs rewritten | [#26](https://github.com/GitRohanM/sourcebound/pull/26), [#27](https://github.com/GitRohanM/sourcebound/pull/27) |
| Finishing answers | A question starts only if it can finish, its calls are set aside first, and failures say why | [#28](https://github.com/GitRohanM/sourcebound/pull/28), [#29](https://github.com/GitRohanM/sourcebound/pull/29), [#30](https://github.com/GitRohanM/sourcebound/pull/30) |
| Two-part questions | The server numbers each request, so none can be left out | [#31](https://github.com/GitRohanM/sourcebound/pull/31) |
| Search experiments | Eight other rankings, tried offline | [#32](https://github.com/GitRohanM/sourcebound/pull/32) |
| Traceable scores | Every score names the version that earned it | [#33](https://github.com/GitRohanM/sourcebound/pull/33) |
| Release checks | An upgrade rehearsal, safer uploads and four tests side by side | [#34](https://github.com/GitRohanM/sourcebound/pull/34), [#35](https://github.com/GitRohanM/sourcebound/pull/35) |
| Whole answers | Every separate request in a question needs evidence, however the requests are joined | [#36](https://github.com/GitRohanM/sourcebound/pull/36), [#42](https://github.com/GitRohanM/sourcebound/pull/42), [#47](https://github.com/GitRohanM/sourcebound/pull/47), [#50](https://github.com/GitRohanM/sourcebound/pull/50), [#55](https://github.com/GitRohanM/sourcebound/pull/55) |
| Clear questions | Complete questions go straight to search, and vague ones are sent back before they use a call | [#38](https://github.com/GitRohanM/sourcebound/pull/38), [#44](https://github.com/GitRohanM/sourcebound/pull/44), [#48](https://github.com/GitRohanM/sourcebound/pull/48), [#52](https://github.com/GitRohanM/sourcebound/pull/52) |
| Fair scoring | The first result of a scored question always counts, one session runs at a time, and disputed results are refused | [#37](https://github.com/GitRohanM/sourcebound/pull/37), [#43](https://github.com/GitRohanM/sourcebound/pull/43), [#51](https://github.com/GitRohanM/sourcebound/pull/51) |
| Results that explain themselves | Every claim on the site comes from the saved result it describes, and the tests check that | [#40](https://github.com/GitRohanM/sourcebound/pull/40), [#45](https://github.com/GitRohanM/sourcebound/pull/45), [#46](https://github.com/GitRohanM/sourcebound/pull/46), [#53](https://github.com/GitRohanM/sourcebound/pull/53) |
| Outages and small fixes | An outage no longer looks like an empty allowance, Back and Forward work with open sources, and charts explain themselves without JavaScript | [#39](https://github.com/GitRohanM/sourcebound/pull/39), [#41](https://github.com/GitRohanM/sourcebound/pull/41), [#49](https://github.com/GitRohanM/sourcebound/pull/49), [#54](https://github.com/GitRohanM/sourcebound/pull/54) |
| Automatic releases | Merging into `main` updates the public site, the private site and the API | [#56](https://github.com/GitRohanM/sourcebound/pull/56), [#57](https://github.com/GitRohanM/sourcebound/pull/57) |
| Fewer wrong refusals | Polite endings stay with their question, web addresses stay whole, and every supported part keeps its passage | [#58](https://github.com/GitRohanM/sourcebound/pull/58), [#60](https://github.com/GitRohanM/sourcebound/pull/60) |
| Database releases | A job that checks each database change and search index before publishing it. It stays off until it's needed | [#59](https://github.com/GitRohanM/sourcebound/pull/59) |
| Code examples | Someone who asks for an example sees the docs' own code under the answer | [#61](https://github.com/GitRohanM/sourcebound/pull/61) |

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

**Half an answer can look complete.** Asked two things at once, the grader could return evidence for one, and the app showed that as the whole answer. The server now counts the requests itself. Finding them by rule took several rounds, because people join questions with commas, new lines, "&" and lists.

**A rule can be too eager.** The same rules then counted "can you show me an example?" as a second question, and a missing example could cost the whole answer. Endings like that now stay with the question. Each new rule needs tests for what it must leave alone, not only for what it should catch.

**A correct answer can still miss the point.** Asked live for an example, the app named the right class, then listed three imports in a sentence. Every quote matched, but there was no example, because answers are plain sentences. Now the server copies a complete block of code from the cited page, and Gemini isn't asked for one.

**A retry can hide a failure.** When a rate limit stopped a scored question, the recorder saved nothing, so the next session could ask it again and keep only the success. Now the first result counts, whatever it is.

**A check has to use the same files as the release.** One update needed a file that uploads leave out. Every check passed, because they had all the files, but the site would not have built. The checks now also build the site from only the files Vercel keeps.
