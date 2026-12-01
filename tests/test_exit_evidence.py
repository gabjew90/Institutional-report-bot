"""A screenshot read as an exit stands only when an exit is shown
(analyst_log/exit_evidence.py, audit run 15, 2026-12-01).

The captions and screens below follow the shapes found in the stored rows
from 10-17 to 11-30 (broker position screens counted as winning closes,
and the real exits the rule must keep), reworded: no member's message is
copied here.
"""
import json
import pathlib
import sys
from datetime import date

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import db  # noqa: E402
from analyst_log import exit_evidence as E  # noqa: E402
from analyst_log import positions as P  # noqa: E402
from analyst_log import tally as T  # noqa: E402

SHARES_SCREEN = ("TEXT:\nSymbol\nP/L Open\nTrade Price\nXYZ\n+1000\n0.0200\n31.00%\n\n"
                 "SUMMARY:\nThis is a brokerage position screen showing a holding of 1,000 shares")
RH_POSITION = ("TEXT:\n11:28\nQQQ $700 Call\n$1.20\nposition\nContracts\n+2\nCurrent price\n$1.20\n"
               "Average cost\n$1.00\nMarket value\n$240.00\nDate bought\n10/19")
RH_SHORT = ("TEXT:\nXYZ $100 Call\n$6.00\nYour position\nContracts\n-2\nAverage credit\n$5.00\n"
            "Date sold\n11/20")
STC = ("TEXT:\nNDXP 11/19/2026 26000.00 C\nNASDAQ 100 INDEX\nSell To Close 1 @ Limit $70.00, Day\n"
       "Filled\n$70.00")
RH_FILLED = ("TEXT:\nFilled order\nSell XYZ $700 Call 11/23\nType\nLimit sell\nPosition effect\nClose")
RH_HISTORY = "TEXT:\nSell XYZ $700 Call 11/11\n+$500.00\nNov 10, 2026"
CLOSED_CARD = "TEXT:\nXYZ $300 Put 11/13\nClosed on Nov 13, 2026\n-$100.00\n+$400.00"
EXECUTED = ("TEXT:\nSPXW Option order executed\nYour order to sell 1 contract of SPXW 7,000.00 Put "
            "11/10 executed.")


def _check(caption, screen, action="close"):
    return E.checked_action(action, from_image=True, caption=caption, ocr_text=screen)


def test_a_position_screen_with_no_exit_words_is_a_mark():
    # the shape behind "everyone has posted exits"
    assert _check("look at this one go", SHARES_SCREEN) == "mark"
    # "at the close" is the market's close, not a sale
    assert _check("it was up more at the close", SHARES_SCREEN) == "mark"
    assert _check("", RH_POSITION) == "mark"
    for caption in ("Holding these", "Do I hold", "need more tomorrow",
                    "forgot I took these", "maybe I should close these",
                    "hold, sell, or sell half?"):
        assert _check(caption, RH_POSITION) == "mark", caption
    # a short option's position screen says "Date sold"
    assert _check("", RH_SHORT) == "mark"
    assert _check("riding these", RH_POSITION, action="trim") == "mark"


def test_exit_words_keep_the_close():
    for caption in ("Sold", "Exitedddd", "I’m out, have fun", "🚀 out 🙏", "IM ALL THE WAY OUT",
                    "Out for the day", "bailing out on this one",
                    "Took 1/2", "2/3 off here", "Half off", "Cut half", "Took p",
                    "Taking the scalp", "Sl hit", "secure bags",
                    "we clip this", "Okay we’re done here", "Only 5 of these left",
                    "Already rolling", "1 runner here", "derisked heavy", "BING BONG",
                    "Papered again", "Took the L"):
        assert _check(caption, RH_POSITION) == "close", caption


def test_an_exit_on_the_screen_keeps_the_close():
    for screen in (STC, RH_FILLED, RH_HISTORY, CLOSED_CARD, EXECUTED):
        assert _check("Making progress", screen) == "close", screen


def test_what_the_rule_leaves_alone():
    # text posts: the words are the evidence
    assert E.checked_action("close", from_image=False, caption="", ocr_text=None) == "close"
    # no OCR yet: decided later by recheck_exits
    assert E.checked_action("close", from_image=True, caption="", ocr_text=None) == "close"
    assert _check("", SHARES_SCREEN, action="open") == "open"
    # the model's summary cannot turn a position screen into an exit
    assert _check("", "TEXT:\nNBIS\n-500\n$415.00\n\nSUMMARY:\nshows the position was sold") == "mark"


# ---- positions and the record ---------------------------------------------

def _row(i, posted, action, gain=None, price=None, expiry="2026-11-20", strike=600.0):
    return {"id": i, "posted_at": posted, "ticker": "QQQ", "contract_type": "call",
            "strike": strike, "expiry": expiry, "action": action, "gain_pct": gain,
            "price": price, "author_id": 7}


def test_a_mark_after_an_open_is_part_of_the_position():
    rows = [_row(1, "2026-11-17T15:00", "open", price=2.0),
            _row(2, "2026-11-18T15:00", "mark", gain=80.0)]
    (p,) = P.build(rows, date(2026, 11, 19))
    assert p["status"] == "open" and p["entry"]["id"] == 1 and not p["exits"]
    assert [m["id"] for m in p["marks"]] == [2]


def test_a_mark_with_no_open_starts_the_position():
    rows = [_row(1, "2026-11-18T15:00", "mark", gain=40.0, price=1.0)]
    (p,) = P.build(rows, date(2026, 11, 25))
    assert p["entry"]["id"] == 1 and p["status"] == "expired_no_exit"
    assert P.should_be_marked_expired(rows, date(2026, 11, 25)) == {1}


def test_a_mark_after_a_close_is_a_new_position():
    rows = [_row(1, "2026-11-16T15:00", "open", price=2.0),
            _row(2, "2026-11-17T15:00", "close", gain=50.0),
            _row(3, "2026-11-18T15:00", "mark", gain=10.0)]
    pos = P.build(rows, date(2026, 11, 19))
    assert [p["status"] for p in pos] == ["closed", "open"]


def test_shown_up_with_no_exit_is_its_own_count_in_no_rate():
    rows = [
        # a real winning close
        _row(1, "2026-11-10T15:00", "open", price=1.0, strike=600.0),
        _row(2, "2026-11-11T15:00", "close", gain=50.0, strike=600.0),
        # a position screen at +80%, then nothing: expired
        _row(3, "2026-11-12T15:00", "open", price=1.0, strike=610.0),
        _row(4, "2026-11-13T15:00", "mark", gain=80.0, strike=610.0),
        # an open with no screen and no exit: expired, as before
        _row(5, "2026-11-12T15:00", "open", price=1.0, strike=620.0),
        # a screen at a loss, then nothing: an ordinary expiry
        _row(6, "2026-11-13T15:00", "mark", gain=-40.0, strike=630.0),
    ]
    t = T.build(rows, since="2026-11-01T00:00:00", today=date(2026, 11, 25))
    assert (t["wins"], t["losses"], t["expired_no_exit"], t["shown_up_no_exit"]) == (1, 0, 2, 1)
    assert t["win_rate_pct"] == round(100 / 3, 1)
    assert t["shown_up_trades"][0]["last_shown_gain_pct"] == 80.0


# ---- the write path and the re-check ---------------------------------------

AUTHOR = 951515


def _clean(conn):
    conn.execute("DELETE FROM analyst_trades WHERE author_id = ?", (AUTHOR,))
    conn.execute("DELETE FROM chat_messages WHERE author_id = ?", (AUTHOR,))
    conn.commit()


def _chat(conn, mid, ocr, status="success"):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(chat_messages)")}
    r = dict(discord_message_id=mid, channel_id=1, channel_name="t", author_id=AUTHOR,
             author_username="t", author_display="t", content="", posted_at="2026-11-30T15:00:00+00:00",
             has_attachments=1, image_ocr_text=ocr, image_ocr_status=status)
    r = {k: v for k, v in r.items() if k in cols}
    conn.execute(f"INSERT INTO chat_messages ({','.join(r)}) VALUES ({','.join('?' * len(r))})",
                 list(r.values()))
    conn.commit()


def _record(mid, caption, action="close"):
    return db.record_analyst_trade(
        discord_message_id=mid, discord_attachment_id=mid + 1, author="t", author_id=AUTHOR,
        posted_at="2026-11-30T15:00:00+00:00", image_url="https://x/y.png", caption=caption,
        is_trade=True, gemini_json={"screenshot_type": "notification_card"}, ticker="XYZ",
        contract_type="stock", action=action, gain_pct=31.69, tracking_mode="member")


def test_the_writer_stores_a_position_screen_as_a_mark():
    conn = db.get_connection()
    _clean(conn)
    try:
        _chat(conn, 95151501, SHARES_SCREEN)
        assert _record(95151501, "look at this one go") == "mark"
        _chat(conn, 95151503, STC)
        assert _record(95151503, "Making progress") == "close"
        row = conn.execute("SELECT action, gemini_json FROM analyst_trades WHERE discord_message_id = ?",
                           (95151501,)).fetchone()
        g = json.loads(row[1])
        assert row[0] == "mark" and g["action_read"] == "close" and g["exit_check"] == E.MARK_NOTE
    finally:
        _clean(conn)


def test_a_row_written_before_its_ocr_is_decided_when_the_ocr_lands():
    conn = db.get_connection()
    _clean(conn)
    try:
        _chat(conn, 95151505, None, status=None)
        assert _record(95151505, "") == "close"
        db.set_chat_image_ocr(95151505, ocr_text=RH_POSITION, status="success")
        assert conn.execute("SELECT action FROM analyst_trades WHERE discord_message_id = ?",
                            (95151505,)).fetchone()[0] == "mark"
        # the sweep's pass over everything changes nothing more
        assert db.recheck_exits() >= 0
        assert conn.execute("SELECT action FROM analyst_trades WHERE discord_message_id = ?",
                            (95151505,)).fetchone()[0] == "mark"
    finally:
        _clean(conn)


def test_a_strikeless_mark_takes_the_open_contract():
    conn = db.get_connection()
    _clean(conn)
    try:
        db.record_analyst_trade(
            discord_message_id=95151507, discord_attachment_id=0, author="t", author_id=AUTHOR,
            posted_at="2026-11-29T15:00:00+00:00", image_url=None, caption="bought XYZ 50c",
            is_trade=True, gemini_json={}, ticker="XYZ", contract_type="call", strike=50.0,
            expiry="2026-12-18", action="open", price=1.0, tracking_mode="member")
        _chat(conn, 95151509, RH_POSITION)
        stored = db.record_analyst_trade(
            discord_message_id=95151509, discord_attachment_id=95151510, author="t", author_id=AUTHOR,
            posted_at="2026-11-30T15:00:00+00:00", image_url="https://x/y.png", caption="",
            is_trade=True, gemini_json={}, ticker="XYZ", contract_type="call", action="close",
            gain_pct=40.0, tracking_mode="member")
        assert stored == "mark"
        row = conn.execute("SELECT strike, expiry FROM analyst_trades WHERE discord_message_id = ?",
                           (95151509,)).fetchone()
        assert tuple(row) == (50.0, "2026-12-18")
    finally:
        _clean(conn)
