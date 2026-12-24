"""A fund's move on its ex-dividend day counts the payout (2026-12-23).

The 2026-12-22 pulse said $UUP fell 2.62% on Monday 12-21. That was its
ex-dividend date ($0.7132 a share): the price drop was the distribution,
and counting it the fund was down about 0.3%.
"""
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from report import market_data as M

ET = ZoneInfo("America/New_York")
# last trade 12-21 at 4:00 PM ET
MON_CLOSE = int(datetime(2026, 12, 21, 16, 0, tzinfo=ET).timestamp())


def _uup():
    return {"price": 29.69, "prev_close": 30.49, "change_pct": -2.62, "as_of": MON_CLOSE}


def test_ex_dividend_day_carries_the_move_with_the_payout():
    q = _uup()
    with patch.object(M, "recent_distributions", return_value={"2026-12-21": 0.7132}):
        M.mark_distribution("UUP", q)
    assert q["distribution"] == 0.7132 and q["ex_dividend_date"] == "2026-12-21"
    assert q["change_with_distribution_pct"] == -0.28
    assert q["change_pct"] == -2.62  # the price change itself is left as it was


def test_a_distribution_on_another_day_changes_nothing():
    q = _uup()
    with patch.object(M, "recent_distributions", return_value={"2026-12-18": 0.7132}):
        M.mark_distribution("UUP", q)
    assert "distribution" not in q


def test_no_dividend_record_or_no_trade_time_changes_nothing():
    q = _uup()
    with patch.object(M, "recent_distributions", return_value={}):
        M.mark_distribution("UUP", q)
    assert "distribution" not in q
    q = _uup()
    q["as_of"] = None
    with patch.object(M, "recent_distributions", side_effect=AssertionError("not asked")):
        M.mark_distribution("UUP", q)
    assert "distribution" not in q


def test_snapshot_line_names_the_distribution_and_the_net_move():
    q = _uup()
    q.update(distribution=0.7132, ex_dividend_date="2026-12-21", change_with_distribution_pct=-0.28)
    with patch.object(M, "_fetch_crypto", return_value={}), \
         patch.object(M, "_fetch_traditional_markets", return_value={"UUP": q, "SPY": {"price": 700.0, "change_pct": 0.1}}), \
         patch.object(M, "_fetch_treasury_yields", return_value={}):
        snap = M.fetch_market_snapshot()
    uup = next(l for l in snap.splitlines() if "$UUP" in l)
    assert "-2.62%" in uup and "$0.7132" in uup and "-0.28%" in uup and "EX-DIVIDEND" in uup
    spy = next(l for l in snap.splitlines() if "$SPY" in l)
    assert "EX-DIVIDEND" not in spy


def test_traditional_markets_marks_each_quote():
    with patch.object(M, "_fetch_finnhub_quote", side_effect=lambda t: _uup() if t == "UUP" else None), \
         patch.object(M, "recent_distributions", return_value={"2026-12-21": 0.7132}), \
         patch("time.sleep"):
        out = M._fetch_traditional_markets()
    assert list(out) == ["UUP"] and out["UUP"]["change_with_distribution_pct"] == -0.28


def test_dividend_lookup_failure_is_empty_and_not_cached():
    M._DIV_CACHE.clear()
    with patch("yfinance.Ticker", side_effect=RuntimeError("blocked")):
        assert M.recent_distributions("UUP") == {}
    assert "UUP" not in M._DIV_CACHE
