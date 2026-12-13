"""The weekly purge of the trade log, and where its report goes.

Owner, 2026-12-13: "make sure the analyst log purge still works including
its message. Make the message go to test channel instead of stock channel."
The purge of that morning deleted 72 rows and posted its count to the
stocks room, because it shared a setting with the trade-logged posts. The
report now goes to the ops channel (test-channel) through ops_alert.
"""
import asyncio
import pathlib
import sys
from datetime import datetime, timedelta

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import db  # noqa: E402
from db_parts.analyst import PURGE_MIN_AGE_DAYS  # noqa: E402
from scheduler import jobs  # noqa: E402

AUTHOR = 940017


def _day(days_ago: int) -> str:
    return (datetime.utcnow() - timedelta(days=days_ago)).strftime("%Y-%m-%d")


def _insert(conn, n, ticker, posted_days_ago, expiry_days_ago, action="open", status="expired_unknown"):
    conn.execute(
        "INSERT INTO analyst_trades (discord_message_id, discord_attachment_id, author, author_id, posted_at, "
        "is_trade, ticker, contract_type, strike, expiry, action, inferred_status, tracking_mode) "
        "VALUES (?, ?, 't', ?, ?, 1, ?, 'call', 100.0, ?, ?, ?, 'member')",
        (940017000 + n, n, AUTHOR, _day(posted_days_ago) + "T15:00:00",
         ticker, _day(expiry_days_ago) if expiry_days_ago is not None else None, action, status))


def _fresh():
    conn = db.get_connection()
    conn.execute("DELETE FROM analyst_trades WHERE author_id = ?", (AUTHOR,))
    conn.commit()
    return conn


def _left(conn) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT ticker FROM analyst_trades WHERE author_id = ? ORDER BY ticker", (AUTHOR,))]


def _seed(conn):
    old = PURGE_MIN_AGE_DAYS + 15
    _insert(conn, 1, "GONE", old, 30)                         # old, long expired, no exit: deleted
    _insert(conn, 2, "GONE", old, 20, action="add")           # its add: deleted
    _insert(conn, 3, "YOUNG", PURGE_MIN_AGE_DAYS - 10, 30)    # the 30-day tally can still count it
    _insert(conn, 4, "RECENT", old, 10)                       # expired inside the retention window
    _insert(conn, 5, "CLOSED", old, 30, action="close", status=None)   # an exit was posted
    _insert(conn, 6, "OPEN", old, 30, status=None)            # not marked by the sweep
    _insert(conn, 7, "SHARES", old, None)                     # no expiry to count from
    conn.commit()


def test_the_purge_deletes_only_old_marked_rows_past_both_windows():
    conn = _fresh()
    try:
        _seed(conn)
        purged = db.purge_old_expired_analyst_trades(days_after_expiry=14)
        mine = [r for r in purged if r["ticker"] == "GONE"]
        assert len(mine) == 2 and {r["action"] for r in mine} == {"open", "add"}
        assert _left(conn) == ["CLOSED", "OPEN", "RECENT", "SHARES", "YOUNG"]
        # a second run finds nothing of these, and retention 0 turns it off
        assert not [r for r in db.purge_old_expired_analyst_trades(days_after_expiry=14) if r["ticker"] == "GONE"]
        assert db.purge_old_expired_analyst_trades(days_after_expiry=0) == []
    finally:
        _fresh()


def test_the_report_says_what_was_deleted_and_by_which_rule():
    purged = ([{"ticker": "NVDA"}] * 3 + [{"ticker": "SPY"}] * 2 + [{"ticker": None}]
              + [{"ticker": f"T{i:02d}"} for i in range(10)])
    text = jobs.purge_message(purged, 14)
    assert text.startswith("🧹 **Analyst log purge:** deleted 16 rows from the trade log.")
    assert f"posted more than {PURGE_MIN_AGE_DAYS} days ago" in text and "more than 14 days ago" in text
    assert "By ticker: NVDA×3, SPY×2, ?×1, T00×1" in text and text.endswith("and 3 more tickers.")
    assert "—" not in text and ";" not in text
    assert jobs.purge_message([{"ticker": "MU"}], 14).startswith("🧹 **Analyst log purge:** deleted 1 row from")


class _NoChannelBot:
    """A bot whose channels must not be touched: the report is an ops ping."""
    @property
    def guilds(self):
        raise AssertionError("the purge report looked for a channel by name")


def test_the_report_goes_to_the_ops_channel_and_only_when_rows_were_deleted(monkeypatch):
    from config import settings
    from discord_bot import ops_alert as oa
    sent = []

    async def fake(text, dedupe_key=""):
        sent.append((text, dedupe_key))
    monkeypatch.setattr(oa, "ops_alert", fake)
    monkeypatch.setattr(settings, "analyst_trade_retention_days", 14)
    # the trade-logged posts keep their own channel: the purge no longer reads it
    monkeypatch.setattr(settings, "analyst_test_announce_channel", "stocks-room")
    conn = _fresh()
    try:
        _seed(conn)
        asyncio.run(jobs._analyst_purge_job(bot=_NoChannelBot()))
        assert len(sent) == 1
        text, key = sent[0]
        assert "GONE×2" in text and key == f"analyst-purge-{datetime.utcnow():%Y-%m-%d}"
        assert "GONE" not in _left(conn)
        # nothing left to delete: no second report
        asyncio.run(jobs._analyst_purge_job(bot=_NoChannelBot()))
        assert len(sent) == 1
    finally:
        _fresh()


def test_the_ops_channel_is_the_test_channel_by_default_on_the_worker():
    # OPS_ALERT_CHANNEL_ID on the worker is test-channel's id (read 2026-12-13)
    import channel_config as cc
    assert cc.KNOWN[cc.TEST_CHANNEL_ID] == "test-channel"
