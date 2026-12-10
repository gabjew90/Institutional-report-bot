"""The one-time correction of expiry-day closes stored from a stale price
read (analyst_log/expiry_outcome.corrections, owner 2026-12-09).

Until 2026-12-09 a bar read while its day was still running stayed under
that day's key for the life of the process, and the next morning's sweep
stored it as the expiry-day close. Measured on 12-10: 26 rows, 18 holding
the close of the day before and 8 a price from the middle of the session.
The bars below are invented apart from the S&P 500's two closes.
"""
import asyncio
import pathlib
import sqlite3
import sys
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import db  # noqa: E402
from analyst_log import expiry_outcome as X  # noqa: E402

BARS = {
    "^GSPC": [
        {"date": "2026-12-02", "open": 7380.0, "high": 7420.0, "low": 7370.0, "close": 7399.5},
        {"date": "2026-12-03", "open": 7400.0, "high": 7430.0, "low": 7390.0, "close": 7405.98},
        {"date": "2026-12-04", "open": 7400.0, "high": 7410.0, "low": 7280.0, "close": 7297.07},
    ],
    "ABCD": [
        {"date": "2026-12-03", "open": 99.0, "high": 101.0, "low": 98.0, "close": 100.0},
        {"date": "2026-12-04", "open": 100.0, "high": 106.0, "low": 99.5, "close": 105.0},
    ],
}


def _bars(sym):
    return BARS.get(sym, [])


def _row(i, ticker, strike, close, kind="call", day="2026-12-04"):
    return {"id": i, "ticker": ticker, "contract_type": kind, "strike": strike,
            "expiry": day, "expiry_close": close}


def test_a_close_that_is_the_day_befores_is_corrected():
    fixes, unread = X.corrections([_row(1, "SPX", 7490, 7405.98)], bars_for=_bars)
    assert fixes == {1: (7405.98, 7297.07)} and unread == 0


def test_a_small_unit_root_is_corrected_in_its_own_units():
    fixes, _ = X.corrections([_row(2, "XSP", 734, 740.598, kind="put")], bars_for=_bars)
    assert fixes == {2: (740.598, 729.707)}
    # the correction changes what the contract was worth
    assert X.state("put", 734, 740.598) == X.WORTHLESS and X.state("put", 734, 729.707) == X.IN_MONEY


def test_a_price_from_the_middle_of_the_session_is_corrected():
    fixes, _ = X.corrections([_row(3, "ABCD", 100, 102.3)], bars_for=_bars)
    assert fixes == {3: (102.3, 105.0)}


def test_a_right_close_is_left_alone():
    assert X.corrections([_row(4, "ABCD", 100, 105.0), _row(5, "SPX", 7300, 7297.0698)],
                         bars_for=_bars) == ({}, 0)


def test_a_difference_that_is_no_stale_read_is_left_alone():
    # outside the expiry day's range and not the day before's close: more
    # likely a price the feed restated after a split than a stale read
    assert X.corrections([_row(6, "ABCD", 50, 52.5)], bars_for=_bars) == ({}, 0)


def test_a_corrected_close_must_fit_the_band_around_the_strike():
    # the day before's close is stored, but the strike is nowhere near the
    # price: the first store would have refused it, so the recheck does too
    assert X.corrections([_row(7, "ABCD", 900, 100.0)], bars_for=_bars) == ({}, 0)


def test_a_symbol_with_no_bars_is_counted_as_unread():
    fixes, unread = X.corrections([_row(8, "ZZZZ", 10, 9.0), _row(9, "ZZZZ", 11, 9.0)], bars_for=_bars)
    assert fixes == {} and unread == 2


def test_morning_settled_roots_are_not_rechecked():
    assert X.corrections([_row(10, "VIX", 30, 16.0)], bars_for=_bars) == ({}, 0)


# ---- the two database helpers and the sweep step --------------------------

def _conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE analyst_trades (id INTEGER PRIMARY KEY, ticker TEXT, contract_type TEXT, "
              "strike REAL, expiry TEXT, expiry_close REAL)")
    c.executemany("INSERT INTO analyst_trades VALUES (?, ?, ?, ?, ?, ?)", [
        (1, "SPX", "call", 7490, "2026-12-04", 7405.98),
        (2, "ABCD", "call", 100, "2026-12-04", 105.0),
        (3, "ABCD", "call", 100, "2026-11-19", 100.0),     # before the window
        (4, "ABCD", "call", 100, "2026-12-04", None),      # nothing stored
    ])
    c.commit()
    return c


def test_the_reader_takes_stored_closes_inside_the_window():
    c = _conn()
    with patch("db.get_connection", return_value=c):
        rows = db.expiry_closes_stored(X.RECHECK_FROM, X.RECHECK_TO)
    assert [r["id"] for r in rows] == [1, 2]


def test_the_writer_changes_a_row_only_while_it_holds_the_stored_figure():
    c = _conn()
    with patch("db.get_connection", return_value=c):
        n = db.correct_expiry_closes({1: (7405.98, 7297.07), 2: (99.0, 1.0)})
    assert n == 1
    got = dict(c.execute("SELECT id, expiry_close FROM analyst_trades").fetchall())
    assert got[1] == 7297.07 and got[2] == 105.0


def test_the_sweep_step_corrects_once_and_marks_itself_done(tmp_path):
    from scheduler import jobs
    c = _conn()
    marker = tmp_path / "expiry-close-recheck-2026-12.done"
    with patch("db.get_connection", return_value=c), \
         patch("config.settings.db_path", str(tmp_path / "reports.db")), \
         patch("analyst_log.strike_check._offline", return_value=False), \
         patch("analyst_log.expiry_outcome._window_bars", side_effect=_bars):
        assert asyncio.run(jobs._recheck_expiry_closes()) == 1
        assert marker.exists()
        assert asyncio.run(jobs._recheck_expiry_closes()) is None      # done: no second read
    assert c.execute("SELECT expiry_close FROM analyst_trades WHERE id = 1").fetchone()[0] == 7297.07


def test_the_sweep_step_is_not_marked_done_while_a_symbol_cannot_be_read(tmp_path):
    from scheduler import jobs
    c = _conn()
    with patch("db.get_connection", return_value=c), \
         patch("config.settings.db_path", str(tmp_path / "reports.db")), \
         patch("analyst_log.strike_check._offline", return_value=False), \
         patch("analyst_log.expiry_outcome._window_bars", side_effect=lambda s: BARS.get(s) if s != "ABCD" else []):
        assert asyncio.run(jobs._recheck_expiry_closes()) == 1
    assert not (tmp_path / "expiry-close-recheck-2026-12.done").exists()
