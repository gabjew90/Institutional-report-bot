"""A member profile's "Personality and style" section, written by code.

2026-12-01 (owner: "Profiles not accurate is unacceptable"). Every other
part of a profile was already the member's own words or the trade log:
Voice, takes and recent personal life are quotes with a tag code writes
(profile_guards), Recent trades is written from the log (profile_trades).
The one part a model still wrote freely was this paragraph, five to eight
sentences a member, and audit runs 13 to 15 kept finding it wrong:
characterizations no message supports ("blaming planetary movements for
his own poor entries"), motives ("to keep his standing in the room's
darker banter circles"), a trade record contradicting the log. Checks run
after the writing only made such lines rarer.

The owner's pick of three: the section is now facts read from the logs,
so it is accurate by construction. What a member is like comes from their
own quoted words in the bullets below it. Each line here is a count over
the last 30 days: where they post, when, what the trade log holds, which
names they bring up and who they answer. The section has no adjectives,
and a line with nothing to count is left out.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

WINDOW_DAYS = 30
TOP = 5
_ET = ZoneInfo("America/New_York")
_SECTION_RE = re.compile(r"\*\*Personality and style\.?\*\*.*?(?=\n\s*\*\*|\Z)", re.S | re.I)
_CASHTAG_RE = re.compile(r"\$([A-Za-z]{1,5})\b")
_CAPS_RE = re.compile(r"(?<![\w$])([A-Z]{2,5})(?![\w])")
_CHART_RE = re.compile(r"^\s*fc\s+([A-Za-z]{1,5})\b", re.I)
_MENTION_RE = re.compile(r"<@!?(\d{15,21})>")
# not a ticker when typed in capitals in this room
_NOT_TICKERS = {"ATH", "ITM", "OTM", "ATM", "EOD", "EOW", "LOL", "LMAO", "OMG", "WTF", "IMO",
                "TBH", "IDK", "CEO", "USA", "GDP", "CPI", "PPI", "FOMC", "FED", "ETF", "IPO",
                "NFA", "DCA", "AI", "PM", "AM", "ET", "PT", "US", "UK", "EU", "OK", "YOLO",
                "HODL", "LFG", "GG", "BRO", "NGL", "TLDR", "DM", "PNL", "IV", "DTE"}
_HOURS = ((4, 9.5, "before the open (4 to 9:30 AM ET)"), (9.5, 12, "in the morning session (9:30 AM to noon ET)"),
          (12, 16, "in the afternoon session (noon to 4 PM ET)"), (16, 20, "after the close (4 to 8 PM ET)"),
          (20, 28, "at night (8 PM to 4 AM ET)"))


def _short(name: str) -> str:
    return re.sub(r"^[\W_]+|[\W_]+$", "", name or "") or (name or "")


def _pct(n: int, d: int) -> int:
    return round(100 * n / d) if d else 0


def _bucket(dt_et: datetime) -> str:
    h = dt_et.hour + dt_et.minute / 60
    for lo, hi, label in _HOURS:
        if lo <= h < hi or lo <= h + 24 < hi:
            return label
    return _HOURS[-1][2]


def _is_ticker(sym: str) -> bool:
    if sym in _NOT_TICKERS:
        return False
    try:
        from discord_bot import listed_symbols
        if listed_symbols.is_listed(sym) is False:
            return False
        if sym.lower() in listed_symbols.english_words():
            return False
    except Exception:
        return False
    return True


def tickers_named(texts: list[str]) -> Counter:
    """Tickers a member names: cashtags, listed symbols typed in capitals
    that are not English words, and chart commands ("fc nvda")."""
    c: Counter = Counter()
    for t in texts:
        seen: set[str] = set()
        m = _CHART_RE.match(t or "")
        if m:
            seen.add(m.group(1).upper())
        seen.update(s.upper() for s in _CASHTAG_RE.findall(t or ""))
        seen.update(s for s in _CAPS_RE.findall(t or "") if _is_ticker(s))
        c.update(s for s in seen if s not in _NOT_TICKERS)
    return c


def facts(user_id: int, days: int = WINDOW_DAYS, now: datetime | None = None) -> dict:
    """Counts over the member's last `days` of messages and trade log, by
    author_id. Read-only."""
    import db
    conn = db.get_connection()
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(days=days)).isoformat()
    rows = conn.execute(
        "SELECT channel_name, posted_at, content, reply_parent_id FROM chat_messages "
        "WHERE author_id = ? AND posted_at >= ?", (int(user_id), since)).fetchall()
    out: dict = {"days": days, "messages": len(rows)}
    if not rows:
        return out
    chans = Counter(_short(r[0] or "") for r in rows if r[0])
    out["channels"] = chans.most_common(3)
    when = Counter()
    for r in rows:
        try:
            when[_bucket(datetime.fromisoformat(r[1].replace("Z", "+00:00")).astimezone(_ET))] += 1
        except Exception:
            continue
    if when:
        out["when"] = when.most_common(1)[0]
    out["named"] = [(s, n) for s, n in tickers_named([r[2] or "" for r in rows]).most_common(TOP) if n >= 3]
    # who they answer: the author of each message they replied to, and
    # each member they mention, never themselves
    to = Counter()
    parents = [int(r[3]) for r in rows if r[3]]
    distinct_parents = sorted(set(parents))
    author_of: dict[int, int] = {}
    for i in range(0, len(distinct_parents), 500):
        chunk = distinct_parents[i:i + 500]
        for mid, a in conn.execute(
                "SELECT discord_message_id, author_id FROM chat_messages "
                f"WHERE discord_message_id IN ({','.join('?' * len(chunk))})", chunk).fetchall():
            if a:
                author_of[int(mid)] = int(a)
    for p in parents:              # one count per reply, not per parent
        a = author_of.get(p)
        if a and a != int(user_id):
            to[a] += 1
    for r in rows:
        for a in set(_MENTION_RE.findall(r[2] or "")):
            if int(a) != int(user_id):
                to[int(a)] += 1
    top = [(a, n) for a, n in to.most_common(TOP + 3) if n >= 3]
    if top:
        people, _ = db.chat_names(author_ids=[a for a, _ in top])
        # a member with no stored message has no name here: the bot, whose
        # posts are never stored, is one
        named = [((people[a][0] or people[a][1]), n) for a, n in top
                 if a in people and (people[a][0] or people[a][1])]
        if named:
            out["answers"] = named[:3]
    try:
        t = db.trade_tally(author_ids=[int(user_id)], days=days)
        out["trades"] = {k: t.get(k, 0) for k in ("wins", "losses", "expired_no_exit",
                                                    "shown_up_no_exit", "open", "opened", "flat")}
    except Exception:
        pass
    traded = conn.execute(
        "SELECT UPPER(ticker), COUNT(*) FROM analyst_trades WHERE is_trade = 1 AND author_id = ? "
        "AND posted_at >= ? AND ticker IS NOT NULL AND ticker != '' "
        "AND action IN ('open', 'add', 'trim', 'close', 'mark') GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT ?",
        (int(user_id), since, TOP)).fetchall()
    out["traded"] = [(s, n) for s, n in traded]
    return out


def _n(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def lines(f: dict) -> list[str]:
    """The section's lines from `facts`: counts only, no adjectives."""
    d = f.get("days", WINDOW_DAYS)
    msgs = f.get("messages", 0)
    if not msgs:
        return [f"- No messages in the last {d} days."]
    out = []
    where = ", ".join(f"{_pct(n, msgs)}% in #{c}" for c, n in f.get("channels") or []
                      if _pct(n, msgs) >= 1)
    out.append(f"- {_n(msgs, 'message')} in the last {d} days" + (f": {where}" if where else "") + ".")
    if f.get("when"):
        label, n = f["when"]
        out.append(f"- Posts most {label}: {_pct(n, msgs)}% of messages.")
    t = f.get("trades")
    if t and (t["opened"] or t["wins"] or t["losses"] or t["shown_up_no_exit"]):
        bits = [_n(t["wins"], "winning close"), _n(t["losses"], "losing close")]
        if t["expired_no_exit"]:
            bits.append(f"{t['expired_no_exit']:,} expired with no exit posted")
        if t["shown_up_no_exit"]:
            bits.append(f"{t['shown_up_no_exit']:,} shown at a gain on a screenshot, then expired with no exit posted")
        if t["open"]:
            bits.append(f"{t['open']:,} still open")
        out.append(f"- Trade log, last {d} days: " + ", ".join(bits) + ".")
    elif t is not None:
        out.append(f"- No trades logged in the last {d} days.")
    if f.get("traded"):
        out.append("- Logged trades in: " + ", ".join(f"{s} ({n})" for s, n in f["traded"]) + ".")
    if f.get("named"):
        out.append("- Names most in chat: " + ", ".join(f"{s} ({n})" for s, n in f["named"]) + ".")
    if f.get("answers"):
        out.append("- Talks most with: " + ", ".join(f"{name} ({n})" for name, n in f["answers"]) + ".")
    return out


def write_personality(profile_text: str, section_lines: list[str]) -> str:
    """The profile with its Personality and style section replaced by
    `section_lines`. The writer's paragraph, inline or below the heading,
    is discarded. A profile without the section gets it after its first
    line (the name header) or at the top."""
    section = "**Personality and style.**\n" + "\n".join(section_lines)
    text = profile_text or ""
    m = _SECTION_RE.search(text)
    if m:
        return text[:m.start()] + section + text[m.end():]
    if text and not text.lstrip().startswith("**"):
        # a paragraph with no heading, before the first section: it is the
        # writer's paragraph, and it goes
        cut = re.search(r"\n\s*\*\*", text)
        return section + ("\n\n" + text[cut.start():].lstrip("\n") if cut else "")
    first, sep, rest = text.partition("\n")
    # the name header ("**BK (bankerkyle, <@id>) — 26754 msgs**"), never a
    # section heading such as "**Voice.**"
    if first.startswith("**") and rest and ("<@" in first or first.rstrip().endswith("msgs**")):
        rest = rest.lstrip("\n")
        if not rest.startswith("**"):
            # the name header, then a paragraph with no heading
            cut = re.search(r"\n\s*\*\*", rest)
            rest = rest[cut.start():].lstrip("\n") if cut else ""
        return first + "\n\n" + section + ("\n\n" + rest if rest else "")
    # starts with a section heading: the section goes first, nothing is cut
    return section + ("\n\n" + text.lstrip("\n") if text else "")


def rewrite(profile_text: str, user_id: int) -> str:
    """`write_personality` with the member's facts."""
    return write_personality(profile_text, lines(facts(user_id)))
