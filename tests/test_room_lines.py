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


def _res(picked=None):
    return {"symbol": "ZZZQ", "days": 14, "conversations": 1, "picked": picked or [],
            "messages": L.conversation([CONVO], L.terms("ZZZQ", "", WORDS))}


def test_the_question_is_read_from_the_askers_words():
    assert L.asks("What is their plan to fix their debt problems Also what have people in chat said about that?")
    assert L.asks("Go deeper on what was said in chat, why should I invest here")
    assert L.asks("what does the room think about zzzq")
    assert not L.asks("how many messages have I sent in here, on average per day")
    assert not L.asks("what is the debt plan")


def test_the_router_adds_the_chat_read_to_a_stock_question():
    r = R.classify("what does everyone in chat think about $NVDA")
    assert any(t == R.T_ROOM_SAID and a["symbol"] == "NVDA" and "think" in a["asked"]
               for t, a in r.prefetch)
    r = R.classify("what is NVDA's debt")
    assert not any(t == R.T_ROOM_SAID for t, _ in r.prefetch)


def test_a_message_names_the_stock_by_symbol_or_name():
    pats = L.terms("ZZZQ", "Zedquant Health Inc", WORDS)
    assert L.names_it("Imagine ZZZQ at $1", pats) and L.names_it("shares of zzzq", pats)
    assert L.names_it("they renamed to Zedquant", pats)
    assert not L.names_it("fc $ZZZQ 1h", pats)          # a chart command
    assert not L.names_it("ZZZQX is another one", pats)
    # a symbol that is an English word is read only in capitals or as a cashtag
    word = L.terms("PAIN", "", WORDS)
    assert L.names_it("PAIN calls", word) and L.names_it("$pain", word)
    assert not L.names_it("so much pain", word)


def test_one_conversation_per_burst_and_the_window_after_it():
    pats = L.terms("ZZZQ", "", WORDS)
    s = L.seeds(CONVO, pats)
    # newest first: 2 opens the conversation and the chart command is inside it
    assert [r["id"] for r in s] == [2]
    lo, hi = L.window(s[0])
    assert lo.startswith("2026-11-25T21:59") and hi.startswith("2026-11-25T22:21")
    msgs = L.conversation([CONVO], pats)
    assert [m["id"] for m in msgs] == [2, 3, 4, 5, 6] and msgs[0]["names_it"]


def test_a_chart_command_opens_a_conversation_it_is_not_quoted_in():
    """The live run of 11-29 missed the views posted under "fc $ACCH 1h":
    no later message of that conversation named the stock."""
    pats = L.terms("ZZZQ", "", WORDS)
    rows = [_row(1, 0, "Kyle", "fc $ZZZQ 1h"), _row(3, 5, "Wock", "What's the thesis?"),
            _row(4, 8, "Abe", "Full port worthy"), _row(9, 45, "Sam", "ZZZQ again")]
    assert [r["id"] for r in L.seeds(rows, pats)] == [9, 1]
    msgs = L.conversation([rows[:3]], pats)
    assert [m["id"] for m in msgs] == [3, 4]


def test_the_block_marks_what_code_posts():
    text = L.inject(_res([4, 5]))
    assert "POSTED Abe, Nov 25, 5:08 PM ET: Full port worthy" in text
    assert "Wock, Nov 25, 5:05 PM ET: What's the thesis behind this?" in text
    assert "No message states a view" in L.inject(_res([]))
    assert "Say so in one line" in L.inject({"symbol": "ZZZQ", "messages": []})


def test_the_pick_keeps_fetched_ids_only():
    msgs = _res()["messages"]
    assert L.read_pick('{"ids": [5, 4, 999, "4", "x"]}', msgs) == [5, 4]
    assert L.read_pick("not json", msgs) == [] and L.read_pick('{"ids": []}', msgs) == []
    assert L.read_pick('{"ids": [2, 3, 4, 5, 6, 2, 1]}', msgs) == [2, 3, 4, 5, 6]


def test_the_picked_messages_are_posted_as_written_and_misquotes_go():
    answer = ("→ One member wants a full position, others joke about the price.\n\n"
              '→ The room dismissed it as "total garbage" and "fatal pain".\n\n'
              "QUOTES: m5, m4")
    out, info = L.compose(answer, _res([5, 4]))
    assert info["picked"] == 2 and info["dropped"] == 1
    assert "total garbage" not in out and "QUOTES" not in out
    assert out.startswith("→ One member wants a full position")
    assert '→ **Abe** (Nov 25, 5:08 PM ET): "Full port worthy"' in out
    assert out.index("Full port worthy") < out.index("10k transfer")       # oldest first
    assert "→ **What chat said about ZZZQ**" in out


def test_nothing_picked_says_so_and_posts_no_message():
    out, info = L.compose("→ Mixed chatter.", _res([]))
    assert info["picked"] == 0 and "Imagine" not in out
    assert out.endswith(
        "1 conversation in the last 14 days name **ZZZQ**, and no message in it states a view on it.")


def test_a_failed_pick_is_not_reported_as_no_view():
    res = dict(_res([]), pick_failed=True)
    out, _ = L.compose("→ Mixed chatter.", res)
    assert "could not be sorted just now" in out and "no message" not in out
    assert "could not pick the messages this time" in L.inject(res)


def test_nothing_stored_says_so():
    out, info = L.compose("→ No one has talked about it.", {"symbol": "ZZZQ", "days": 14, "messages": []})
    assert out.endswith("→ No stored message from the last 14 days names **ZZZQ**.")


def test_a_mention_inside_a_posted_message_is_not_a_raw_id():
    m = {"id": 1, "author": "A", "posted_at": "2026-11-25T22:00:00+00:00",
         "text": "<@1422761344322502807> buy it"}
    assert L.quote_line(m) == '→ **A** (Nov 25, 5:00 PM ET): "@member buy it"'


def test_the_executor_reads_mentions_then_windows_then_picks(monkeypatch):
    import db
    calls = {}
    monkeypatch.setattr(db, "chat_mentions",
                        lambda words, since, limit=400: calls.setdefault("w", words) and CONVO)
    monkeypatch.setattr(db, "chat_window", lambda ch, lo, hi, limit=40: CONVO)
    from discord_bot import listed_symbols
    monkeypatch.setattr(listed_symbols, "name", lambda s: "Zedquant Health Inc")
    monkeypatch.setattr(listed_symbols, "english_words", lambda: WORDS)

    async def fake_pick(sym, asked, msgs):
        calls["asked"] = asked
        return [4]
    monkeypatch.setattr(L, "pick", fake_pick)
    res = asyncio.run(L._execute_room_said({"symbol": "$zzzq", "asked": "what does chat think"}))
    assert res["status"] == "ok" and res["symbol"] == "ZZZQ" and res["conversations"] == 1
    assert calls["w"] == ["zzzq", "zedquant"] and len(res["messages"]) == 5
    assert res["picked"] == [4] and not res["pick_failed"] and calls["asked"] == "what does chat think"

    async def failed_pick(sym, asked, msgs):
        return None
    monkeypatch.setattr(L, "pick", failed_pick)
    res = asyncio.run(L._execute_room_said({"symbol": "ZZZQ"}))
    assert res["picked"] == [] and res["pick_failed"]
