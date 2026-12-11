"""Returns after dated events, computed in code (2026-10-26 audit A19)."""
import asyncio
from datetime import date, timedelta

from discord_bot import ask_tools as T
from report import market_data as md


def _hist(n=40, start=date(2026, 8, 3)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append({"date": d.isoformat(), "close": 100.0 + len(out)})
        d += timedelta(days=1)
    return out


def test_base_is_the_close_before_the_date():
    r = T.returns_after(_hist(), "2026-08-06")
    assert r["base_date"] == "2026-08-05" and r["base_close"] == 102.0
    assert r["1_week"] == {"date": "2026-08-12", "close": 107.0, "return_pct": 4.9}
    assert r["1_month"]["date"] == "2026-09-03"


def test_a_horizon_not_reached_says_so():
    r = T.returns_after(_hist(10), "2026-08-12")
    assert r["1_month"].startswith("not yet")


def test_executor_returns_event_returns(monkeypatch):
    monkeypatch.setattr(md, "fetch_price_history", lambda *a: _hist())
    out = asyncio.run(T._execute_price_history({"symbol": "SPCX", "event_dates": ["2026-08-06", "junk"]}))
    assert [r["date"] for r in out["returns_after_dates"]] == ["2026-08-06"]
    assert "points" not in out


def test_after_close_event_bases_on_that_days_close():
    """Code review 2026-10-26: an after-close report is measured from its own day."""
    r = T.returns_after(_hist(), "2026-08-06", after_close=True)
    assert r["base_date"] == "2026-08-06" and r["1_day"]["date"] == "2026-08-07"


# ------------------------------------------- each bar's change, computed
# 2026-12-11: the model had been handed bare bars and worked a day's change
# out itself (Dec 3 given as +0.67%, its close against its own open).

def _daily(rows):
    return [{"date": d, "open": o, "high": max(o, c) + 5.0001, "low": min(o, c) - 5.0001, "close": c,
             "volume": 100} for d, o, c in rows]


SPX_DEC = _daily([("2026-11-30", 7300.0, 7344.7302), ("2026-12-01", 7368.47, 7404.2002),
                  ("2026-12-02", 7390.68, 7401.2598), ("2026-12-03", 7356.76, 7405.9800),
                  ("2026-12-04", 7351.69, 7297.0698)])


def test_each_bar_carries_its_change_and_the_stretch_is_summed_up():
    points, window = T.bars_with_changes(SPX_DEC, "2026-12-02", "1d")
    assert [p["date"] for p in points] == ["2026-12-02", "2026-12-03", "2026-12-04"]
    assert points[1] == {"date": "2026-12-03", "weekday": "Thu", "open": 7356.76, "high": 7410.98,
                         "low": 7351.76, "close": 7405.98, "volume": 100, "change_pct": 0.06}
    assert [p["change_pct"] for p in points] == [-0.04, 0.06, -1.47]
    # the base is the last close on or before the start, and the counts are the bars after it
    assert window == {"base_date": "2026-12-02", "base_close": 7401.26, "last_date": "2026-12-04",
                      "last_close": 7297.07, "change_pct": -1.41, "high": 7410.98, "high_date": "2026-12-03",
                      "low": 7292.07, "low_date": "2026-12-04", "bars": 2, "bars_up": 1, "bars_down": 1}
    # the start day's own close is the base when it had a session
    _, w = T.bars_with_changes(SPX_DEC, "2026-12-01", "1d")
    assert (w["base_date"], w["bars"]) == ("2026-12-01", 3)
    # weekly bars carry no weekday, and the first bar of a history has no change
    weekly, _ = T.bars_with_changes(SPX_DEC, "2026-11-01", "1wk")
    assert "weekday" not in weekly[0] and "change_pct" not in weekly[0] and "change_pct" in weekly[1]
    # a weekly bar is dated by its Monday: the week that holds the start is
    # kept, and the base is the week before it
    weeks = [{"date": d, "close": c} for d, c in (("2026-11-16", 6910.39), ("2026-11-23", 7297.49),
                                                    ("2026-11-30", 7297.07), ("2026-12-07", 7099.79))]
    pts, w = T.bars_with_changes(weeks, "2026-12-02", "1wk")
    assert [p["date"] for p in pts] == ["2026-11-30", "2026-12-07"]
    assert (w["base_date"], w["base_close"], w["bars"], w["change_pct"]) == ("2026-11-23", 7297.49, 2, -2.71)
    months = [{"date": d, "close": c} for d, c in (("2026-10-01", 7580.07), ("2026-11-01", 7344.73),
                                                     ("2026-12-01", 7099.79))]
    pts, w = T.bars_with_changes(months, "2026-11-15", "1mo")
    assert [p["date"] for p in pts] == ["2026-11-01", "2026-12-01"] and w["base_date"] == "2026-10-01"
    assert T.bars_with_changes(SPX_DEC, "2027-01-01", "1d") == ([], None)
    assert T._px(0.00001234567) == 0.000012 and T._px(None) is None


def test_the_tool_fetches_a_lead_and_returns_only_the_bars_asked_for(monkeypatch):
    from report import market_data
    seen = []

    def fake(symbol, start, end=None, interval="1d", adjust=True):
        seen.append((symbol, start, end, interval, adjust))
        return SPX_DEC

    monkeypatch.setattr(market_data, "fetch_price_history", fake)
    out = asyncio.run(T._execute_price_history({"symbol": "SPX", "start": "2026-12-02", "end": "2026-12-05"}))
    assert seen == [("^GSPC", "2026-11-22", "2026-12-05", "1d", False)]
    assert out["status"] == "ok" and out["count"] == 3 and out["points"][0]["date"] == "2026-12-02"
    assert out["window"]["change_pct"] == -1.41 and "last_bar_in_progress" not in out
    # nothing from the start on: no series, not the lead's bars
    out = asyncio.run(T._execute_price_history({"symbol": "SPX", "start": "2026-12-20"}))
    assert out["status"] == "no_data"
    # an all-time-high or an event question keeps its own fetch
    asyncio.run(T._execute_price_history({"symbol": "SPX", "all_time_high": True}))
    assert seen[-1][1] == "1970-01-01"


def test_a_long_history_keeps_its_newest_bars_and_fits_the_loops_limit(monkeypatch):
    """The /ask loop cuts a tool result at 30,000 characters from the end,
    and bars are oldest first: a long history reached the model without its
    newest bars (10 of the 50 logged price-history calls, 09-01 to 12-11)."""
    from datetime import date, timedelta
    from discord_bot import bot
    from report import market_data
    d, bars, px = date(2024, 1, 1), [], 7000.0
    while len(bars) < 700:
        if d.weekday() < 5:
            bars.append({"date": d.isoformat(), "open": px, "high": px + 31.4159, "low": px - 27.1828,
                         "close": px + 3.3333, "volume": 5473540000})
            px += 1.2345
        d += timedelta(days=1)
    monkeypatch.setattr(market_data, "fetch_price_history", lambda *a: bars)
    out = asyncio.run(T._execute_price_history({"symbol": "SPX", "start": "2024-01-01", "end": "2027-01-01"}))
    assert len(str(out)) <= bot._TOOL_RESULT_CHAR_CAP
    assert T._POINTS_CHAR_BUDGET <= bot._TOOL_RESULT_CHAR_CAP - 2_500
    assert out["points"][-1]["date"] == bars[-1]["date"] and out["count"] == len(out["points"]) < 400
    assert out["points_left_out"].startswith(f"the {400 - out['count'] + 300} oldest bars, before ")
    # the stretch as a whole is still the whole stretch, and it is read before the bars
    assert out["window"]["base_date"] == "2024-01-01" and out["window"]["bars"] == 699
    assert list(out)[-1] == "points"
    assert T.newest_that_fit([{"date": "x" * 50_000}]) == [{"date": "x" * 50_000}]      # never nothing
    short = asyncio.run(T._execute_price_history({"symbol": "SPX", "start": "2026-08-01", "end": "2027-01-01"}))
    assert "points_left_out" not in short
