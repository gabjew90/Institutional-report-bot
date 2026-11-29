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

The contract here is the ledger's: code fetches the conversation, a model
picks which messages answer the question by their ids, code posts each
picked message word for word with its author and time. No model types a
member's words.

- `asks`: the asker's own words ask what the room said or thinks
- `conversation`: the stored messages that name the stock, and the
  conversation after each, in the same channel (pure, from rows)
- `pick`: one structured Flash-Lite call returns the ids of the messages
  that state a view on the stock (spend `ask_room_pick`). The first live run
  left the picking to the answering model, which ignored the instruction,
  and the fallback posted questions to the bot.
- `inject`: the block the answering model sees: the picked messages, which
  code posts, and the rest of the conversation for its one-line summary
- `compose`: the posted answer. The picked messages go under the model's
  lines as code wrote them, and a model line that puts in quote marks words
  no fetched message has is dropped. Nothing picked: a line says so.

Replayed over the 1,016 questions logged since 2026-09-01: 2 match, both the
A2 conversation.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
DAYS = 14
SEEDS = 10              # conversations followed, newest first
WINDOW_MIN = 20         # minutes of conversation after a message that names the stock
PER_WINDOW = 40
TOTAL = 200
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
_MENTION_RE = re.compile(r"<@!?\d+>")
PICK_TIMEOUT_S = 6.0
PICK_INSTRUCTION = (
    "You read a trading chat. Given a question and chat messages, each with an id, return the ids "
    "of the messages in which a member states a view, a position, a price target, a plan or a reason "
    "about the stock named. Leave out questions, messages to the bot, bare tickers, chart commands "
    "and messages about something else, even when they sit in the same conversation. At most six "
    "ids. None qualifies: return an empty list.")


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
        # a chart command opens a conversation ("fc ACCH 1h", then the talk about
        # it) though it is never quoted (the live 11-29 run missed the views
        # posted under one)
        text = r.get("content") or ""
        if not (names_it(text, pats) or (_CHART_RE.match(text) and any(p.search(text) for p in pats))):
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
    """The block the answering model sees."""
    sym = res.get("symbol") or "?"
    msgs = res.get("messages") or []
    picked = set(res.get("picked") or [])
    head = (f"WHAT THE ROOM SAID ABOUT {sym}, read by the system from the stored chat of the last "
            f"{res.get('days', DAYS)} days. The system posts the messages marked POSTED word for word "
            f"with their authors and times under your answer. Write at most one line that sums up "
            f"what they say, and do not quote members or restate their numbers yourself.")
    if not msgs:
        return head + f"\n\nNo stored message in that window names {sym}. Say so in one line."
    if res.get("pick_failed"):
        head += " The system could not pick the messages this time: sum up the conversation in one line."
    elif not picked:
        head += f" No message states a view on {sym}: say the room has talked about it without one."
    lines = [("POSTED " if m["id"] in picked else "") + f"{m['author']}, {stamp(m['posted_at'])}: {m['text']}"
             for m in msgs]
    return head + "\n\n" + "\n".join(lines)


def _norm(s: str) -> str:
    s = (s or "").lower().replace("’", "'")
    return " ".join(re.findall(r"[a-z0-9$%]+(?:'[a-z]+)?", s))


def quote_line(m: dict) -> str:
    text = " ".join(_MENTION_RE.sub("@member", m["text"]).split())
    return f"→ **{m['author']}** ({stamp(m['posted_at'])}): \"{text}\""


def pick_prompt(symbol: str, asked: str, msgs: list[dict]) -> str:
    lines = [f"{m['id']}: {m['author']}: {m['text']}" for m in msgs]
    return f"Stock: {symbol}\nQuestion: {asked or 'what has the room said about it'}\n\n" + "\n".join(lines)


def read_pick(raw: str, msgs: list[dict]) -> list[int]:
    """The ids of the pick call's answer that are fetched messages, at most
    MAX_QUOTES, in the order given."""
    import json
    try:
        ids = (json.loads(raw or "") or {}).get("ids") or []
    except (ValueError, TypeError, AttributeError):
        return []
    known = {m["id"] for m in msgs}
    out: list[int] = []
    for i in ids:
        try:
            i = int(i)
        except (TypeError, ValueError):
            continue
        if i in known and i not in out:
            out.append(i)
    return out[:MAX_QUOTES]


_client = None


async def pick(symbol: str, asked: str, msgs: list[dict]) -> list[int] | None:
    """The messages that state a view on the stock, by one structured call.
    None on a failure or a slow reply."""
    import asyncio
    global _client
    if not msgs:
        return []
    try:
        from google.genai import types
        from config import settings
        if _client is None:
            from ai_analysis.usage_ledger import make_client
            key = settings.google_ask_api_key or settings.google_api_key
            if not key:
                return None
            _client = make_client("ask_room_pick", api_key=key)
        safety = [types.SafetySetting(category=c, threshold=types.HarmBlockThreshold.BLOCK_NONE)
                  for c in (types.HarmCategory.HARM_CATEGORY_HARASSMENT,
                            types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
                            types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
                            types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT)]
        config = types.GenerateContentConfig(
            system_instruction=PICK_INSTRUCTION, safety_settings=safety, temperature=0.0,
            max_output_tokens=120, response_mime_type="application/json",
            response_schema={"type": "OBJECT",
                             "properties": {"ids": {"type": "ARRAY", "items": {"type": "INTEGER"}}},
                             "required": ["ids"]},
            thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"))
        resp = await asyncio.wait_for(_client.aio.models.generate_content(
            model=settings.ask_gemini_model or settings.gemini_model,
            contents=pick_prompt(symbol, asked, msgs), config=config), PICK_TIMEOUT_S)
        return read_pick((getattr(resp, "text", None) or "").strip(), msgs)
    except Exception as e:
        import logging
        logging.getLogger(__name__).info(f"room quotes: no pick ({type(e).__name__})")
        return None


def compose(answer: str, res: dict) -> tuple[str, dict]:
    """(the posted answer, what was done). The picked messages go under the
    model's lines as code wrote them. A model line quoting words no fetched
    message carries goes, and so does a QUOTES line or an id the model wrote."""
    from discord_bot.answer_trace import quotes as _quotes
    msgs = {m["id"]: m for m in res.get("messages") or []}
    picked = [i for i in res.get("picked") or [] if i in msgs][:MAX_QUOTES]
    info = {"picked": len(picked), "dropped": 0}
    body = _QUOTES_RE.sub("", answer or "")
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
    sym = res.get("symbol") or ""
    days = res.get("days", DAYS)
    if picked:
        lines = [f"→ **What chat said about {sym}** (from the stored messages):"]
        lines += [quote_line(msgs[i]) for i in sorted(picked, key=lambda i: str(msgs[i]["posted_at"]))]
    elif msgs and res.get("pick_failed"):
        n = res.get("conversations") or 1
        lines = [f"→ {n} conversation{'s' if n != 1 else ''} in the last {days} days name **{sym}**. "
                 f"The messages could not be sorted just now, so none is quoted."]
    elif msgs:
        n = res.get("conversations") or 1
        lines = [f"→ {n} conversation{'s' if n != 1 else ''} in the last {days} days name **{sym}**, "
                 f"and no message in {'them' if n != 1 else 'it'} states a view on it."]
    else:
        lines = [f"→ No stored message from the last {days} days names **{sym}**."]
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
    picked = await pick(sym, str(args.get("asked") or ""), msgs)
    return {"status": "ok", "symbol": sym, "days": DAYS, "conversations": n, "messages": msgs,
            "picked": picked or [], "pick_failed": picked is None}
