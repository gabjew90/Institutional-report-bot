"""Facts that change, read from a dated record and handed to the model with
their dates (2026-12-08, the owner's direction of that day: facts that
change live in one dated list, and the model is not their source).

First fact: where the Fed stands. On 2026-12-07 an answer spoke of
"rate-cut pricing" on a day the market priced a hike. Nothing in the turn
said which way the Fed had last moved, so the direction came from the
model's memory, which is older than the hiking cycle. The bot records
every FOMC decision it posts (report/print_watch.py, the print-alert
ledger), and the agencies' schedule lists the meetings
(world_context.OFFICIAL_RELEASES). `fed_note` builds the block from those
two and nothing else: the last decision, the last change in rates and the
next decision. What is expected or priced for a meeting is not in it: that
is the economic calendar tool's or a search's to supply.

Second fact, 2026-12-09: US trading hours. On 2026-12-07 "can you short
overnight" was answered with the hours as they were ("equities locked until
pre-market") the day after Nasdaq began its night session, and a member
pasted another chatbot's correct answer. TRADING_HOURS is a dated list: each
entry says since when, what the source states and where it is from. The
source is the exchange's own rule filing as the SEC published it, read on
2026-12-09. A page on nasdaq.com that looked like Nasdaq's release was a
third party's commentary carried by a wire and was not used. What the filing
does not state (a broker's rules for the night session) the block says it
does not know.

Third fact, 2026-12-10: the prints the system posted. Three minutes after
the November CPI alert a member replied to it ("Is the 2% cpi target in the
room with us") and was told "don't have that one, pull it from your broker".
The calendar lookup had missed its budget waiting on FRED, the draft quoted
the alert it was replying to, and the check that wants a calendar call
behind every print figure removed it. The alert's figures are the system's
own record (the print-alert ledger, built from the agency's release), so
`print_note` hands them to the model on a question that names a print or
replies to one of the alerts, and that check accepts a figure the block
carries.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

# A question about the Fed or its rate. "fed" as an ordinary word ("fed
# up") gets the block too, which costs a few lines of true facts. So does a
# question about a jobs or inflation print (2026-12-09): "what happens to
# market if nfp is good tomorrow" names no Fed word, and its answer was the
# one that spoke of rate-cut pricing in a hiking cycle.
_FED_RE = re.compile(
    r"\b(?:fed|fomc|federal\s+reserve|fed\s*funds|warsh|powell|dot\s*plot"
    r"|nfp|non-?farm|payrolls?|jobs\s+(?:report|number|data|print)|cpi|pce|ppi|inflation"
    r"|rate\s+(?:cuts?|hikes?|decisions?|path|increases?)|interest\s+rates?"
    r"|(?:cut|cuts|cutting|hike|hikes|hiking|raise|raises|raising|lower|lowers|lowering)\s+(?:interest\s+)?rates?"
    r"|\d{2,3}\s*(?:bps?|basis\s+points?))\b", re.I)
_RANGE_RE = re.compile(r"(\d+(?:\.\d+)?)%\s*(?:–|-|to)\s*(\d+(?:\.\d+)?)%")
_VERB = {"hike": "raised", "cut": "lowered", "hold": "held"}


def _day(iso: str) -> str:
    d = date.fromisoformat(iso[:10])
    return f"{d:%a %b} {d.day}, {d.year}"


def _range(entry: dict) -> str:
    lo, hi = entry.get("low"), entry.get("high")
    if lo is None or hi is None:
        for line in entry.get("lines") or []:
            m = _RANGE_RE.search(str(line))
            if m:
                lo, hi = float(m.group(1)), float(m.group(2))
                break
    if lo is None or hi is None:
        return ""
    return f"{float(lo):.2f}% to {float(hi):.2f}%"


def fed_facts(today: date, history: list[dict] | None = None, schedule: dict | None = None) -> dict:
    """{'last', 'change', 'next'}: the newest recorded decision, the newest
    one that changed rates, and the next scheduled decision day. Each
    decision is {'date', 'action', 'range'}. Missing parts are None."""
    from report import print_data as PD
    if history is None:
        from report import print_watch as PW
        history = PW.fomc_history(before=(today + timedelta(days=1)).isoformat(), n=12)
    if schedule is None:
        from world_context import OFFICIAL_RELEASES as schedule
    rows = []
    for e in history or []:
        action = PD.ledger_action(e)
        at = str(e.get("at") or "")[:10]
        if action and re.fullmatch(r"\d{4}-\d{2}-\d{2}", at):
            rows.append({"date": at, "action": action, "range": _range(e)})
    rows.sort(key=lambda r: r["date"], reverse=True)
    last = rows[0] if rows else None
    change = next((r for r in rows if r["action"] in ("hike", "cut")), None)
    after = max(today.isoformat(), last["date"]) if last else today.isoformat()
    nxt = min((d for d, keys in (schedule or {}).items()
               if "fomc" in keys and (d > after or (d == today.isoformat() and (not last or last["date"] != d)))),
              default=None)
    return {"last": last, "change": change, "next": nxt}


def fed_lines(today: date, history: list[dict] | None = None, schedule: dict | None = None) -> list[str]:
    f = fed_facts(today, history, schedule)
    lines = []
    last, change = f["last"], f["change"]
    if last:
        rng = f" at {last['range']}" if last["action"] == "hold" and last["range"] else (
            f" to {last['range']}" if last["range"] else "")
        lines.append(f"- Last decision, {_day(last['date'])}: the Fed {_VERB[last['action']]} its target range{rng}.")
    if change and last and change is not last:
        way = "a hike" if change["action"] == "hike" else "a cut"
        lines.append(f"- Last change in rates, {_day(change['date'])}: {way}"
                     + (f" to {change['range']}" if change["range"] else "") + ".")
    if change:
        lines.append("- So the Fed's most recent move was "
                     + ("up: it has been raising rates, not cutting them."
                        if change["action"] == "hike" else "down: it has been cutting rates, not raising them."))
    if f["next"]:
        when = "today" if f["next"] == today.isoformat() else _day(f["next"])
        lines.append(f"- Next decision: {when}, 2:00 PM ET.")
    return lines


def fed_note(question: str, now: datetime | None = None) -> str:
    """The FED FACTS block for a question about the Fed or its rate, or ''
    when the question is about neither or the record holds no decision."""
    if not _FED_RE.search(question or ""):
        return ""
    now = now or datetime.now(ZoneInfo("America/New_York"))
    try:
        lines = fed_lines(now.astimezone(ZoneInfo("America/New_York")).date())
    except Exception:
        return ""
    if not any(l.startswith("- Last") for l in lines):
        return ""
    return ("FED FACTS, from the Fed's own statements as the system recorded them (authoritative; they "
            "outrank anything you remember about the Fed, and the direction of policy is the one stated "
            "here).\n" + "\n".join(lines)
            + "\nWhat is expected or priced for the next decision is not in this block: take it from the "
            "economic calendar tool or a search, never from memory.")


# ---- US trading hours ------------------------------------------------------

# Newest last. `since` is the first day the lines are true. Every line is
# what the source states: the hours are the filing's own, and the start date
# is the one the filing gives for the first night session.
TRADING_HOURS = [
    {"since": "2026-12-06",
     "source": ("Nasdaq's rule filing, published by the SEC on Dec 7, 2026 (Release No. 34-107074, "
                "File No. SR-NASDAQ-2026-108)"),
     "lines": [
         "Since Sunday Dec 6, 2026, Nasdaq trades US-listed stocks and exchange-traded products 23 hours a "
         "day, five days a week.",
         "Night (overnight) session: 9:00 PM to 4:00 AM ET, Sunday night through Thursday night, when the "
         "next day is a business day.",
         "Day session: 4:00 AM to 8:00 PM ET on business days. It comprises the pre-market, the regular "
         "session and the post-market.",
         "No session from 8:00 PM to 9:00 PM ET, and none from 8:00 PM Friday to 9:00 PM Sunday.",
     ],
     "not_stated": ("whether a given broker offers the night session and what that broker allows in it "
                    "(opening a short, order types), and option trading hours (the record covers stocks and "
                    "exchange-traded products only)")},
]

# Words that are about trading hours by themselves.
_HOURS_TERM_RE = re.compile(
    r"\b(?:night\s+session|overnight\s+(?:trading|session|market)|2[34]\s*/\s*[57]|2[34]\s*x\s*[57]"
    r"|extended(?:[\s-]+trading)?[\s-]+hours?|trading\s+hours|market\s+hours"
    r"|(?:pre-?market|post-?market|after[\s-]*hours?|overnight)\s+(?:hours|times?|sessions?)"
    r"|(?:trade|trading|market\s+open)\s+(?:on|over)\s+(?:the\s+)?(?:sunday|saturday|weekends?))\b", re.I)
# A time outside the regular session, which makes a question about hours
# only beside a trading verb and a can-I or when. So "earnings after hours"
# and "who reports tonight" are not hours questions.
_SESSION_RE = re.compile(
    r"\b(?:overnight|after[\s-]*hours?|pre-?market|post-?market|at\s+night|tonight)\b", re.I)
_TRADE_VERB_RE = re.compile(r"\b(?:trade|trading|short|shorting|buy|sell)\b", re.I)
_CAN_RE = re.compile(r"\b(?:can|could|able\s+to|allowed\s+to|when|what\s+time)\b", re.I)
_OPEN_CLOSE_RE = re.compile(
    r"\b(?:when|what\s+time)\s+(?:does|do|did|will|is)\s+(?:the\s+)?(?:stock\s+)?(?:market|markets|trading)\s+"
    r"(?:open|close|start|stop|end)\b", re.I)
# "What happened in overnight trading" and "why is X down overnight" name a
# session and ask about a move.
_NOT_HOURS_RE = re.compile(
    r"\b(?:what\s+happened"
    r"|why\s+(?:is|are|did|does|do)\b.{0,60}?\b(?:down|up|drop\w*|fall\w*|fell|red|green|mov\w+|tank\w*|pump\w*"
    r"|dump\w*|dying))\b", re.I)


def asks_hours(question: str) -> bool:
    """True for a question about when US stocks can be traded."""
    q = question or ""
    if _NOT_HOURS_RE.search(q):
        return False
    if _HOURS_TERM_RE.search(q) or _OPEN_CLOSE_RE.search(q):
        return True
    return bool(_SESSION_RE.search(q) and _TRADE_VERB_RE.search(q) and _CAN_RE.search(q))


def trading_hours(today: date) -> dict | None:
    """The newest entry already in force on `today`, None before the first."""
    live = [e for e in TRADING_HOURS if e["since"] <= today.isoformat()]
    return live[-1] if live else None


def hours_note(question: str, now: datetime | None = None) -> str:
    """The TRADING HOURS FACTS block for a question about when US stocks
    trade, or '' when the question is about something else."""
    if not asks_hours(question):
        return ""
    now = now or datetime.now(ZoneInfo("America/New_York"))
    entry = trading_hours(now.astimezone(ZoneInfo("America/New_York")).date())
    if not entry:
        return ""
    return ("TRADING HOURS FACTS, from " + entry["source"] + " (authoritative; they outrank anything you "
            "remember about US trading hours).\n" + "\n".join("- " + ln for ln in entry["lines"])
            + "\nNot stated there: " + entry["not_stated"] + ". Say what depends on the broker, and do not "
            "give a broker's rule from memory. Bring up options only when the question asks about them, and "
            "then say this record does not cover option hours.")


# ---- the prints the system posted ------------------------------------------

# Which stored print the asker's words name, by the print-alert ledger's key.
_PRINT_RES = (
    ("cpi", re.compile(r"\b(?:cpi|consumer\s+prices?|inflation)\b", re.I)),
    ("pce", re.compile(r"\b(?:pce|personal\s+consumption|inflation)\b", re.I)),
    ("ppi", re.compile(r"\b(?:ppi|producer\s+prices?)\b", re.I)),
    ("jobs", re.compile(r"\b(?:nfp|non-?farm|payrolls?|jobs\s+(?:report|numbers?|data|print)"
                        r"|unemployment(?:\s+rate)?|jobless\s+rate)\b", re.I)),
    ("fomc", re.compile(r"\b(?:fomc|dot\s*plot|rate\s+projections?|dissent(?:s|ers?|ed)?)\b", re.I)),
)
PRINT_NAMES = {"cpi": "CPI", "pce": "PCE", "ppi": "PPI", "jobs": "jobs report", "fomc": "FOMC decision"}
PRINT_TIMES = {"fomc": "2:00 PM ET"}
PRINT_MAX_AGE_DAYS = 45
PRINT_MAX_BLOCKS = 2
PRINT_MAX_LINES = 16
_GOAL_RE = re.compile(r"\b(\d(?:\.\d)?)\s+percent\s+(?:goal|objective)\b", re.I)


def print_keys(asked: str, question: str = "", posts: dict | None = None) -> list[str]:
    """The stored prints a turn is about: one the question replies to (the
    alert's own headline is in the replied-to text) first, then the ones
    the asker's words name. Only prints the record holds. A reply that is
    only a reaction (a gif, an emoji, "lol") asks nothing about the print
    it sits under: on 2026-12-15 a gif under the PPI alert got the alert's
    figures recited back, in 127 words where such replies had got about 30."""
    from discord_bot import follow_up
    posts = posts or {}
    keys = [] if follow_up.reacts(asked) else [
        k for k, e in posts.items()
        if len(str(e.get("content") or "")) >= 8 and str(e["content"]) in (question or "")]
    keys += [k for k, rx in _PRINT_RES if k in posts and k not in keys and rx.search(asked or "")]
    return keys[:PRINT_MAX_BLOCKS]


def print_today(asked: str, question: str = "", now: datetime | None = None,
                posts: dict | None = None) -> bool:
    """The turn is about a print the system posted today (New York time)."""
    now = now or datetime.now(ZoneInfo("America/New_York"))
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    try:
        if posts is None:
            from report import print_watch as PW
            posts = PW.recent_posts((today + timedelta(days=1)).isoformat(), 2)
        return any(str(posts[k].get("day") or "") == today.isoformat()
                   for k in print_keys(asked, question, posts))
    except Exception:
        return False


def reaction_due(asked: str, question: str = "", now: datetime | None = None,
                 posts: dict | None = None) -> bool:
    """A print posted today, asked about once the cash session has opened
    (9:30 AM to 8:00 PM New York time). Before the open the index quotes
    still carry yesterday's move, which is no reaction to this morning."""
    now = (now or datetime.now(ZoneInfo("America/New_York"))).astimezone(ZoneInfo("America/New_York"))
    if not (9, 30) <= (now.hour, now.minute) < (20, 0):
        return False
    return print_today(asked, question, now, posts)


def _next_release(key: str, after: str, schedule: dict) -> str | None:
    return min((d for d, ks in (schedule or {}).items() if key in ks and d > after), default=None)


def print_lines(key: str, entry: dict, today: date, schedule: dict | None = None) -> list[str]:
    """One stored print as lines: its headline with the release day, the
    alert's own lines, and when the next one is due."""
    if schedule is None:
        from world_context import OFFICIAL_RELEASES as schedule
    day = str(entry.get("day") or str(entry.get("at") or "")[:10])
    head = str(entry.get("content") or PRINT_NAMES.get(key, key)).strip()
    out = [f"{head} (released {_day(day)})"]
    out += [f"- {str(ln).strip()[:320]}" for ln in (entry.get("facts") or entry.get("lines") or []) if str(ln).strip()][:PRINT_MAX_LINES]
    nxt = _next_release(key, day, schedule)
    if nxt:
        when = PRINT_TIMES.get(key, "8:30 AM ET")
        if nxt <= today.isoformat():
            out.append(f"- A newer {PRINT_NAMES.get(key, key)} was due {_day(nxt)} at {when} and is not in "
                       "this record: the figures above are the release before it.")
        else:
            out.append(f"- Next {PRINT_NAMES.get(key, key)}: {_day(nxt)}, {when}.")
    return out


def inflation_goal(posts: dict) -> str:
    """The Fed's inflation goal as its last recorded statement words it, or ''."""
    e = (posts or {}).get("fomc") or {}
    m = _GOAL_RE.search(str(e.get("statement") or ""))
    try:
        when = _day(str(e.get("day") or e.get("at") or "")[:10])
    except ValueError:
        return ""
    return f"- The Fed's inflation goal, in its statement of {when}: {m.group(1)}%." if m else ""


def print_note(asked: str, question: str = "", now: datetime | None = None,
               posts: dict | None = None) -> str:
    """The PRINT FACTS block for a question that names a print the system
    posted or replies to one of its alerts, or '' otherwise."""
    now = now or datetime.now(ZoneInfo("America/New_York"))
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    try:
        if posts is None:
            from report import print_watch as PW
            posts = PW.recent_posts((today + timedelta(days=1)).isoformat(), PRINT_MAX_AGE_DAYS)
        keys = print_keys(asked, question, posts)
        if not keys:
            return ""
        parts = ["\n".join(print_lines(k, posts[k], today)) for k in keys]
        goal = inflation_goal(posts) if any(k in ("cpi", "pce", "ppi") for k in keys) else ""
    except Exception:
        return ""
    return ("PRINT FACTS, the figures the system posted from the agency's own release (authoritative: for "
            "these releases quote these figures as they are, and no other figure).\n"
            + "\n\n".join(parts) + ("\n" + goal if goal else ""))
