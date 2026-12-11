"""How an /ask answer was received, read from the room's next 15 minutes
(2026-12-09, step 6 of the owner's direction of 2026-12-08: the loop).

scripts/ask_outcomes.py reads the ask logs, so it sees a complaint only when
it was posted as a reply to the bot. On the window of audit run 16 it
counted 2 answers that did not land where a hand count of the room found 12:
"that can't be right" said to the room, the question put to another member,
a contrary fact stated plainly. Those are in chat, not in the ask logs.

This module reads the chat. For each stored answer (`ask_bot_answers`) it
takes the messages posted in the same channel in the 15 minutes after it
and asks one structured model call how the room took the answer, from a
closed list:

- wrong: someone says a fact in it is false, or states the contrary fact
- missed: it did not answer what was asked, or was about the wrong thing
- asked_again: the question is put again, to the bot or to the room
- mocked: the answer is derided without a reason given
- landed: used, agreed with, thanked, laughed at, or carried on from
- no_signal: nothing in the window reacts to it

The first four are `DID_NOT_LAND`. Code checks the reading: every verdict
other than no_signal must point at messages that were in the window, or it
is stored as no_signal with `unbacked` set. An answer with no message after
it is no_signal with no model call.

Measured 2026-12-09 on the 328 answers of 11-09 to 12-08. Two blind
reviewers labelled 123 of them (every answer any version of this reader
flagged, and 56 drawn at random from the rest) and agreed with each other
on 120. Against them `gemini-3.8-flash` caught 33 of the 39 answers that
did not land with 2 false alarms among 81, and the /ask model
(`gemini-3.5-flash-lite`) 29 with 7. The judge was 3.8 Flash from 12-09
to 12-11 and is the /ask model since (owner, 2026-12-11: "Stay on flash
lite"; `room_outcome_model` empty), so verdicts stored before and after
that day come from different judges.
One of the 56 drawn at random did not land, so the readers together miss
about 2% of what they pass. The log-only measure flagged 13 of the 328,
this reader 41, and the reviewers' labels put the true count near 43.
Where the line falls between a further question and the same question
asked again is a judgment: my own labels differed from the reviewers' on
about one flagged answer in eight. Read the number as a trend, and read the
listed answers before acting on one.

Member messages are read on the worker and never leave it: the stored row
(`ask_outcome_reads`) holds the verdict, the ids of the messages it rests
on and a short note, and nothing here is published.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

VERSION = 3
WINDOW_MIN = 15
MAX_MESSAGES = 30
READ_TIMEOUT_S = 40.0
BACKFILL_DAYS = 31.0

VERDICTS = ("wrong", "missed", "asked_again", "mocked", "landed", "no_signal")
DID_NOT_LAND = frozenset({"wrong", "missed", "asked_again", "mocked"})

INSTRUCTION = (
    "You judge how one answer from a bot was received in a Discord room of options and crypto traders. "
    "You get the question a member asked, the bot's answer, and the messages posted in that channel in "
    "the 15 minutes after the answer, each with a tag like [m3]. Most of those messages are the room's "
    "own conversation and say nothing about the answer. Reply with JSON only.\n\n"
    "verdict, exactly one of:\n"
    "- wrong: someone says a fact in the answer is false, or states a different number, date or fact "
    "about the same thing, with or without a word like \"wrong\".\n"
    "- missed: someone says the answer did not give what was asked, left the asked thing out, or was "
    "about the wrong thing, the wrong person or the wrong team.\n"
    "- asked_again: the same question is put again in the same or other words, to the bot or to the "
    "room, or the asker tells the bot to redo it, or another member answers it because the bot did not.\n"
    "- mocked: someone derides the answer as bad or useless without saying what is wrong with it.\n"
    "- landed: someone uses the answer, agrees with it, thanks the bot, laughs at its joke, or carries on "
    "from it with a further question.\n"
    "- no_signal: no message reacts to the answer.\n\n"
    "How to judge:\n"
    "- Judge the room's reaction, never the answer. When no message reacts to it the verdict is "
    "no_signal, however poor the answer looks to you.\n"
    "- Only a reaction to THIS answer counts. A complaint about another message, about the market or "
    "about a member is no_signal. When you cannot tell what a message reacts to, it is no_signal.\n"
    "- Lines marked [bot] show where the bot posted a LATER answer to another question. A message after "
    "such a line reacts to that later answer, not to this one, unless it plainly refers to this one.\n"
    "- The bot roasts members when asked. An insult thrown back at the bot after a roast or a joke is "
    "banter and counts as landed. A member told off by the bot who argues his side is landed too.\n"
    "- Sarcastic praise of a bad answer is mocked.\n"
    "- Compare each later question with the QUESTION. When it asks for something the QUESTION did not "
    "ask for (more detail, a next step, another name, another number, a new subject), it is a further "
    "question and counts as landed, even when it shows the asker wanted more. asked_again and missed are "
    "for the SAME thing the QUESTION asked for: it is asked again, or the member says it was not given "
    "(\"no, I meant\", \"so again\", \"it didn't say\", \"give me a number\", \"just the time\").\n"
    "- When one message complains and another accepts, the complaint decides.\n"
    "- The asker's reaction outweighs another member's.\n\n"
    "evidence: the tags of the messages the verdict rests on, at most four. Empty for no_signal.\n"
    "by_asker: true when one of the evidence messages is by the asker.\n"
    "note: at most 15 words saying what the reaction was.")

SCHEMA = {"type": "OBJECT", "properties": {
    "verdict": {"type": "STRING", "enum": list(VERDICTS)},
    "evidence": {"type": "ARRAY", "items": {"type": "STRING"}},
    "by_asker": {"type": "BOOLEAN"},
    "note": {"type": "STRING"}},
    "required": ["verdict", "evidence", "by_asker", "note"]}


def _utc(s: str) -> datetime:
    """A stored time as an aware UTC datetime. `answered_at` is SQLite's
    "YYYY-MM-DD HH:MM:SS", `posted_at` is ISO with an offset."""
    s = (s or "").strip().replace(" ", "T")
    dt = datetime.fromisoformat(s)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def answers(conn, since: datetime, until: datetime, *, unread_only: bool = False) -> list[dict]:
    """Stored answers in [since, until), oldest first."""
    sql = ("SELECT a.id, a.asker_user_id, a.channel_id, a.question, a.answer, a.answered_at, a.turn_json "
           "FROM ask_bot_answers a WHERE a.answered_at >= ? AND a.answered_at < ?")
    if unread_only:
        sql += " AND NOT EXISTS (SELECT 1 FROM ask_outcome_reads r WHERE r.answer_id = a.id)"
    out = []
    for r in conn.execute(sql + " ORDER BY a.id",
                          (since.strftime("%Y-%m-%d %H:%M:%S"), until.strftime("%Y-%m-%d %H:%M:%S"))):
        try:
            turn = json.loads(r[6]) if r[6] else {}
        except ValueError:
            turn = {}
        out.append({"id": r[0], "asker_id": r[1], "channel_id": r[2], "question": r[3] or "",
                    "answer": r[4] or "", "answered_at": r[5],
                    # under the shape the patterns chose when a reading
                    # replaced it, so the per-shape share stays comparable
                    "shape": (turn or {}).get("pattern_shape") or (turn or {}).get("shape")})
    return out


def messages_after(conn, channel_id: int, answered_at: str) -> list[dict]:
    """The channel's messages in the WINDOW_MIN minutes after an answer.
    Bot posts are never stored, so every row is a member's. A reply whose
    parent is not a stored message answers a bot post."""
    t0 = _utc(answered_at)
    rows = conn.execute(
        "SELECT m.id, m.author_id, COALESCE(m.author_display, m.author_username), m.content, m.posted_at, "
        "m.reply_parent_id, p.author_id, COALESCE(p.author_display, p.author_username), "
        "m.has_attachments "
        "FROM chat_messages m LEFT JOIN chat_messages p ON p.discord_message_id = m.reply_parent_id "
        "WHERE m.channel_id = ? AND m.posted_at > ? AND m.posted_at <= ? ORDER BY m.posted_at LIMIT ?",
        (channel_id, _iso(t0), _iso(t0 + timedelta(minutes=WINDOW_MIN)), MAX_MESSAGES)).fetchall()
    out = []
    for r in rows:
        reply = None
        if r[5]:
            reply = (r[7] or "a member") if r[6] is not None else "the bot"
        out.append({"id": r[0], "author_id": r[1], "author": r[2] or "member", "text": r[3] or "",
                    "at": _utc(r[4]), "minutes": max(0, int((_utc(r[4]) - t0).total_seconds() // 60)),
                    "reply_to": reply, "image": bool(r[8])})
    return out


def later_answers(conn, answer: dict) -> list[dict]:
    """The bot's other answers in the same channel inside this answer's
    window. A complaint posted after one of them is most likely about it."""
    t0 = _utc(answer["answered_at"])
    rows = conn.execute(
        "SELECT a.answered_at, a.asker_user_id, a.answer, (SELECT COALESCE(m.author_display, "
        "m.author_username) FROM chat_messages m WHERE m.author_id = a.asker_user_id ORDER BY m.id DESC "
        "LIMIT 1) FROM ask_bot_answers a WHERE a.channel_id = ? AND a.id != ? AND a.answered_at > ? "
        "AND a.answered_at <= ? ORDER BY a.answered_at",
        (answer["channel_id"], answer["id"], t0.strftime("%Y-%m-%d %H:%M:%S"),
         (t0 + timedelta(minutes=WINDOW_MIN)).strftime("%Y-%m-%d %H:%M:%S"))).fetchall()
    return [{"at": _utc(r[0]), "minutes": max(0, int((_utc(r[0]) - t0).total_seconds() // 60)),
             "asker": (r[3] or "a member") + (" (the asker)" if r[1] == answer["asker_id"] else ""),
             "text": " ".join((r[2] or "").split())[:140]} for r in rows]


def _asker_words(question: str) -> str:
    """The asker's own words with the message they replied to, without the
    quoted member blocks the prompt builder adds."""
    try:
        from discord_bot import ask_router
        own = ask_router.asker_text(question) or ""
        m = ask_router._REPLY_BLOCK_RE.search(question or "")
        if m:
            return (f"(replying to {m.group('who').strip()}: \"{m.group('parent').strip()[:300]}\")\n"
                    + own)
        return own or (question or "")[-600:]
    except Exception:
        return (question or "")[-600:]


def packet(answer: dict, messages: list[dict], channel_name: str = "", asker_name: str = "",
           later: list[dict] | tuple = ()) -> str:
    """The text the model reads. `later`: the bot's later answers in the
    window, shown in time order between the messages."""
    lines = [f"[channel: #{channel_name or answer['channel_id']}]",
             f"[the asker: {asker_name or 'the member who asked'}]",
             "QUESTION:", _asker_words(answer["question"])[-900:].strip(),
             "BOT ANSWER:", (answer["answer"] or "").strip()[:1600],
             f"THE NEXT {WINDOW_MIN} MINUTES IN THE CHANNEL:"]
    pending = sorted(later, key=lambda x: x["at"])
    for i, m in enumerate(messages, 1):
        while pending and pending[0]["at"] <= m["at"]:
            b = pending.pop(0)
            lines.append(f"[bot] +{b['minutes']}m the bot posted a later answer, to {b['asker']}: "
                         f"\"{b['text']}\"")
        who = m["author"] + (" (the asker)" if m["author_id"] == answer["asker_id"] else "")
        to = f", replying to {m['reply_to']}" if m["reply_to"] else ""
        text = (m["text"] or "").strip()[:320] or ("(an image)" if m["image"] else "(no text)")
        lines.append(f"[m{i}] +{m['minutes']}m {who}{to}: {text}")
    return "\n".join(lines)


def check(raw: str, answer: dict, messages: list[dict]) -> dict | None:
    """The call's JSON as a checked reading, or None when it is not the
    form asked for. A verdict that rests on no message of the window is
    stored as no_signal."""
    try:
        out = json.loads(raw or "")
    except (ValueError, TypeError):
        return None
    if not isinstance(out, dict) or out.get("verdict") not in VERDICTS:
        return None
    picked = []
    for tag in out.get("evidence") or []:
        t = str(tag).strip().strip("[]").lower()
        if t.startswith("m") and t[1:].isdigit() and 1 <= int(t[1:]) <= len(messages):
            m = messages[int(t[1:]) - 1]
            if m["id"] not in [p["id"] for p in picked]:
                picked.append(m)
    verdict, unbacked = out["verdict"], False
    if verdict != "no_signal" and not picked:
        verdict, unbacked = "no_signal", True
    if verdict == "no_signal":
        picked = []
    return {"v": VERSION, "verdict": verdict, "unbacked": unbacked,
            "evidence": [m["id"] for m in picked[:4]],
            "by_asker": any(m["author_id"] == answer["asker_id"] for m in picked),
            "note": str(out.get("note") or "")[:160], "said": out["verdict"]}


def silent() -> dict:
    """The reading of an answer nobody posted after."""
    return {"v": VERSION, "verdict": "no_signal", "unbacked": False, "evidence": [],
            "by_asker": False, "note": "", "said": "no_signal"}


def config(safety_settings=None, thinking: str = "MEDIUM"):
    from google.genai import types
    return types.GenerateContentConfig(
        system_instruction=INSTRUCTION, safety_settings=safety_settings, temperature=0.0,
        max_output_tokens=2000, response_mime_type="application/json", response_schema=SCHEMA,
        thinking_config=types.ThinkingConfig(thinking_level=thinking))


def safety_off():
    """Room chat is profane, and a refused read is a missing measurement."""
    from google.genai import types
    return [types.SafetySetting(category=c, threshold=types.HarmBlockThreshold.BLOCK_NONE) for c in (
        types.HarmCategory.HARM_CATEGORY_HARASSMENT, types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
        types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
        types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT)]


async def read_one(client, answer: dict, messages: list[dict], *, channel_name: str = "",
                   asker_name: str = "", later: list[dict] | tuple = (), model: str | None = None,
                   thinking: str | None = None, timeout: float = READ_TIMEOUT_S) -> dict | None:
    """One answer's reading, or None when the call failed (it is read again
    on the next run). The model is `room_outcome_model`, and the /ask model
    when that one cannot be called (retired, or not on the key)."""
    if not messages:
        return silent()
    from config import settings
    fallback = settings.ask_gemini_model or settings.gemini_model
    text = packet(answer, messages, channel_name, asker_name, later)
    tried = []
    for m in (model or settings.room_outcome_model or fallback, fallback):
        if m in tried:
            continue
        tried.append(m)
        try:
            resp = await asyncio.wait_for(client.aio.models.generate_content(
                model=m, contents=text,
                config=config(safety_off(), thinking or settings.room_outcome_thinking)), timeout)
        except Exception as e:
            log.info(f"room outcome: no reading for answer {answer['id']} on {m} ({type(e).__name__})")
            continue
        out = check((getattr(resp, "text", None) or "").strip(), answer, messages)
        if out is not None:
            out["model"] = m
            return out
    return None


def names(conn, answer: dict) -> tuple[str, str]:
    """(channel name, asker's display name) for the packet, '' when unknown."""
    ch = conn.execute("SELECT channel_name FROM chat_messages WHERE channel_id = ? ORDER BY id DESC LIMIT 1",
                      (answer["channel_id"],)).fetchone()
    who = conn.execute("SELECT COALESCE(author_display, author_username) FROM chat_messages "
                       "WHERE author_id = ? ORDER BY id DESC LIMIT 1", (answer["asker_id"],)).fetchone()
    return (ch[0] if ch else "", who[0] if who else "")


async def run(days: float = 7.0, limit: int = 300, concurrency: int = 4) -> dict:
    """Read every stored answer of the last `days` that has no reading yet
    and is older than the window. The nightly job. Returns counts."""
    import db
    from ai_analysis.usage_ledger import make_client
    from config import settings
    key = settings.google_ask_api_key or settings.google_api_key
    if not key:
        return {"read": 0, "skipped": "no key"}
    client = make_client("ask_outcome", api_key=key)
    now = datetime.now(timezone.utc)

    def _load():
        conn = db.get_connection()
        # the first run reads a month back, so the report starts with a baseline
        first = conn.execute("SELECT 1 FROM ask_outcome_reads LIMIT 1").fetchone() is None
        span, cap = (max(days, BACKFILL_DAYS), 600) if first else (days, limit)
        todo = answers(conn, now - timedelta(days=span), now - timedelta(minutes=WINDOW_MIN + 5),
                       unread_only=True)[-cap:]
        return [(a, messages_after(conn, a["channel_id"], a["answered_at"]), *names(conn, a),
                 later_answers(conn, a)) for a in todo]

    work = await asyncio.to_thread(_load)
    sem = asyncio.Semaphore(concurrency)
    # judged: readings that came from a model call (an answer nobody posted
    # after is read with none)
    counts = {"read": 0, "judged": 0, "failed": 0, "did_not_land": 0}

    async def _one(a, msgs, ch, who, later):
        async with sem:
            r = await read_one(client, a, msgs, channel_name=ch, asker_name=who, later=later)
        if r is None:
            counts["failed"] += 1
            return
        await asyncio.to_thread(db.record_outcome_read, a, r, len(msgs))
        counts["read"] += 1
        counts["judged"] += bool(msgs)
        counts["did_not_land"] += r["verdict"] in DID_NOT_LAND

    await asyncio.gather(*[_one(*w) for w in work])
    return counts
