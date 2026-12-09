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

A second kind of fact belongs here and is not built: trading hours that
changed (the audit of 2026-12-08, row A7). It needs the exchange's own
notice as its source before a line is written.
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
