"""analyst_log.strike_check: a strike the underlying cannot have is not a
trade (2026-10-05 audit: QQQ 165c with QQQ near 750, SPX 370c, NDX 7685c,
SOXL 1.0c in the ledger)."""
from unittest.mock import patch

from analyst_log import strike_check as SC

PRICES = {"QQQ": 750.0, "SOXL": 160.0, "SPX": 7700.0, "NDX": 27000.0, "RUT": 2500.0,
          "XSP": 770.0, "SPY": 770.0}


def _x(ticker, strike, ctype="call"):
    return {"is_trade_screenshot": True, "ticker": ticker, "strike": strike,
            "contract_type": ctype, "action": "open", "notes": "member batch"}


def _apply(x, prices=PRICES):
    with patch.object(SC, "price_on", side_effect=lambda t, d: prices.get(t)):
        return SC.apply(x, "2026-10-05T18:14:22+00:00")


def test_an_impossible_strike_is_not_a_trade():
    out = _apply(_x("QQQ", 165))
    assert out["is_trade_screenshot"] is False
    assert "165" in out["what_it_appears_to_be"]
    assert _apply(_x("SOXL", 1.0))["is_trade_screenshot"] is False


def test_a_possible_strike_is_kept():
    assert _apply(_x("SOXL", 165))["is_trade_screenshot"] is True
    assert _apply(_x("QQQ", 752, "put"))["is_trade_screenshot"] is True
    # far out-of-the-money lottos stay inside the band
    assert _apply(_x("QQQ", 1000))["is_trade_screenshot"] is True


def test_an_index_strike_moves_to_the_index_it_fits():
    out = _apply(_x("NDX", 7685))
    assert out["is_trade_screenshot"] is True and out["ticker"] == "SPX"
    assert "moved from NDX" in out["notes"]
    # 370 fits no index: rejected, not moved
    assert _apply(_x("SPX", 370))["is_trade_screenshot"] is False
    # 1800 is inside RUT's wide band but nowhere near its level (the
    # 30-day replay moved "10/2 1800c", most likely SNDK, to RUT)
    assert _apply(_x("SPX", 1800))["is_trade_screenshot"] is False
    # the move band's edges: 9% from SPX moves, 20% does not
    assert _apply(_x("NDX", 7000))["ticker"] == "SPX"
    assert _apply(_x("NDX", 6100))["is_trade_screenshot"] is False


def test_an_index_level_strike_under_an_etf_moves_too():
    out = _apply(_x("SPY", 7685))
    assert out["is_trade_screenshot"] is True and out["ticker"] == "SPX"
    # BK's QQQ 165 fits no index and is still rejected
    assert _apply(_x("QQQ", 165))["is_trade_screenshot"] is False


def test_crypto_and_futures_roots_are_never_priced_from_yahoo():
    """Yahoo's BTC is a trust near $50 and ES is Eversource."""
    with patch.dict("os.environ", {"STRIKE_CHECK_OFFLINE": "0"}), \
         patch("report.market_data.fetch_price_history", side_effect=AssertionError("priced")):
        assert SC.price_on("BTC", "2026-10-05") is None
        assert SC.price_on("ES", "2026-10-05") is None


def test_a_failed_lookup_is_retried_after_a_while():
    calls = []

    def fake(sym, start, end):
        calls.append(sym)
        return None

    SC._cache.clear()
    with patch.dict("os.environ", {"STRIKE_CHECK_OFFLINE": "0"}), \
         patch("report.market_data.fetch_price_history", side_effect=fake):
        assert SC.price_on("QQQ", "2026-10-05") is None
        assert SC.price_on("QQQ", "2026-10-05") is None
        assert len(calls) == 1, "a miss is cached briefly"
        # Stamped older than the miss lifetime on THIS clock: a monotonic
        # clock starts near zero on a fresh machine, so a literal 0.0 was
        # "old" on a laptop and recent on the GitHub runner (2026-11-23).
        import time
        SC._cache[("QQQ", "2026-10-05")] = (None, time.monotonic() - SC._MISS_TTL_S - 1, True)
        assert SC.price_on("QQQ", "2026-10-05") is None
        assert len(calls) == 2, "and retried once it is old"
    SC._cache.clear()


def test_an_unknown_price_keeps_the_trade():
    assert _apply(_x("QQQ", 165), prices={})["is_trade_screenshot"] is True


def test_stock_and_non_trades_are_untouched():
    stock = {"is_trade_screenshot": True, "ticker": "ARM", "strike": None,
             "contract_type": "stock", "action": "open"}
    assert _apply(dict(stock)) == stock
    junk = {"is_trade_screenshot": False}
    assert _apply(dict(junk)) == junk


def test_offline_mode_never_prices():
    with patch.dict("os.environ", {"STRIKE_CHECK_OFFLINE": "1"}):
        assert SC.price_on("QQQ", "2026-10-05") is None


def test_xsp_is_a_tenth_of_spx():
    with patch("report.market_data.fetch_price_history",
               return_value=[{"date": "2026-10-05", "close": 7700.0}]), \
         patch.dict("os.environ", {"STRIKE_CHECK_OFFLINE": "0"}):
        SC._cache.clear()
        assert SC.price_on("XSP", "2026-10-05") == 770.0
        assert SC.price_on("SPXW", "2026-10-05") == 7700.0
    SC._cache.clear()


# ---- VIX and RUTW (2026-12-09): Yahoo lists nothing under a root's own
# name, so 17 rows in the log were never checked and 5 expiries with no
# exit posted never got a close.

BARS = {"^RUT": [{"date": "2026-11-11", "open": 2790.0, "close": 2801.5},
                 {"date": "2026-11-12", "open": 2805.0, "close": 2822.25}],
        "^VIX": [{"date": "2026-12-22", "open": 18.9, "close": 19.4},
                 {"date": "2026-12-23", "open": 20.1, "close": 23.7}],
        "^DJI": [{"date": "2026-12-08", "open": 50448.94, "close": 50738.8}]}


def _feed(sym, start, end):
    return [b for b in BARS.get(sym, []) if start <= b["date"] < end]


def test_every_root_the_trade_gate_accepts_is_priced_or_named_unpriced():
    from analyst_log import trade_gate as TG
    # the two funds are listed, so Yahoo prices them under their own symbol
    loose = TG._OPTION_ROOTS - set(SC._INDEX) - SC._UNPRICED - {"IBIT", "ETHA"}
    assert not loose, f"accepted by the gate and never priced: {sorted(loose)}"
    assert all(sym.startswith("^") for sym, _ in SC._INDEX.values())


def test_the_weekly_and_small_roots_read_their_index():
    with patch("report.market_data.fetch_price_history", side_effect=_feed), \
         patch.dict("os.environ", {"STRIKE_CHECK_OFFLINE": "0"}):
        SC._cache.clear()
        assert SC.price_on("RUTW", "2026-11-12") == 2822.25
        assert SC.price_on("RUT", "2026-11-12") == 2822.25
        assert round(SC.price_on("MRUT", "2026-11-12"), 3) == 282.225
        assert SC.price_on("VIX", "2026-12-23") == 23.7 and SC.price_on("VIXW", "2026-12-23") == 23.7
        assert round(SC.price_on("DJX", "2026-12-08"), 3) == 507.388
        # the open of exactly that day, and nothing for a day with no bar
        assert SC.open_on("VIX", "2026-12-23") == 20.1
        assert SC.open_on("VIX", "2026-12-24") is None, "the 23rd's bar is not the 24th's open"
    SC._cache.clear()


def test_a_weekly_russell_strike_is_checked_and_moved_like_the_monthly():
    prices = {**PRICES, "RUTW": 2500.0}
    assert _apply(_x("RUTW", 2800), prices)["is_trade_screenshot"] is True
    assert _apply(_x("RUTW", 28), prices)["is_trade_screenshot"] is False
    out = _apply(_x("RUTW", 7685), prices)
    assert out["is_trade_screenshot"] is True and out["ticker"] == "SPX"


def test_the_volatility_index_has_its_own_band_and_is_never_moved():
    prices = {**PRICES, "VIX": 16.0}
    # far above the index: real contracts the ordinary band would reject
    for strike in (21, 30, 50, 60, 100):
        assert _apply(_x("VIX", strike), prices)["is_trade_screenshot"] is True, strike
    assert _apply(_x("VIX", 12, "put"), prices)["is_trade_screenshot"] is True
    # an index level under VIX is a misread, and it is rejected, not moved
    out = _apply(_x("VIX", 7685), prices)
    assert out["is_trade_screenshot"] is False and out["ticker"] == "VIX"
    assert _apply(_x("VIX", 2500), prices)["is_trade_screenshot"] is False


def test_a_weekly_russell_expiry_gets_its_close():
    from analyst_log import expiry_outcome as X
    rows = [{"id": 1, "ticker": "RUTW", "contract_type": "call", "strike": 2815.0, "expiry": "2026-11-12"},
            {"id": 2, "ticker": "RUTW", "contract_type": "call", "strike": 2840.0, "expiry": "2026-11-12"}]
    with patch("report.market_data.fetch_price_history", side_effect=_feed), \
         patch.dict("os.environ", {"STRIKE_CHECK_OFFLINE": "0"}):
        SC._cache.clear()
        closes = X.closes_for(rows)
    SC._cache.clear()
    assert closes == {1: 2822.25, 2: 2822.25}
    assert X.state("call", 2815.0, closes[1]) == X.IN_MONEY
    assert X.state("call", 2840.0, closes[2]) == X.WORTHLESS


def test_a_volatility_expiry_is_judged_on_the_morning_open_with_room_to_spare():
    from analyst_log import expiry_outcome as X

    def row(i, strike, expiry, kind="call", ticker="VIX"):
        return {"id": i, "ticker": ticker, "contract_type": kind, "strike": strike, "expiry": expiry}

    rows = [row(1, 30.0, "2026-12-23"),             # far above the open: worthless
            row(2, 21.0, "2026-12-23"),             # 4% from the open: the settlement could fall either side
            row(3, 15.0, "2026-12-23", "put"),      # far below: worthless
            row(4, 16.0, "2026-12-23", ticker="VIXW"),   # far in the money
            row(5, 30.0, "2026-11-23"),             # a Monday: not a real expiry of this index
            row(6, 30.0, "2026-12-30")]             # a Wednesday with no bar yet
    with patch("report.market_data.fetch_price_history", side_effect=_feed), \
         patch.dict("os.environ", {"STRIKE_CHECK_OFFLINE": "0"}):
        SC._cache.clear()
        closes = X.closes_for(rows)
    SC._cache.clear()
    # the open (20.1), never the close (23.7), which printed after settlement
    assert closes == {1: 20.1, 3: 20.1, 4: 20.1}
    assert X.state("call", 30.0, closes[1]) == X.WORTHLESS
    assert X.state("put", 15.0, closes[3]) == X.WORTHLESS
    assert X.state("call", 16.0, closes[4]) == X.IN_MONEY


def test_a_bar_read_while_its_day_is_running_is_not_kept():
    """A strike check before the open on 12-04 read the close of 12-03 and
    kept it under 12-04. The next day's sweep stored it as the expiry-day
    close: SPX 7,405.98 where 12-04 closed at 7,297.07."""
    import time
    feed = {"bars": [{"date": "2026-12-03", "open": 7390.0, "close": 7405.98}]}
    calls = []

    def fake(sym, start, end):
        calls.append(sym)
        return list(feed["bars"])

    key = ("^GSPC", "2026-12-04")
    with patch.dict("os.environ", {"STRIKE_CHECK_OFFLINE": "0"}), \
         patch("report.market_data.fetch_price_history", side_effect=fake):
        SC._cache.clear()
        with patch.object(SC, "_ny_today", return_value="2026-12-04"):
            assert SC.price_on("SPXW", "2026-12-04") == 7405.98     # before the open
            assert SC.price_on("SPXW", "2026-12-04") == 7405.98 and len(calls) == 1, "kept a few minutes"
        feed["bars"].append({"date": "2026-12-04", "open": 7380.0, "close": 7297.07})
        with patch.object(SC, "_ny_today", return_value="2026-12-05"):
            bar, _, final = SC._cache[key]
            assert final is False
            SC._cache[key] = (bar, time.monotonic() - SC._MISS_TTL_S - 1, final)
            assert SC.price_on("SPXW", "2026-12-04") == 7297.07     # the sweep, a day later
            assert SC._cache[key][2] is True
            SC._cache[key] = (SC._cache[key][0], time.monotonic() - SC._MISS_TTL_S - 1, True)
            assert SC.price_on("SPXW", "2026-12-04") == 7297.07 and len(calls) == 2, "a finished day is kept"
    SC._cache.clear()
