"""Local operator commands for beta invites and an offline aggregate dashboard."""

import argparse
import hashlib
import os
import re
import secrets
import sys
from datetime import UTC, timedelta
from html import escape
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "data/beta/dashboard.html"
TASKS = ("Both pages", "Streaming only", "Your own non-sensitive FastAPI question")


def issue(db, label, calls, tokens, days):
    code = secrets.token_urlsafe(32)
    db.execute(
        """insert into sourcebound.beta_testers
               (label, token_hash, call_limit, token_limit, expires_at)
           values (%s,%s,%s,%s,now() + %s)""",
        (label, hashlib.sha256(code.encode()).hexdigest(), calls, tokens, timedelta(days=days)),
    )
    return code


def cohort_labels(prefix, size=3):
    if size not in (2, 3) or not re.fullmatch("[a-z0-9-]{1,29}", prefix):
        raise ValueError(
            "Use a prefix of 1–29 lowercase letters, digits or hyphens and 2–3 testers"
        )
    return [f"{prefix}-{index:02}" for index in range(1, size + 1)]


def issue_cohort(db, prefix, size):
    # A duplicate label must not leave a partially issued group.
    with db.transaction():
        return [(label, issue(db, label, 3, 37500, 7)) for label in cohort_labels(prefix, size)]


def revoke(db, label):
    return (
        db.execute(
            """update sourcebound.beta_testers set revoked_at=now()
           where label=%s and revoked_at is null""",
            (label,),
        ).rowcount
        == 1
    )


def snapshot(db, cohort=None):
    labels = cohort_labels(cohort) if cohort else None
    usage = db.execute("""
        select now() as captured, coalesce(calls,0) as calls, coalesce(reserved_tokens,0) as tokens
        from (select (now() at time zone 'UTC')::date as day) today
        left join sourcebound.daily_usage using(day)
    """).fetchone()
    testers = db.execute(
        """
        select t.label, t.call_limit, t.token_limit, t.expires_at,
            case when t.revoked_at is not null then 'Revoked'
                 when t.expires_at<=now() then 'Expired' else 'Active' end as status,
            coalesce(u.calls,0) as calls, coalesce(u.reserved_tokens,0) as tokens
        from sourcebound.beta_testers t left join sourcebound.beta_usage u
            on t.id=u.tester and u.day=(now() at time zone 'UTC')::date
        where (%(labels)s::text[] is null or t.label=any(%(labels)s))
        order by t.label
    """,
        {"labels": labels},
    ).fetchall()
    # Group by tester and include one overall row so percentiles are never averaged.
    results = db.execute(
        """
        select t.label, count(*) as turns,
            count(*) filter(where r.outcome='answered') as answered,
            count(*) filter(where r.outcome='abstained') as abstained,
            count(*) filter(where r.outcome='clarification') as clarification,
            count(*) filter(where r.outcome='quota') as quota,
            count(*) filter(where r.outcome='citation') as citation_errors,
            count(*) filter(where r.outcome='timeout') as timeouts,
            count(*) filter(where r.outcome='grader') as grader_errors,
            count(*) filter(where r.outcome='generation') as generation_errors,
            count(*) filter(where r.outcome='unavailable') as unavailable,
            coalesce(sum(r.citations),0) as citations,
            count(*) filter(where r.helpful) as helpful, count(r.helpful) as votes,
            count(*) filter(where r.supported) as supported, count(r.supported) as assessed,
            percentile_disc(0.5) within group(order by r.first_claim_ms) as first_ms,
            percentile_disc(0.5) within group(order by r.total_ms) as median_ms,
            percentile_disc(0.95) within group(order by r.total_ms) as p95_ms
        from sourcebound.beta_responses r join sourcebound.beta_testers t on r.tester=t.id
        where r.completed_at >= now() - interval '7 days'
          and (%(labels)s::text[] is null or t.label=any(%(labels)s))
        group by grouping sets ((t.label), ()) order by t.label nulls first
    """,
        {"labels": labels},
    ).fetchall()
    return usage, testers, results


def ratio(value, total):
    return f"{value} / {total} ({value / total:.0%})" if total else "Unrated"


def seconds(ms):
    return "—" if ms is None else f"{ms / 1000:.2f} s"


def table(caption, headings, rows):
    header = "".join(f"<th scope=col>{escape(h)}</th>" for h in headings)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in row) + "</tr>" for row in rows
    )
    if not body:
        body = f'<tr><td colspan="{len(headings)}">No invitations issued.</td></tr>'
    return (
        f'<div class="panel"><table><caption>{caption}</caption><thead><tr>{header}</tr>'
        f"</thead><tbody>{body}</tbody></table></div>"
    )


def pilot_targets(total, completed):
    def status(passed):
        if passed is None:
            return "No data"
        return "Meets target" if passed else "Misses target"

    turns, votes = total["turns"], total["votes"]
    helpful, median = total["helpful"], total["median_ms"]
    # Compare counts before rounding. Only a submitted helpfulness vote counts here.
    return table(
        "Pilot targets · last 7 days",
        ["Measure", "Observed", "Target", "Result"],
        [
            (
                "Completed turns",
                f"{completed} of {turns}",
                "≥ 90%",
                status(completed * 10 >= turns * 9 if turns else None),
            ),
            (
                "Median total time",
                "—" if median is None else f"{median:,} ms",
                "≤ 30,000 ms",
                status(median <= 30_000 if median is not None else None),
            ),
            (
                "Helpful ratings",
                f"{helpful} of {votes}",
                "≥ 80%",
                status(helpful * 5 >= votes * 4 if votes else None),
            ),
        ],
    )


def dashboard(usage, testers, results, cohort=None):
    total = results[0]
    completed = total["answered"] + total["abstained"] + total["clarification"]
    participants = sum(row["votes"] > 0 for row in results[1:])
    # The observation unit is a recorded turn. An abstention can be a correct completion.
    attempts = total["turns"]
    warning = ""
    if total["citation_errors"] or total["assessed"] > total["supported"]:
        warning = (
            "<p><b>Review citation failures and support ratings before expanding access.</b></p>"
        )
    title = f"Beta activity · {escape(cohort)}" if cohort else "Beta activity"
    captured = usage["captured"].astimezone(UTC).strftime("%d %b %Y · %H:%M UTC")
    cards = "".join(
        f"<section>{key}<strong>{value}</strong></section>"
        for key, value in [
            ("Global calls today", usage["calls"]),
            ("Global tokens reserved today", f"{usage['tokens']:,}"),
            ("Completed turns · 7 days", ratio(completed, attempts) if attempts else "No turns"),
            ("Timed out · 7 days", ratio(total["timeouts"], attempts) if attempts else "No turns"),
            ("Testers who rated · 7 days", f"{participants} / {len(testers)}"),
            (
                "Responses rated · 7 days",
                ratio(total["votes"], completed) if completed else "No completed turns",
            ),
            ("Helpful · 7 days", ratio(total["helpful"], total["votes"])),
            ("Citation support · 7 days", ratio(total["supported"], total["assessed"])),
        ]
    )
    overview = table(
        "Daily usage by invitation",
        ["Tester", "Status", "Expires UTC", "Calls / cap", "Tokens reserved / cap"],
        [
            (
                t["label"],
                t["status"],
                t["expires_at"].astimezone(UTC).strftime("%Y-%m-%d %H:%M"),
                f"{t['calls']} / {t['call_limit']}",
                f"{t['tokens']:,} / {t['token_limit']:,}",
            )
            for t in testers
        ],
    )
    ratings = table(
        "Responses and ratings · last 7 days",
        [
            "Tester",
            "Turns",
            "Answered",
            "Abstained",
            "Clarify",
            "Helpful",
            "Citations",
            "Support",
        ],
        [
            (
                t["label"] or "All testers",
                t["turns"],
                t["answered"],
                t["abstained"],
                t["clarification"],
                ratio(t["helpful"], t["votes"]),
                t["citations"],
                ratio(t["supported"], t["assessed"]),
            )
            for t in results
        ],
    )
    failures = table(
        "Unfinished turns · last 7 days",
        [
            "Tester",
            "Quota stops",
            "Timeouts",
            "Grading",
            "Generation",
            "Citation errors",
            "Unavailable",
        ],
        [
            (
                t["label"] or "All testers",
                t["quota"],
                t["timeouts"],
                t["grader_errors"],
                t["generation_errors"],
                t["citation_errors"],
                t["unavailable"],
            )
            for t in results
        ],
    )
    latency = table(
        "Server latency · last 7 days",
        ["Tester", "Median to first claim", "Median total", "95th percentile"],
        [
            (
                t["label"] or "All testers",
                seconds(t["first_ms"]),
                seconds(t["median_ms"]),
                seconds(t["p95_ms"]),
            )
            for t in results
        ],
    )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'">
<title>Sourcebound · Private beta</title><style>
body{{margin:4vw auto;width:92%;max-width:1280px;color:#102e34;background:#faf9f3;font:16px/1.55 system-ui}}
small,strong{{color:#006552}}h1{{font: bold 2.6rem Georgia;margin:12px 0}}
main{{display:grid;grid-template-columns:repeat(auto-fit,minmax(225px,1fr));gap:12px}}
section,.panel{{border:1px solid #c8d3cd;border-radius:14px;background:#fffefa;padding:18px}}
strong{{display:block;font-size:1.5rem}}.panel{{margin-top:20px;overflow:auto}}
table{{border-collapse:collapse;width:100%;white-space:nowrap}}caption{{text-align:left;font:bold 1.3rem Georgia;padding:0 0 16px}}
td,th{{text-align:right;padding:10px;border-bottom:1px solid #e3f0e9}}th{{background:#e3f0e9;font-size:.88rem}}
td:first-child,th:first-child{{text-align:left}}p{{max-width:90ch;color:#496063}}
</style></head><body><small>SOURCEBOUND · PRIVATE SNAPSHOT · {captured}</small>
<h1>{title}</h1><main>{cards}</main>
<p>Global counters reset at midnight UTC. Failed calls consume their reservation.
Reserved tokens estimate the budget used. Actual provider usage can differ.</p>
<p>Completed turns include answers, abstentions and clarification requests. Completion measures
reliability. Read the cited passages to judge accuracy. Unrated turns do not count as negative votes.</p>
{pilot_targets(total, completed)}{warning}
<p>These are small-sample indicators. Check how many testers participated before interpreting any result.</p>
{overview}{ratings}
<p>Citations count validated quote references. Citation errors count turns stopped during answer validation.
Support counts only yes or no judgments. Unrated means there are no judgments for that measure.
Ratings can cover answers, refusals and clarification requests.
Edits replace the original rating.</p>
{failures}<p>Unfinished turns can consume the daily allowance and cannot be rated.</p>
{latency}<p>Times cover recorded turns, including errors. First claim timing requires a claim.
Disconnected requests can consume budget without recording a completed turn.</p></body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("issue")
    create.add_argument("label")
    create.add_argument("--calls", type=int, default=3)
    create.add_argument("--tokens", type=int, default=37500)
    create.add_argument("--days", type=int, default=7)
    commands.add_parser("revoke").add_argument("label")
    group = commands.add_parser("cohort", help="Issue 2 or 3 individual seven-day codes together")
    group.add_argument("prefix")
    group.add_argument("--size", type=int, choices=(2, 3), default=2)
    commands.add_parser("dashboard").add_argument("--cohort", dest="prefix")
    args = parser.parse_args()
    if getattr(args, "prefix", None) is not None:
        try:
            cohort_labels(args.prefix)
        except ValueError as exc:
            parser.error(str(exc))
    if args.command in ("issue", "revoke") and not re.fullmatch("[a-z0-9-]{1,32}", args.label):
        parser.error("Use a pseudonymous label of 1–32 lowercase letters, digits or hyphens")
    if args.command in ("issue", "cohort") and not sys.stdout.isatty():
        parser.error("Display invitations only in a private interactive terminal")
    if args.command == "issue" and not (
        1 <= args.calls <= 12 and 1 <= args.tokens <= 150000 and 1 <= args.days <= 30
    ):
        parser.error("Use 1–12 calls, 1–150000 tokens and 1–30 days")
    url = os.getenv("SOURCEBOUND_BETA_ADMIN_URL")
    if not url:
        parser.error("Provide SOURCEBOUND_BETA_ADMIN_URL only in the operator shell")
    try:
        with psycopg.connect(url, connect_timeout=5, row_factory=dict_row) as db:
            if args.command == "issue":
                code = issue(db, args.label, args.calls, args.tokens, args.days)
            elif args.command == "cohort":
                members = issue_cohort(db, args.prefix, args.size)
            elif args.command == "revoke":
                if not revoke(db, args.label):
                    parser.error("Unknown or already revoked invitation")
            else:
                db.execute("set transaction isolation level repeatable read read only")
                report = dashboard(*snapshot(db, args.prefix), cohort=args.prefix)
    except psycopg.Error:
        parser.error(
            "Check the private operator connection, migrations and unique invitation label"
        )
    if args.command == "issue":
        print("Share this code privately. It cannot be retrieved later.")
        print(code)
    elif args.command == "cohort":
        print(
            "Seven days per code. Give each verified tester only their own code, separately from the protected link."
        )
        for (label, code), task in zip(members, TASKS, strict=False):
            print(f"{label}  ·  {task}\n{code}")
    elif args.command == "dashboard":
        output = REPORT.with_name(f"dashboard-{args.prefix}.html") if args.prefix else REPORT
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(report, encoding="utf8")
        print(output)
    else:
        print("Invitation revoked.")


if __name__ == "__main__":
    main()
