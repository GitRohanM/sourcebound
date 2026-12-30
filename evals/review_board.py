"""Self-contained development review with frozen, locally highlighted source text."""

import hashlib
from base64 import b64encode
from collections import Counter
from html import escape
from string import Template

from .dataset import HERE, reviewed_labels, verify_manifest


def render_board(dataset, pages, ledger, *, interactive=False):
    if dataset.split != "development":
        raise ValueError("The review board accepts development cases only")
    verify_manifest(dataset)
    dataset.verify(pages)
    reviews = reviewed_labels(dataset, ledger)
    sources = {p.source: p for p in pages}
    cards = []
    counts = Counter()
    answerable = [c for c in dataset.cases if c.expected == "answer"]
    eligible = sum(c.id in reviews and reviews[c.id].decision == "approved" for c in answerable)
    for case in dataset.cases:
        decision = reviews[case.id].decision if case.id in reviews else "pending"
        counts[decision] += 1
        links = " ".join(
            f'<a href="#page-{escape(key)}">{escape(sources[key].title)}</a>'
            for key in case.scope or sources
        )
        facts = []
        for fact in case.facts:
            page = sources[fact.source]
            facts.append(f"<h3>{escape(fact.claim)}</h3>")
            for span in fact.spans:
                # Show the same chunk that can be retrieved, including surrounding code.
                passage = next(
                    p
                    for p in page.passages
                    if p.anchor == fact.anchor and p.start <= span.start < span.end <= p.end
                )
                before = page.article[passage.start : span.start]
                after = page.article[span.end : passage.end]
                facts.append(
                    f'<p><a href="#page-{escape(page.source)}">{escape(page.title)}</a>'
                    f" · {escape(fact.anchor)} · [{span.start}, {span.end})</p>"
                    f"<pre>{escape(before)}<mark>{escape(span.quote)}</mark>{escape(after)}</pre>"
                )
        gaps = "".join(f"<p><b>Missing evidence</b> · {escape(gap)}</p>" for gap in case.missing)
        controls = f"""<p>After reviewing the label, replace DECISION with approved or rejected and YOUR_REVIEWER_ID
with an identifier suitable for the repository. Run the command from the repository root and refresh this file.</p>
<code>uv run --locked --offline python -m evals.review --record {case.id} {case.fingerprint} --decision DECISION --reviewer "YOUR_REVIEWER_ID"</code>"""
        if interactive:
            controls = ""
            if decision == "pending":
                controls = f"""<fieldset class="decision"><legend>Your decision for {case.id}</legend>
<label><input type="radio" name="{case.id}" value="" checked> Undecided</label>
<label><input type="radio" name="{case.id}" value="approved"> Approve</label>
<label><input type="radio" name="{case.id}" value="rejected"> Reject</label>
<button type="button" class="next">Next undecided</button>
<a href="#export">Back to export</a></fieldset>"""
        cards.append(f"""
<details id="case-{case.id}" class="{decision}" data-case="{case.id}" data-kind="{case.kind}" data-fingerprint="{case.fingerprint}">
<summary><span>{case.id} · {case.kind} · {escape(case.family)}</span>
<em>{decision.title()}</em><strong>{escape(case.question)}</strong></summary>
<div><h3>Expected outcome · {case.expected}</h3>
<p>Inspect the selected pages, including alternatives for any missing facts.
Use your browser's Back button to return.</p>
<nav>{links}</nav>{"".join(facts)}{gaps}{controls}
</div></details>""")
    articles = "".join(
        f'<article id="page-{escape(p.source)}"><a href="#top">Back to cases</a>'
        f"<h2>{escape(p.title)}</h2><pre>{escape(p.article)}</pre></article>"
        for p in pages
    )
    script = policy = tools = ""
    if interactive:
        source = (HERE / "pages/review_session.js").read_text(encoding="utf8")
        checksum = b64encode(hashlib.sha256(source.encode()).digest()).decode()
        policy = f"script-src 'sha256-{checksum}';"
        script = f"<script>{source}</script>"
        tools = """<noscript>Use the script-free development-review.html to record individual decisions.</noscript>
<div class="tools">
<label>Search questions <input id="search" type="search" placeholder="Case, family or question"></label>
<label>Question type <select id="kind"><option value="">All types</option>
<option value="conceptual">Conceptual</option><option value="exact">Exact</option>
<option value="multi">Multi-section</option><option value="insufficient">Insufficient</option></select></label>
<button id="export" disabled>Export decisions</button></div>
<p role="status" id="status"></p>
<p id="instructions">Choices stay in this tab until you export them. Export before closing.
Import the file from the repository root to update the ledger. Replace the filename and reviewer ID.</p>
<code id="command">uv run --locked --offline python -m evals.review --import-decisions "sourcebound-decisions.json" --reviewer "YOUR_REVIEWER_ID"</code>"""
    return Template((HERE / "pages/review_board.html").read_text(encoding="utf8")).substitute(
        policy=policy,
        tools=tools,
        script=script,
        dataset=dataset.fingerprint,
        reviewed=len(reviews),
        eligible=eligible,
        answerable=len(answerable),
        count=len(cards),
        revision=dataset.revision,
        cards="".join(cards),
        articles=articles,
        pending=counts["pending"],
        approved=counts["approved"],
        rejected=counts["rejected"],
    )
