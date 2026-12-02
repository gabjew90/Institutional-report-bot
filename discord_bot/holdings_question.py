"""'Who holds X' answered from the trade log, in code (2026-12-02, audit run
15 A2).

"what ACCH positions do people have and how are they performing" went to
the catch-all on 2026-11-30 (the symbol is listed on no exchange, so no
route claimed it). The model called the room tool, which counts raw rows,
then wrote SQL over the trade table, and posted "Zero unclosed positions
... everyone who logged an entry has already posted their exits" under a
footer reading "research database". Three members held the stock.

`parse` reads the question (who in the room holds one symbol), `lines`
renders `db.room_holdings` (analyst_log/holdings.py: the log read as
positions, the one reading the tally and the profiles use), and bot.py
posts them with no model call, the way a record question is answered.

The symbol is taken from the trade log's own tickers, not the exchange
directory: what members trade is what a holdings question can be about.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

WINDOW_DAYS = 30
MAX_HOLDERS = 12
MAX_CLOSED = 6

# the room, as a subject
_ROOM = r"(?:people|everyone|everybody|anyone|anybody|the\s+(?:room|chat|group|server)|chat|members|you\s+guys|y'?all|we|us)"
# verbs that only mean a position
_HOLD = r"(?:hold(?:s|ing)?|own(?:s|ing)?|bag\s*holding|riding|long|short|in)"
# verbs that mean one only beside a position noun ("who has NVDA calls")
_HAVE = r"(?:ha(?:ve|s)|got)"
_POS = r"(?:positions?|calls?|puts?|shares?|contracts?|leaps?|bags?|stock|options?)"
_SHAPE_RE = re.compile(
    rf"\bwho(?:\s+all|\s+else|\s+here)?(?:\s+is|\s+are|'s|s)?(?:\s+still)?\s+{_HOLD}\b"
    rf"|\bwho(?:\s+all|\s+else|\s+here)?\s+(?:still\s+)?{_HAVE}\b[^?]{{0,30}}\b{_POS}\b"
    rf"|\bwhat\b[^?]{{0,40}}\b{_POS}\b[^?]{{0,30}}\b{_ROOM}\b[^?]{{0,15}}\b(?:have|hold|holding|got|in)\b"
    rf"|\b(?:anyone|anybody|any\s+of\s+(?:you|y'?all|us))\b[^?]{{0,25}}\b(?:still\s+)?{_HOLD}\b"
    rf"|\b(?:anyone|anybody|any\s+of\s+(?:you|y'?all|us))\b[^?]{{0,25}}\b{_HAVE}\b[^?]{{0,30}}\b{_POS}\b"
    rf"|\bhow\s+many\b[^?]{{0,25}}\b(?:{_ROOM}|of\s+(?:you|us))\b[^?]{{0,20}}\b(?:{_HOLD}|{_HAVE})\b"
    rf"|\b(?:room|chat)(?:'s)?\s+(?:positions?|exposure|holdings?)\s+(?:in|on)\b"
    rf"|\bholders?\s+of\b|\b(?:bag\s*)?holders\b",
    re.I)
# asked of the room, but not about who holds it
_NOT_RE = re.compile(
    r"\b(?:earnings?|report\s+date|news|chart|thoughts?|opinions?|take\s+on|dd|link|target|guidance"
    r"|win\s*rate|record|w/?l|best|worst|should|why|when|playoffs?|league|roster|waiver|trade\s+for)\b", re.I)
_TOKEN_RE = re.compile(r"\$?[A-Za-z][A-Za-z.]{0,5}\b")


def shape(text: str) -> bool:
    """The asker's words ask who in the room holds something."""
    t = text or ""
    return bool(_SHAPE_RE.search(t)) and not _NOT_RE.search(t)


def _english() -> frozenset:
    try:
        from discord_bot import listed_symbols
        return listed_symbols.english_words()
    except Exception:
        return frozenset()


def _room_word(tok: str) -> bool:
    """A word the room types as a word and almost never as a ticker
    (assets/room_tickers.txt: "open" 804 times against 4): not a symbol
    here either. "what open positions do people have" is about every
    position, not Opendoor."""
    try:
        from discord_bot import ask_router
        return ask_router.word_in_slot(tok)
    except Exception:
        return False


# Words that sit where a symbol would and are never one here.
_NEVER = frozenset({"IN", "ON", "IT", "AT", "IS", "A", "THE", "ALL", "ANY", "NOW", "SO", "HERE", "OUT",
                    "UP", "ARE", "WE", "US", "FOR", "OR", "AND", "TO", "OF", "STILL"})
_POS_WORD_RE = re.compile(rf"\s+{_POS}\b", re.I)
_HOLD_BEFORE_RE = re.compile(r"\b(?:hold(?:s|ing)?|own(?:s|ing)?|in|long|short|riding|bag\s*holding)\s+$", re.I)


def tickers_named(text: str, logged: set[str]) -> list[str]:
    """The trade log's symbols the text names: a cashtag, a token in
    capitals, a lowercase token that is no English word, or a lowercase
    token in a symbol's place ("who has mu calls", "anyone still in spy")."""
    text = text or ""
    words = _english()
    out: list[str] = []
    for m in _TOKEN_RE.finditer(text):
        tok = m.group(0)
        sym = tok.lstrip("$").upper().rstrip(".")
        if sym not in logged or sym in out:
            continue
        cashtag = tok.startswith("$")
        capitals = tok.lstrip("$").isupper() and len(sym) > 1
        plain = tok.islower() and tok not in words and len(sym) > 2
        in_place = (tok.islower() and sym not in _NEVER and not _room_word(tok)
                    and bool(_POS_WORD_RE.match(text, m.end()) or _HOLD_BEFORE_RE.search(text[:m.start()])))
        if cashtag or capitals or plain or in_place:
            out.append(sym)
    return out


def parse(text: str, logged: set[str]) -> dict | None:
    """{"ticker": SYM} when the text asks who holds exactly one symbol of
    the trade log. Anything else is None, and the router takes it."""
    if not shape(text):
        return None
    syms = tickers_named(text, logged)
    if len(syms) != 1:
        return None
    return {"ticker": syms[0], "days": WINDOW_DAYS}


# ------------------------------------------------------------------ lines

_NY = ZoneInfo("America/New_York")


def _day(ts: str | None) -> str:
    """'Nov 28' in New York time, from a stored UTC timestamp."""
    try:
        d = datetime.fromisoformat((ts or "")[:19]).replace(tzinfo=timezone.utc).astimezone(_NY)
    except ValueError:
        return ""
    return f"{d:%b} {d.day}"


def _price(v) -> str:
    return f"${v:,.4f}".rstrip("0").rstrip(".") if v < 1 else f"${v:,.2f}"


def _gain(g: float) -> str:
    return f"{g:+.1f}%"


def _times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


def holder_line(it: dict) -> str:
    """'→ **Name**: shares, opened Nov 19 at $0.04, last shown Nov 28 at
    +179.5%.' Only what the log carries."""
    bits = [it["label"]]
    if not it["has_entry"]:
        bits.append("entry not in the log")
    elif it["first_seen_held"]:
        bits.append(f"first shown {_day(it['opened_at'])}")
    else:
        opened = f"opened {_day(it['opened_at'])}"
        if it.get("entry_price") is not None:
            opened += f" at {_price(it['entry_price'])}"
        bits.append(opened)
    if it["adds"]:
        bits.append(f"added to {_times(it['adds'])}")
    if it["trims"]:
        bits.append(f"trimmed {_times(it['trims'])}")
    if it.get("shown_gain") is not None:
        when = _day(it["shown_at"])
        same = it["first_seen_held"] and it["shown_at"] == it["opened_at"]
        bits.append(f"at **{_gain(it['shown_gain'])}** on that screen" if same
                    else f"last shown {when} at **{_gain(it['shown_gain'])}**")
    return f"→ **{it['name'] or 'a member'}**: " + ", ".join(bits) + "."


def lines(res: dict) -> list[str]:
    """The reply's lines for one symbol, from db.room_holdings."""
    sym, days = res.get("ticker") or "", res.get("window_days") or WINDOW_DAYS
    held, closed, expired = res.get("held") or [], res.get("closed") or [], res.get("expired") or []
    who = {it["trader"] for it in held}
    span = f"the trade log of the last {days} days"
    if not held:
        out = [f"→ **{sym}**: nobody has a position with no exit posted in {span}."]
    else:
        n = len(who)
        out = [f"→ **{sym}**: {n} member{'s' if n != 1 else ''} hold{'s' if n == 1 else ''} it "
               f"with no exit posted, in {span}."]
        out += [holder_line(it) for it in held[:MAX_HOLDERS]]
        if len(held) > MAX_HOLDERS:
            out.append(f"→ {len(held) - MAX_HOLDERS} more positions are in the log.")
    if closed:
        parts = []
        for it in closed[:MAX_CLOSED]:
            g = f" at **{_gain(it['gain'])}**" if it.get("gain") is not None else " with no gain logged"
            parts.append(f"**{it['name'] or 'a member'}** closed {it['label']} on {_day(it['closed_at'])}{g}")
        more = f", and {len(closed) - MAX_CLOSED} more" if len(closed) > MAX_CLOSED else ""
        out.append("→ Exits posted in that time: " + "; ".join(parts) + more + ".")
    if expired:
        parts = [f"**{it['name'] or 'a member'}** {it['label']}" for it in expired[:MAX_CLOSED]]
        out.append("→ Expired with no exit posted: " + "; ".join(parts) + ".")
    out.append("→ This is what members posted. An exit nobody posted is not in the log, "
               "and no post records how many shares or contracts.")
    return out


def answer(spec: dict) -> str | None:
    """The whole reply for a parsed question, or None when the log cannot
    be read."""
    import db
    res = db.room_holdings(ticker=spec["ticker"], days=spec.get("days") or WINDOW_DAYS)
    return "\n\n".join(lines(res))
