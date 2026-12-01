"""A profile's Personality and style section is written by code from the
logs (scripts/profile_facts.py, owner 2026-12-01: "Profiles not accurate
is unacceptable")."""
import pathlib
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import db  # noqa: E402
from scripts import profile_facts as PF  # noqa: E402

LINES = ["- 10 messages in the last 30 days: 100% in #stonks-yapping."]


def test_the_writers_paragraph_is_replaced_in_every_layout():
    inline = ("**X (x, <@1>) — 10 msgs**\n\n**Personality and style.** Blames planets for his entries.\n\n"
              "**Voice.**\n- \"hi\" (said Nov 3)\n")
    own_line = inline.replace("style.** Blames", "style.**\nBlames")
    no_label = "**X (x, <@1>) — 10 msgs**\n\nBlames planets for his entries.\n\n**Voice.**\n- \"hi\" (said Nov 3)\n"
    bare = "Blames planets for his entries.\n\n**Voice.**\n- \"hi\" (said Nov 3)\n"
    for text in (inline, own_line, no_label, bare):
        out = PF.write_personality(text, LINES)
        assert "planets" not in out, text
        assert "**Personality and style.**\n- 10 messages" in out
        assert out.count("**Voice.**") == 1 and '- "hi" (said Nov 3)' in out


def test_lines_are_counts_with_no_adjectives():
    f = {"days": 30, "messages": 200, "channels": [("stonks-yapping", 190), ("crypto-yapping", 9), ("x", 1)],
         "when": ("in the afternoon session (noon to 4 PM ET)", 80),
         "trades": {"wins": 3, "losses": 1, "expired_no_exit": 2, "shown_up_no_exit": 4, "open": 5,
                    "opened": 9, "flat": 0},
         "traded": [("QQQ", 6), ("MU", 2)], "named": [("QQQ", 40), ("NVDA", 12)],
         "answers": [("BK", 30), ("Sam", 12)]}
    assert PF.lines(f) == [
        "- 200 messages in the last 30 days: 95% in #stonks-yapping, 4% in #crypto-yapping.",
        "- Posts most in the afternoon session (noon to 4 PM ET): 40% of messages.",
        "- Trade log, last 30 days: 3 winning closes, 1 losing close, 2 expired with no exit posted, "
        "4 shown at a gain on a screenshot, then expired with no exit posted, 5 still open.",
        "- Logged trades in: QQQ (6), MU (2).",
        "- Names most in chat: QQQ (40), NVDA (12).",
        "- Talks most with: BK (30), Sam (12).",
    ]
    assert PF.lines({"days": 30, "messages": 0}) == ["- No messages in the last 30 days."]
    assert PF.lines({"days": 30, "messages": 5, "trades": {
        "wins": 0, "losses": 0, "expired_no_exit": 0, "shown_up_no_exit": 0, "open": 0,
        "opened": 0, "flat": 0}})[-1] == "- No trades logged in the last 30 days."


def test_tickers_named_reads_cashtags_capitals_and_chart_commands():
    c = PF.tickers_named(["$nvda to the moon", "QQQ puts printing LOL", "fc mu 5", "ATH soon", "NVDA again"])
    assert c["NVDA"] == 2 and c["QQQ"] == 1 and c["MU"] == 1
    assert "LOL" not in c and "ATH" not in c


AUTHOR, OTHER = 961616, 961617


def test_facts_count_by_author_id():
    conn = db.get_connection()
    conn.execute("DELETE FROM chat_messages WHERE author_id IN (?, ?)", (AUTHOR, OTHER))
    cols = {r[1] for r in conn.execute("PRAGMA table_info(chat_messages)")}
    now = datetime.now(timezone.utc)

    def put(mid, author, content, parent=None, hours_ago=1, channel="💬-stonks-yapping-💬"):
        r = dict(discord_message_id=mid, channel_id=1, channel_name=channel, author_id=author,
                 author_username=f"u{author}", author_display=f"D{author}", content=content,
                 posted_at=(now - timedelta(hours=hours_ago)).isoformat(), reply_parent_id=parent)
        r = {k: v for k, v in r.items() if k in cols}
        conn.execute(f"INSERT INTO chat_messages ({','.join(r)}) VALUES ({','.join('?' * len(r))})",
                     list(r.values()))
    try:
        put(96161601, OTHER, "what are you in")
        for i in range(4):
            put(96161610 + i, AUTHOR, f"$NVDA calls {i}", parent=96161601)
        put(96161620, AUTHOR, "old one", hours_ago=24 * 40)
        conn.commit()
        f = PF.facts(AUTHOR)
        assert f["messages"] == 4 and f["channels"] == [("stonks-yapping", 4)]
        assert f["named"] == [("NVDA", 4)]
        assert f["answers"] == [(f"D{OTHER}", 4)]
    finally:
        conn.execute("DELETE FROM chat_messages WHERE author_id IN (?, ?)", (AUTHOR, OTHER))
        conn.commit()


def test_a_profile_starting_with_another_section_loses_nothing():
    text = "**Recent personal life.**\n- Dog trouble: \"my dog ate my homework\" (said Nov 3)\n"
    out = PF.write_personality(text, LINES)
    assert out.startswith("**Personality and style.**\n- 10 messages")
    assert "Dog trouble" in out and out.count("**Recent personal life.**") == 1
