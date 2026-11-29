"""What the room said about a stock, posted from the chat log by code
(2026-11-29 audit A2, and the first piece of the evidence ledger's step 1).

"What is their plan to fix their debt problems. Also what have people in chat
said about that?" (ACCH, 2026-11-25) was answered "the room dismissed the
valuation as 'peasant money', with Sam and SV calling the outlook 'fatal
pain'... nobody is holding a straight thesis". Both quotes were real and
neither was about the stock: one was about the size of a member's position,
the other a reply to a question about a tweet. An hour earlier one member had
called the stock "Full port worthy" and suggested a 10k position, and another
had laid out a thesis. The turn had no chat search: a reply under a stock
answer is a data shape, and the model quoted from the recent chat it was
shown.

The contract here is the ledger's: code fetches the conversation, the model
picks which messages answer the question by their ids, code posts each
picked message word for word with its author and time. The model never types
a member's words.

- `asks`: the asker's own words ask what the room said or thinks
- `conversation`: the stored messages that name the stock, and the
  conversation after each, in the same channel (pure, from rows)
- `inject`: the block the model sees, every message with its id
- `compose`: the posted answer. The model's QUOTES line becomes code lines,
  and a model line that puts in quote marks words no fetched message has is
  dropped. When the model picked nothing, the messages that name the stock
  are posted, newest first.

Replayed over the 1,016 questions logged since 2026-09-01: 2 match, both the
A2 conversation.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
DAYS = 14
SEEDS = 6               # conversations followed, newest first
WINDOW_MIN = 20         # minutes of conversation after a message that names the stock
PER_WINDOW = 40
TOTAL = 120
MAX_QUOTES = 6

_ROOM = (r"(?:chat|the\s+room|here|discord|the\s+group|y.?all|you\s+guys|everyone|everybody|"
         r"people|members?|the\s+guys|anyone|anybody|ppl)")
_SAID = r"(?:said|say(?:ing)?|think(?:ing)?|thoughts?|posted|talk(?:ed|ing)|views?|opinions?|take|feel)"
_ASKS_RE = re.compile(
    r"\b(?:what|how)\b.{0,30}?\b" + _ROOM + r"\b.{0,25}?\b" + _SAID + r"\b"
    r"|\b" + _SAID + r"\b.{0,12}\bin\s+(?:the\s+)?(?:chat|room|here|discord)\b"
    r"|\bwhat\s+(?:was|has\s+been)\s+said\b", re.I)
# a count or a rate of messages is chat_count's (discord_bot/chat_count.py)
_NOT_RE = re.compile(r"\bhow\s+many\b|\baverage\b|\bper\s+day\b", re.I)
_CHART_RE = re.compile(r"^\s*fc\s", re.I)
_QUOTES_RE = re.compile(r"^\s*(?:→\s*)?\**QUOTES:?\**\s*:?\s*(.*)$", re.I | re.M)
_ID_RE = re.compile(r"\bm(\d+)\b")


def asks(own: str) -> bool:
    """The asker's words ask what the room said about something."""
    return bool(_ASKS_RE.search(own or "")) and not _NOT_RE.search(own or "")


def terms(symbol: str, company: str = "", words: frozenset[str] = frozenset()) -> list[re.Pattern]:
    """How a message names the stock: the symbol in capitals or as a
    cashtag, the symbol in lowercase when it is no English word, and the
    company's first name word when it is five letters or more and no word."""
    s = re.escape(symbol.upper())
    pats = [re.compile(r"(?<![\w$])\$?" + s + r"\b"), re.compile(r"\$" + s + r"\b", re.I)]
    if symbol.lower() not in words:
        pats.append(re.compile(r"(?<![\w$])" + s + r"\b", re.I))
    first = re.split(r"[\s,.]", (company or "").strip())[0]
    if len(first) >= 5 and first.lower() not in words:
        pats.append(re.compile(r"\b" + re.escape(first) + r"\b", re.I))
    return pats


def names_it(text: str, pats: list[re.Pattern]) -> bool:
    return bool(text) and not _CHART_RE.match(text) and any(p.search(text) for p in pats)


def _when(iso: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None


def seeds(rows: list[dict], pats: list[re.Pattern], n: int = SEEDS) -> list[dict]:
    """The newest messages that name the stock, one per conversation: a
    message within WINDOW_MIN of a newer seed in its channel is in that
    seed's conversation already."""
    out: list[dict] = []
    for r in sorted(rows, key=lambda r: str(r.get("posted_at") or ""), reverse=True):
        if not names_it(r.get("content") or "", pats):
            continue
        t = _when(r.get("posted_at"))
        if t is None:
            continue
        if any(o["channel_id"] == r.get("channel_id")
               and abs((_when(o["posted_at"]) - t).total_seconds()) < WINDOW_MIN * 60 for o in out):
            continue
        out.append(r)
        if len(out) >= n:
            break
    return out


def window(seed: dict) -> tuple[str, str]:
    """The UTC bounds of a seed's conversation: two minutes before it (the
    question it answered), WINDOW_MIN after."""
    t = _when(seed["posted_at"])
    return ((t - timedelta(minutes=2)).isoformat(), (t + timedelta(minutes=WINDOW_MIN)).isoformat())


def conversation(windows: list[list[dict]], pats: list[re.Pattern]) -> list[dict]:
    """The messages of the windows, deduplicated and oldest first, chart
    commands and empty messages left out, at most TOTAL."""
    seen, out = set(), []
    for rows in windows:
        for r in rows[:PER_WINDOW]:
            text = (r.get("content") or "").strip()
            if not text or _CHART_RE.match(text) or r.get("id") in seen:
                continue
            seen.add(r.get("id"))
            out.append({"id": int(r["id"]), "author_id": r.get("author_id"),
                        "author": r.get("author_display") or r.get("author_username") or "?",
                        "channel": r.get("channel_name") or "", "posted_at": r.get("posted_at"),
                        "text": text[:400], "names_it": names_it(text, pats)})
    out.sort(key=lambda m: str(m["posted_at"]))
    return out[-TOTAL:]


def stamp(iso: str) -> str:
    t = _when(iso)
    if t is None:
        return ""
    t = t.astimezone(ET)
    return f"{t:%b} {t.day}, {t.strftime('%I:%M %p').lstrip('0')} ET"


def inject(res: dict) -> str:
    """The block the model sees."""
    sym = res.get("symbol") or "?"
    msgs = res.get("messages") or []
    head = (f"WHAT THE ROOM SAID ABOUT {sym}, read by the system from the stored chat of the last "
            f"{res.get('days', DAYS)} days: each message that names {sym}, with the conversation "
            f"after it. Pick the messages that state a view on {sym} (up to {MAX_QUOTES}) and write "
            f"their ids on one line of your answer, exactly: QUOTES: m123, m456. The system posts "
            f"each picked message word for word with its author and time. Do not quote members "
            f"yourself and do not describe what a message says beyond your own one-line summary. "
            f"A message that is about something else is not a view on {sym}.")
    if not msgs:
        return head + f"\n\nNo stored message in that window names {sym}. Say so."
    lines = [f"[m{m['id']}] {m['author']}, {stamp(m['posted_at'])}: {m['text']}" for m in msgs]
    return head + "\n\n" + "\n".join(lines)


def _norm(s: str) -> str:
    s = (s or "").lower().replace("’", "'")
    return " ".join(re.findall(r"[a-z0-9$%]+(?:'[a-z]+)?", s))


def quote_line(m: dict) -> str:
    text = " ".join(m["text"].split())
    return f"→ **{m['author']}** ({stamp(m['posted_at'])}): \"{text}\""


def compose(answer: str, res: dict) -> tuple[str, dict]:
    """(the posted answer, what was done). The model's QUOTES line is
    replaced by the picked messages as code wrote them, under the model's
    other lines. A model line quoting words no fetched message carries goes."""
    from discord_bot.answer_trace import quotes as _quotes
    msgs = {m["id"]: m for m in res.get("messages") or []}
    info = {"picked": 0, "fallback": False, "dropped": 0}
    picked: list[int] = []
    for m in _QUOTES_RE.finditer(answer or ""):
        for i in _ID_RE.findall(m.group(1)):
            if int(i) in msgs and int(i) not in picked:
                picked.append(int(i))
    body = _QUOTES_RE.sub("", answer or "")
    # the model may also cite ids inline ("[m97043848]"): they are not for the room
    body = re.sub(r"\[?\bm\d{6,}\b\]?", "", body)
    fetched = _norm("\n".join(m["text"] for m in msgs.values()))
    keep = []
    for para in re.split(r"\n\s*\n|\n(?=\s*→)", body):
        if not para.strip():
            continue
        if any(_norm(q) not in fetched for q in _quotes(para)):
            info["dropped"] += 1
            continue
        keep.append(para.strip())
    if not picked:
        info["fallback"] = True
        picked = [m["id"] for m in sorted(msgs.values(), key=lambda m: str(m["posted_at"]), reverse=True)
                  if m["names_it"]][:4]
    picked = picked[:MAX_QUOTES]
    info["picked"] = len(picked)
    sym = res.get("symbol") or ""
    if picked:
        lines = [f"→ **What chat said about {sym}** (from the stored messages):"]
        lines += [quote_line(msgs[i]) for i in sorted(picked, key=lambda i: str(msgs[i]["posted_at"]))]
    else:
        lines = [f"→ No stored message from the last {res.get('days', DAYS)} days names **{sym}**."]
    info["lines"] = lines
    return "\n\n".join([*keep, "\n".join(lines)]).strip(), info


async def _execute_room_said(args: dict) -> dict:
    """The room_said prefetch: the conversations that name the stock in the
    last DAYS days, read from the chat log. Reads only."""
    import asyncio
    from datetime import timezone
    import db
    from discord_bot import listed_symbols
    sym = str(args.get("symbol") or "").upper().strip().lstrip("$")
    if not sym:
        return {"status": "error", "error": "no symbol"}
    words = listed_symbols.english_words()
    company = listed_symbols.name(sym) or ""
    pats = terms(sym, company, words)
    first = re.split(r"[\s,.]", company.strip())[0] if company else ""
    like = [sym.lower()] + ([first.lower()] if len(first) >= 5 and first.lower() not in words else [])
    since = (datetime.now(timezone.utc) - timedelta(days=DAYS)).isoformat()

    def _work() -> tuple[list[dict], int]:
        found = seeds(db.chat_mentions(like, since), pats)
        wins = [db.chat_window(s["channel_id"], *window(s), limit=PER_WINDOW) for s in found]
        return conversation(wins, pats), len(found)

    msgs, n = await asyncio.to_thread(_work)
    return {"status": "ok", "symbol": sym, "days": DAYS, "conversations": n, "messages": msgs}
