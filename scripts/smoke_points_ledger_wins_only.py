"""Smoke test for the trader rank's receipt points.

Since 2026-12-01 the points are the trade record's wins (db.trade_tally):
a close with a gain above 0, +2 when posted in the last 7 days and +1 when
older. A winning trim, a close with no gain logged, a screenshot of a
position still held (a mark), a loss and an open position score nothing.
"""

import sqlite3
import sys
from datetime import datetime, timedelta
from unittest.mock import patch

import db

_NOW = datetime.utcnow()


def _ago(days: float) -> str:
    return (_NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")


def _ok(msg):
    print(f"PASS {msg}")


def _conn_with_trade_history(events: list[tuple]):
    """events = list of (posted_at, action, ticker, gain_pct, channel)"""
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    db._init_schema(c)
    db._migrate_drop_unique_constraints(c)
    db._migrate_add_extraction_source(c)
    for i, (posted_at, action, ticker, gain_pct, channel) in enumerate(events, 1):
        c.execute(
            "INSERT INTO chat_messages (discord_message_id, channel_id, "
            "channel_name, author_id, author_username, posted_at, content) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (1000 + i, 1, channel, 100, "u", posted_at, "x"),
        )
        c.execute(
            "INSERT INTO analyst_trades (discord_message_id, "
            "discord_attachment_id, author, author_id, posted_at, "
            "ticker, contract_type, strike, expiry, action, gain_pct, is_trade, "
            "tracking_mode, extraction_source) "
            "VALUES (?, ?, 'u', 100, ?, ?, 'call', 100, ?, ?, ?, 1, 'member', 'image')",
            (1000 + i, i, posted_at, ticker, (_NOW + timedelta(days=30)).date().isoformat(),
             action, gain_pct),
        )
    c.commit()
    return c


def _points(events, days=21):
    c = _conn_with_trade_history(events)
    with patch("db.get_connection", return_value=c):
        return db.compute_member_points(100, days=days)


CH = "member-alerts"


def test_default_window_is_21_days():
    with patch("db.get_connection", return_value=_conn_with_trade_history([])):
        result = db.compute_member_points(100)
    assert result["window_days"] == 21, result
    _ok("default window is 21 days")


def test_recency_banding():
    r = _points([(_ago(12), "open", "MRVL", None, CH), (_ago(10), "close", "MRVL", 58.0, CH)])
    assert r["wins_older"] == 1 and r["wins_recent"] == 0 and r["points"] == 1, r
    r = _points([(_ago(3), "open", "NVDA", None, CH), (_ago(2), "close", "NVDA", 25.0, CH),
                 (_ago(16), "open", "CSCO", None, CH), (_ago(15), "close", "CSCO", 60.0, CH)])
    assert r["wins_recent"] == 1 and r["wins_older"] == 1 and r["points"] == 3, r
    _ok("a winning exit scores 2 in the last 7 days, 1 when older")


def test_only_winning_exits_score():
    cases = {
        "winning trim": [(_ago(3), "open", "A", None, CH), (_ago(2), "trim", "A", 40.0, CH)],
        "close with no gain": [(_ago(2), "close", "B", None, "gain-loss-porn")],
        "screenshot of a position held": [(_ago(3), "open", "C", None, CH), (_ago(2), "mark", "C", 300.0, CH)],
        "losing close": [(_ago(3), "open", "D", None, CH), (_ago(2), "close", "D", -30.0, CH)],
        "open position": [(_ago(2), "open", "E", None, CH)],
    }
    for name, events in cases.items():
        r = _points(events)
        assert r["points"] == 0, (name, r)
    r = _points(cases["losing close"])
    assert r["losses"] == 1, r
    r = _points(cases["open position"])
    assert r["open"] == 1, r
    _ok("trims, gainless closes, marks, losses and open positions score 0")


def test_points_match_the_record():
    events = [(_ago(3), "open", "N", None, CH), (_ago(2), "close", "N", 25.0, CH),
              (_ago(3), "open", "M", None, CH), (_ago(2), "mark", "M", 120.0, CH)]
    c = _conn_with_trade_history(events)
    with patch("db.get_connection", return_value=c):
        r = db.compute_member_points(100)
        t = db.trade_tally(author_ids=[100], days=21)
    assert r["wins"] == t["wins"] == 1 and r["points"] == 2, (r, t)
    _ok("the rank's wins are the record's wins")


if __name__ == "__main__":
    print("=== receipt points smoke ===")
    test_default_window_is_21_days()
    test_recency_banding()
    test_only_winning_exits_score()
    test_points_match_the_record()
    print("\nALL POINTS-LEDGER SMOKE TESTS PASS")
