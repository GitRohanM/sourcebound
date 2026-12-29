"""Render a network-free answer audit from verified development checkpoints."""

import hashlib
from base64 import b64encode
from html import escape
from string import Template

from .compare.runs import blank_audit
from .dataset import HERE

NAMES = {
    "A": "Hybrid search",
    "B": "With grading",
    "C": "With retry",
    "BC": "Same output from B and C",
}


def groups(pair):
    yield "A", pair.a
    if pair.b.fingerprint == pair.c.fingerprint:
        yield "BC", pair.b
    else:
        yield "B", pair.b
        yield "C", pair.c


def evidence(result, ref):
    row = next(
        p
        for e in result.events
        if e.type == "retrieval"
        for p in e.passages
        if p.id == ref.passage_id
    )
    return f"""<details open><summary>{escape(row.source)} · {escape(row.heading)} · [{ref.start}, {ref.end})</summary>
<pre>{escape(row.text[: ref.start])}<mark>{escape(ref.quote)}</mark>{escape(row.text[ref.end :])}</pre></details>"""


def choice(key, field, index, label, *, negative_only=False):
    name = f"{key}-{field}-{index}"
    yes = (
        ""
        if negative_only
        else f'<label><input type="radio" name="{name}" value="yes"> Yes</label>'
    )
    return f"""<fieldset data-field="{field}"><legend>{escape(label)}</legend>
{yes}<label><input type="radio" name="{name}" value="no"> No</label></fieldset>"""


def card(case, variants, result, status, audit):
    key = f"{case.id}-{variants[0]}"
    fp = blank_audit(case, result)["fingerprint"]
    method = " + ".join(variants)
    body = []
    ready = status == "ready"
    for i, claim in enumerate(result.claims):
        body.append(f"<h3>Claim {i + 1}</h3><blockquote>{escape(claim.text)}</blockquote>")
        body.extend(evidence(result, ref) for ref in claim.citations)
        if ready:
            body.append(
                choice(key, "supported", i, "Does the cited evidence support this whole claim?")
            )
        elif audit:
            body.append("<b>Supported</b>" if audit.supported[i] else "<b>Unsupported</b>")
    if not result.claims:
        message = getattr(result.events[-1], "message", "") or "No answer was produced."
        body.append(f"<blockquote>{escape(message)}</blockquote>")
    if case.missing:
        body.append("<h3>Expected gaps</h3>")
        body.extend(f"<p>{escape(gap)}</p>" for gap in case.missing)
    if result.outcome == "abstained":
        if ready:
            body.append(
                choice(
                    key,
                    "correct_refusal",
                    0,
                    "Does the refusal correctly explain the missing evidence?",
                    negative_only=case.expected == "answer",
                )
            )
        elif audit:
            body.append(
                "<b>Correct refusal</b>" if audit.correct_refusal else "<b>Incorrect refusal</b>"
            )
    if case.facts:
        body.append("<h3>Required facts</h3><p>Does the response include each fact?</p>")
        for i, fact in enumerate(case.facts):
            if ready:
                body.append(choice(key, "facts", i, fact.claim, negative_only=not result.claims))
            else:
                verdict = ("Yes · " if audit.facts[i] else "No · ") if audit else ""
                body.append(f"<p>{verdict}{escape(fact.claim)}</p>")
    if ready:
        body.append(
            '<button class="stage" type="button">Stage review</button> <button class="clear quiet" type="button">Clear choices</button>'
        )
    elif not audit:
        body.append(
            '<p class="note">Review and approve the expected label first. Regenerate this session to unlock the audit.</p>'
        )
    pages = ", ".join(case.scope) if case.scope else "All indexed pages"
    return f"""<article data-key="{key}" data-fingerprint="{fp}" data-state="{status}" data-method="{variants}" data-outcome="{result.outcome}">
<div class="kicker">{case.id} · Method {method} · {NAMES[variants]}</div>
<h2 tabindex="-1">{escape(case.question)}</h2>
<p>{escape(pages)}</p>
<div class="meta"><b>Expected · {case.expected}</b><b>Observed · {result.outcome}</b></div>
<a href="../../review-session.html#case-{case.id}" target="_blank" rel="noopener">Inspect the label and frozen pages ↗</a>
{"".join(body)}</article>"""


def render(report, cases, pairs, labels, audits, baseline, reasons):
    if report.run.stage != "development":
        raise ValueError("Full development comparisons only")
    cards = []
    reviewed = 0
    for case, pair in zip(cases, pairs, strict=True):
        for variants, result in groups(pair):
            audit = audits[variants[0]].get(case.id)
            status = "reviewed" if audit else "ready" if case.id in labels else "locked"
            reviewed += int(audit is not None)
            cards.append(card(case, variants, result, status, audit))
    source = (HERE / "audit_session.js").read_text(encoding="utf8")
    checksum = b64encode(hashlib.sha256(source.encode()).digest()).decode()
    return Template((HERE / "audit_board.html").read_text(encoding="utf8")).substitute(
        run=report.run.id,
        dataset=report.run.config.dataset,
        script=source,
        checksum=checksum,
        mode="Saved provider responses" if report.run.config.live else "Offline fixture",
        labels=len(labels),
        eligible=sum(c.id in labels and c.expected == "answer" for c in cases),
        baseline="Recorded" if baseline else "Pending",
        reviewed=reviewed,
        count=len(cards),
        outputs=sum(len(a) for a in audits.values()),
        cards="".join(cards),
        reasons=escape(" · ".join(reasons) or "Ready for aggregate publication"),
    )
