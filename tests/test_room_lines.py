"""What the room said about a stock, posted from the chat log by code
(discord_bot/room_lines.py, 2026-11-29 audit A2). The conversation is
invented: it has the shape of the audit's case and none of its messages."""
import asyncio

from discord_bot import ask_router as R
from discord_bot import room_lines as L

WORDS = frozenset({"pain", "money", "the", "worthy"})


def _row(i, minute, author, text, channel=1):
    return {"id": i, "channel_id": channel, "author_id": 100 + i, "author_username": author.lower(),
            "author_display": author, "channel_name": "stonks", "content": text,
            "posted_at": f"2026-11-25T22:{minute:02d}:00+00:00"}


CONVO = [
    _row(1, 0, "Kyle", "fc $ZZZQ 1h"),
    _row(2, 1, "Kyle", "Imagine ZZZQ at $1 a share"),
    _row(3, 5, "Wock", "What's the thesis behind this?"),
    _row(4, 8, "Abe", "Full port worthy"),
    _row(5, 14, "Abe", "Worth a 10k transfer and don't look at it for 6 months"),
    _row(6, 20, "Sam", "Either severe, or fatal pain"),
]


def test_the_question_is_read_from_the_askers_words():
    assert L.asks("What is their plan to fix their debt problems Also what have people in chat said about that?")
    assert L.asks("Go deeper on what was said in chat, why should I invest here")
    assert L.asks("what does the room think about zzzq")
    assert not L.asks("how many messages have I sent in here, on average per day")
    assert not L.asks("what is the debt plan")


def test_the_router_adds_the_chat_read_to_a_stock_question():
    r = R.classify("what does everyone in chat think about $NVDA")
    assert any(t == R.T_ROOM_SAID and a == {"symbol": "NVDA"} for t, a in r.prefetch)
    r = R.classify("what is NVDA's debt")
    assert not any(t == R.T_ROOM_SAID for t, _ in r.prefetch)


def test_a_message_names_the_stock_by_symbol_or_name():
    pats = L.terms("ZZZQ", "Zedquant Health Inc", WORDS)
    assert L.names_it("Imagine ZZZQ at $1", pats) and L.names_it("shares of zzzq", pats)
    assert L.names_it("they renamed to Zedquant", pats)
    assert not L.names_it("fc $ZZZQ 1h", pats)          # a chart command
    assert not L.names_it("ZZZQX is another one", pats)
    # a symbol that is an English word is read only in capitals or as a cashtag
    mu = L.terms("PAIN", "", WORDS)
    assert L.names_it("PAIN calls", mu) and L.names_it("$pain", mu) and not L.names_it("so much pain", mu)


def test_one_conversation_per_burst_and_the_window_after_it():
    pats = L.terms("ZZZQ", "", WORDS)
    s = L.seeds(CONVO, pats)
    assert [r["id"] for r in s] == [2]           # 1 is a chart command
    lo, hi = L.window(s[0])
    assert lo.startswith("2026-11-25T21:59") and hi.startswith("2026-11-25T22:21")
    msgs = L.conversation([CONVO], pats)
    assert [m["id"] for m in msgs] == [2, 3, 4, 5, 6] and msgs[0]["names_it"]


def test_the_block_lists_every_message_with_its_id():
    res = {"symbol": "ZZZQ", "days": 14, "messages": L.conversation([CONVO], L.terms("ZZZQ", "", WORDS))}
    text = L.inject(res)
    assert "QUOTES: m123, m456" in text and "[m4] Abe, Nov 25, 5:08 PM ET: Full port worthy" in text
    assert "Say so" in L.inject({"symbol": "ZZZQ", "messages": []})


def test_the_picked_messages_are_posted_as_written_and_misquotes_go():
    res = {"symbol": "ZZZQ", "days": 14, "messages": L.conversation([CONVO], L.terms("ZZZQ", "", WORDS))}
    answer = ('→ The room is split: one member wants a full position, others joke about the price.\n\n'
              '→ The room dismissed it as "total garbage" and "fatal pain".\n\n'
              'QUOTES: m5, m4, m999')
    out, info = L.compose(answer, res)
    assert info == {"picked": 2, "fallback": False, "dropped": 1, "lines": info["lines"]}
    assert "total garbage" not in out and "QUOTES" not in out and "m999" not in out
    assert out.startswith("→ The room is split")
    assert '→ **Abe** (Nov 25, 5:08 PM ET): "Full port worthy"' in out
    # oldest first, under a header
    assert out.index("Full port worthy") < out.index("10k transfer")
    assert "→ **What chat said about ZZZQ**" in out


def test_with_no_pick_the_messages_naming_the_stock_are_posted():
    res = {"symbol": "ZZZQ", "days": 14, "messages": L.conversation([CONVO], L.terms("ZZZQ", "", WORDS))}
    out, info = L.compose("→ Mixed views.", res)
    assert info["fallback"] and info["picked"] == 1 and '"Imagine ZZZQ at $1 a share"' in out


def test_nothing_stored_says_so():
    out, info = L.compose("→ No one has talked about it.", {"symbol": "ZZZQ", "days": 14, "messages": []})
    assert out.endswith("→ No stored message from the last 14 days names **ZZZQ**.")


def test_the_executor_reads_mentions_then_windows(monkeypatch):
    import db
    calls = {}
    monkeypatch.setattr(db, "chat_mentions", lambda words, since, limit=400: calls.setdefault("w", words) and CONVO)
    monkeypatch.setattr(db, "chat_window", lambda ch, lo, hi, limit=40: CONVO)
    from discord_bot import listed_symbols
    monkeypatch.setattr(listed_symbols, "name", lambda s: "Zedquant Health Inc")
    monkeypatch.setattr(listed_symbols, "english_words", lambda: WORDS)
    res = asyncio.run(L._execute_room_said({"symbol": "$zzzq"}))
    assert res["status"] == "ok" and res["symbol"] == "ZZZQ" and res["conversations"] == 1
    assert calls["w"] == ["zzzq", "zedquant"] and len(res["messages"]) == 5
