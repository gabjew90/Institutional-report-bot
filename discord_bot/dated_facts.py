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
