"""Price statistics computed in code (2026-11-21): the parse, the
arithmetic and the posted lines."""
import asyncio
from datetime import date, timedelta

import pytest

from discord_bot import answer_block as A
from discord_bot import ask_router as R
from discord_bot import price_stats as P

TODAY = date(2026, 11, 21)


def _bars(n=300, start=date(2025, 9, 1), px=100.0, step=1.0):
    """Weekday bars, the close rising by `step` a session."""
    d, out = start, []
    while len(out) < n:
        if d.weekday() < 5:
            out.append({"date": d.isoformat(), "open": px, "high": px + 0.5, "low": px - 0.5, "close": px})
            px += step
        d += timedelta(days=1)
    return out


# ------------------------------------------------------------------ parse

@pytest.mark.parametrize("q, tickers, want", [
    ("200 day moving on btc is what", ["BTC"],
     {"symbol": "BTC", "series": "BTC-USD", "name": "Bitcoin", "kind": "average", "n": 200, "unit": "day",
      "ema": False}),
    ("where is nvda vs its 50dma", ["NVDA"],
     {"symbol": "NVDA", "kind": "average", "n": 50, "unit": "day"}),
    ("what's the 200 week moving average on bitcoin", [],
     {"symbol": "BTC", "series": "BTC-USD", "kind": "average", "n": 200, "unit": "week"}),
    ("what is the 9 ema on QQQ", ["QQQ"], {"kind": "average", "n": 9, "ema": True}),
    ("GOOGL 200ma", ["GOOGL"], {"kind": "average", "n": 200}),
    ("What is the average return for the Nasdaq on Thursdays in 2026", [],
     {"symbol": "^IXIC", "name": "Nasdaq Composite", "kind": "weekday", "weekday": 3,
      "start": "2026-01-01", "end": None, "label": "in 2026"}),
    ("average SPY move on fridays in 2025", ["SPY"],
     {"kind": "weekday", "weekday": 4, "start": "2025-01-01", "end": "2025-12-31", "label": "in 2025"}),
    ("how does NVDA usually do on mondays", ["NVDA"],
     {"kind": "weekday", "weekday": 0, "start": "2025-11-21", "label": "over the last year"}),
    ("in the last 21 days how much % has NVDA dropped", ["NVDA"],
     {"kind": "change", "start": "2026-10-31", "label": "over the last 21 days"}),
    ("5 year return on amazon", ["AMZN"], {"kind": "change", "start": "2021-11-21", "label": "over the last 5 years"}),
    ("TSLA 6 month return", ["TSLA"], {"kind": "change", "start": "2026-05-21"}),
    ("NVDA return over the last 30 sessions", ["NVDA"], {"kind": "change", "sessions": 30}),
    ("what is SPY ytd", ["SPY"], {"kind": "change", "start": "2026-01-01", "before": True, "label": "this year"}),
    ("how much is the s&p up this year", [], {"symbol": "^GSPC", "name": "S&P 500", "kind": "change", "before": True}),
    ("how much is btc down this month", ["BTC"], {"series": "BTC-USD", "start": "2026-11-01", "before": True}),
    # "last year" is the calendar year before this one, "the last year" the trailing twelve months
    ("how did NVDA do last year", ["NVDA"],
     {"start": "2025-01-01", "before": True, "end": "2025-12-31", "label": "last year (2025)"}),
    ("how has NVDA done over the last year", ["NVDA"], {"start": "2025-11-21", "end": None}),
    ("how did NVDA do last week", ["NVDA"],
     {"start": "2026-11-09", "before": True, "end": "2026-11-15", "label": "last week (Nov 9 to Nov 13)"}),
    ("how much did SPY gain last month", ["SPY"], {"start": "2026-10-01", "end": "2026-10-31", "label": "last month (October)"}),
    ("how did SPY do in 2022", ["SPY"], {"start": "2022-01-01", "before": True, "end": "2022-12-31", "label": "in 2022"}),
    ("how much is SPY up since the end of last year", ["SPY"], {"start": "2026-01-01", "before": True, "end": None}),
    # a window named beside a year: the window
    ("TSLA 3 month return, worst stretch in 2026", ["TSLA"], {"start": "2026-08-21", "label": "over the last 3 months"}),
    ("how has NVDA done since january", ["NVDA"], {"kind": "change", "start": "2026-01-01", "before": True}),
    ("how much has NVDA dropped since october 15", ["NVDA"], {"start": "2026-10-15", "label": "since Oct 15"}),
    ("how much has NVDA dropped since december 3", ["NVDA"], {"start": "2025-12-03", "label": "since Dec 3, 2025"}),
    ("what percent range has the nasdaq been trading in since August 5th", [],
     {"symbol": "^IXIC", "kind": "change", "start": "2026-08-05", "range_first": True}),
    ("how has RDDT done since ipo", ["RDDT"], {"kind": "change", "max": True}),
])
def test_parse_reads_the_statistic_and_its_window(q, tickers, want):
    got = P.parse(q, tickers, TODAY)
    assert got, q
    for k, v in want.items():
        assert got.get(k) == v, (q, k, got)


@pytest.mark.parametrize("q, tickers", [
    ("will NVDA be up in 2 weeks", ["NVDA"]),                      # looks ahead
    ("how much mcap has NVDA lost this last week", ["NVDA"]),       # another quantity
    ("am i up this week on NVDA calls", ["NVDA"]),                  # the asker's position
    ("Have I moved up or down in slurs ranking in the last month", ["SLURS"]),  # an unlisted token
    ("who is up the most this week", []),                           # nothing named
    ("NVDA or AMD this year, which is up more", ["NVDA", "AMD"]),   # a comparison
    ("what does NVDA do", ["NVDA"]),                                # no statistic
    ("NVDA earnings this week", ["NVDA"]),                          # a window, no change word
    ("spy 2 ma", ["SPY"]),                                          # not a moving-average length
])
def test_parse_leaves_other_questions_alone(q, tickers):
    assert P.parse(q, tickers, TODAY) is None, q


def test_router_sends_a_statistic_to_the_prefetch_and_keeps_the_others():
    r = R.classify("what is the average qqq return on Thursdays for 2026")
    assert r.shape == R.PRICE_HISTORY and r.reason == "price statistic" and r.tickers == ["QQQ"]
    assert [t for t, _ in r.prefetch] == [R.T_STATS] and not r.google_allowed()
    # an index read by name is no ticker for the turn after
    assert R.classify("how much is the s&p up this year").tickers == []
    # a question that names a member is about the member
    assert R.classify("how much is NVDA up this month", names_member=True).reason != "price statistic"
    # the two index shapes that also say "for the year" keep their route
    assert R.classify("What would the sp500 gain for the year be if you removed the top 10 stocks"
                      ).reason == "index return without its top 10"
    assert R.classify("how has rddt performed last 3 earnings").prefetch[0][0] == R.T_EVENTS
    assert R.classify("tell me how far off all time highs for WDC and MU").reason == "all-time high"


# ---------------------------------------------------------------- compute

def test_moving_average_and_where_the_price_sits():
    bars = _bars(300)                       # closes 100 .. 399
    m = P.moving_average(bars, 200)
    assert m["value"] == 299.5 and m["last"] == 399.0 and m["pct_vs"] == 33.2
    assert P.moving_average(bars, 50)["value"] == 374.5
    assert "error" in P.moving_average(bars[:20], 50)
    flat = _bars(60, step=0.0)
    assert P.moving_average(flat, 20, ema=True)["value"] == 100.0
    # an exponential average sits nearer the latest closes than a simple one
    assert P.moving_average(bars, 20, ema=True)["value"] > P.moving_average(bars, 20)["value"] - 1


def test_change_bases_on_the_last_close_on_or_before_the_start():
    bars = _bars(30, start=date(2026, 10, 12))          # Mon Oct 12 = 100, +1 a session
    # Saturday Oct 31: the base is Friday Oct 30's close
    c = P.change(bars, start="2026-10-31")
    assert c["base_date"] == "2026-10-30" and c["base"] == 114.0
    assert c["last"] == 129.0 and c["pct"] == 13.2 and c["sessions"] == 15
    assert c["low_date"] == "2026-11-02" and c["low"] == 114.5 and c["high"] == 129.5
    # the start of a month: the last close before it
    assert P.change(bars, start="2026-11-02", before=True)["base_date"] == "2026-10-30"
    assert P.change(bars, start="2026-11-02")["base_date"] == "2026-11-02"
    # sessions count bars
    s = P.change(bars, sessions=5)
    assert s["base"] == 124.0 and s["sessions"] == 5
    # a window that starts before the history: the first close, and it says so
    early = P.change(bars, start="2020-01-01")
    assert early["base_date"] == "2026-10-12" and early["from_first_bar"] is True
    assert "error" in P.change(bars, start="2027-01-01") and "error" in P.change(bars, sessions=99)
    assert "error" in P.change(bars)
    # a window that has ended: the last close is the last one inside it
    done = P.change(bars, start="2026-10-19", before=True, end="2026-10-25")
    assert done["base_date"] == "2026-10-16" and done["last_date"] == "2026-10-23" and done["pct"] == 4.8


def test_weekday_moves_average_one_weekday():
    # +1% every Thursday, flat otherwise
    d, px, bars = date(2026, 1, 1), 100.0, []
    while d <= date(2026, 3, 31):
        if d.weekday() < 5:
            if d.weekday() == 3 and bars:
                px = round(px * 1.01, 6)
            bars.append({"date": d.isoformat(), "close": px, "high": px, "low": px})
        d += timedelta(days=1)
    w = P.weekday_moves(bars, 3, "2026-01-01")
    assert w["avg_pct"] == 1.0 and w["median_pct"] == 1.0 and w["up"] == w["count"] and w["down"] == 0
    assert w["count"] == 12 and w["first_day"] == "2026-01-08"      # Jan 1 has no prior close
    assert P.weekday_moves(bars, 0, "2026-01-01")["avg_pct"] == 0.0
    assert P.weekday_moves(bars, 3, "2026-01-01", "2026-01-31")["count"] == 4
    assert "error" in P.weekday_moves(bars, 5, "2026-01-01")


def test_execute_fetches_unadjusted_closes_once(monkeypatch):
    from report import market_data
    seen = []

    def fake(symbol, start, end=None, interval="1d", adjust=True):
        seen.append((symbol, interval, adjust))
        return _bars(300)

    monkeypatch.setattr(market_data, "fetch_price_history", fake)
    spec = P.parse("200 day moving on btc is what", ["BTC"], TODAY)
    r = asyncio.run(P._execute_price_stats(spec))
    assert r["status"] == "ok" and r["value"] == 299.5 and r["symbol"] == "BTC" and r["series"] == "BTC-USD"
    assert seen == [("BTC-USD", "1d", False)]
    monkeypatch.setattr(market_data, "fetch_price_history", lambda *a: None)
    assert asyncio.run(P._execute_price_stats(spec))["status"] == "no_data"
    monkeypatch.setattr(market_data, "fetch_price_history", lambda *a: _bars(20))
    assert asyncio.run(P._execute_price_stats(spec))["status"] == "no_data"      # 20 closes, 200 needed
    assert asyncio.run(P._execute_price_stats({}))["status"] == "error"


# ------------------------------------------------------------------ lines

def test_lines_for_each_statistic():
    avg = {"status": "ok", "symbol": "BTC-USD", "name": "Bitcoin", "kind": "average", "n": 200, "unit": "day",
           "value": 72425.49, "last": 59709.98, "last_date": "2026-11-21", "pct_vs": -17.6, "in_session": True}
    assert P.block_lines(avg, TODAY) == [
        "→ **Bitcoin** 200-day moving average: **$72,425.49**, from the last 200 daily closes through Nov 21",
        "→ Price now: **$59,709.98**, **17.6% below** the average"]
    wk = {**avg, "unit": "week", "in_session": False}
    assert "weekly closes, this week's included" in P.block_lines(wk, TODAY)[0]
    assert P.block_lines(wk, TODAY)[1].startswith("→ Latest price: ")

    chg = {"status": "ok", "symbol": "NVDA", "name": "NVDA", "kind": "change", "label": "over the last 21 days",
           "base_date": "2026-10-30", "base": 204.64, "last_date": "2026-11-20", "last": 125.53, "pct": -38.7,
           "low": 124.5, "low_date": "2026-11-20", "high": 209.98, "high_date": "2026-11-02", "range_pct": 68.7}
    assert P.block_lines(chg, TODAY) == [
        "→ **NVDA** is down **38.7%** over the last 21 days: **$204.64** at the Oct 30 close to **$125.53** "
        "at the Nov 20 close",
        "→ Low since then **$124.50** (Nov 20), high **$209.98** (Nov 2)"]
    # an index in points, the range first when the range was asked, a year on an older date
    rng = {**chg, "symbol": "^IXIC", "name": "Nasdaq Composite", "label": "since Aug 5", "range_first": True,
           "base_date": "2025-08-05"}
    lines = P.block_lines(rng, TODAY)
    assert lines[0] == ("→ **Nasdaq Composite** has traded between **124.50** (Nov 20) and **209.98** (Nov 2) "
                        "since Aug 5, **68.7%** from low to high")
    assert "at the Aug 5, 2025 close" in lines[1] and "$" not in lines[1]
    # a stock over six months or more says dividends are not counted. An index does not.
    long = {**chg, "base_date": "2025-12-31", "label": "this year"}
    assert P.block_lines(long, TODAY)[-1] == "→ Price change only. Dividends are not counted."
    # a window that has ended is told in the past
    past = P.block_lines({**chg, "end": "2026-11-15", "label": "last week (Nov 9 to Nov 13)"}, TODAY)
    assert past[0].startswith("→ **NVDA** was down **38.7%** last week (Nov 9 to Nov 13): ")
    assert past[1].startswith("→ Low in that stretch ")
    assert len(lines) == 2

    wd = {"status": "ok", "symbol": "QQQ", "name": "QQQ", "kind": "weekday", "weekday": 3, "label": "in 2026",
          "count": 46, "avg_pct": -0.26, "median_pct": -0.31, "up": 19, "down": 27,
          "best": {"date": "2026-06-11", "pct": 3.4}, "worst": {"date": "2026-11-05", "pct": -6.5},
          "first_day": "2026-01-08", "last_day": "2026-11-19"}
    assert P.block_lines(wd, TODAY) == [
        "→ **QQQ** on Thursdays in 2026: average move **-0.26%**, median **-0.31%**, close to close over "
        "46 Thursdays (Jan 8 to Nov 19)",
        "→ Up on 19, down on 27. Best **+3.4%** (Jun 11), worst **-6.5%** (Nov 5)"]


def test_the_answer_block_posts_the_lines_and_drops_an_opening_with_its_own_figure():
    res = {"status": "ok", "symbol": "QQQ", "name": "QQQ", "kind": "weekday", "weekday": 3, "label": "in 2026",
           "count": 46, "avg_pct": -0.26, "median_pct": -0.31, "up": 19, "down": 27,
           "best": {"date": "2026-06-11", "pct": 3.4}, "worst": {"date": "2026-11-05", "pct": -6.5},
           "first_day": "2026-01-08", "last_day": "2026-11-19"}
    blk = A.build("price_stats", res, TODAY)
    assert blk and len(blk["lines"]) == 2
    out, used = A.compose("→ Thursdays have leaned red this year.", [blk], "average qqq return on Thursdays")
    assert used and out.startswith("→ Thursdays have leaned red this year.") and blk["lines"][0] in out
    out, _ = A.compose("→ QQQ averages **-1.9%** on Thursdays.", [blk], "average qqq return on Thursdays")
    assert "-1.9%" not in out and blk["lines"][1] in out
    assert A.build("price_stats", {"status": "no_data", "error": "x"}, TODAY) is None


# ------------------------------------------- streaks, counts, disputed days
# 2026-12-11. The closes are the S&P 500's as Yahoo had them that day.

D10 = date(2026, 12, 10)
SPX = [("2026-10-14", 7690.00), ("2026-10-15", 7712.00), ("2026-10-21", 7757.17), ("2026-10-22", 7663.43),
       ("2026-10-28", 7743.98), ("2026-10-29", 7720.39), ("2026-11-04", 7688.62), ("2026-11-05", 7353.73),
       ("2026-11-11", 7619.38), ("2026-11-12", 7592.40), ("2026-11-18", 7323.63), ("2026-11-19", 7175.83),
       ("2026-11-25", 7182.78), ("2026-11-27", 7297.49), ("2026-12-01", 7404.20), ("2026-12-02", 7401.26),
       ("2026-12-03", 7405.98), ("2026-12-04", 7297.07), ("2026-12-09", 7258.07), ("2026-12-10", 7109.10)]


def _spx(rows=SPX):
    return [{"date": d, "open": c - 10, "high": c + 20, "low": c - 30, "close": c} for d, c in rows]


@pytest.mark.parametrize("q, tickers, want", [
    ("how many red Thursdays in a row", [],
     {"series": "^GSPC", "name": "S&P 500", "kind": "streak", "colour": "red", "weekday": 3}),
    ("how many days in a row has SPY closed red", ["SPY"],
     {"series": "SPY", "kind": "streak", "colour": "red", "weekday": None}),
    ("is this the third green friday in a row?", [], {"kind": "streak", "colour": "green", "weekday": 4}),
    ("what's the red day streak on qqq", [], {"series": "QQQ", "kind": "streak", "colour": "red"}),
    ("how many red thursdays this year", [],
     {"kind": "count", "colour": "red", "weekday": 3, "start": "2026-01-01", "label": "this year"}),
    ("how many green days this month for NVDA", ["NVDA"],
     {"series": "NVDA", "kind": "count", "colour": "green", "weekday": None, "start": "2026-12-01"}),
])
def test_a_streak_or_a_count_is_read_from_the_question(q, tickers, want):
    spec = P.parse(q, tickers, D10)
    assert spec and {k: spec.get(k) for k in want} == want, spec


@pytest.mark.parametrize("q", [
    "third red thursday in a row lol",                       # a remark asks nothing
    "how many red days in a row have i had",                 # the asker's own record
    "how many days until earnings, is it down this week",    # a day word and a colour, neither asked
    "how many red days",                                     # a count with no window
    "just to set the record straight I have not wiped them yet",
])
def test_what_is_not_a_streak_question(q):
    spec = P.parse(q, [], D10)
    assert not spec or spec["kind"] not in ("streak", "count"), spec


def test_the_streak_ends_at_the_last_close_and_today_is_apart():
    # Thursday Dec 10 with the session open: the day itself is not counted
    s = P.streak(_spx(), "red", 3, live=True)
    assert s["count"] == 0 and s["last"]["date"] == "2026-12-03" and s["last"]["pct"] == 0.06
    assert s["other"] == {"count": 1, "from": "2026-12-03", "to": "2026-12-03", "sign": 1}
    assert s["before"] == {"count": 5, "from": "2026-10-22", "to": "2026-11-19"}
    assert s["today"]["date"] == "2026-12-10" and s["today"]["pct"] == -2.05
    assert [r["date"] for r in s["recent"]][:3] == ["2026-12-03", "2026-11-19", "2026-11-12"]
    assert s["skipped"] == ["2026-11-26"]                    # Thanksgiving had no session
    # after the close the same day counts
    closed = P.streak(_spx(), "red", 3)
    assert closed["count"] == 1 and closed["run"]["to"] == "2026-12-10" and closed["today"] is None
    # every session, not one weekday: Dec 4, Dec 9 and Dec 10 closed lower
    assert P.streak(_spx(), "red")["count"] == 3
    assert P.streak(_spx(), "green", 3)["count"] == 0
    assert P.streak(_spx(SPX[:1]), "red", 3) == {"error": "no such session in the history"}
    # a run that reaches the first bar is a floor, not the count
    assert P.streak(_spx(SPX[2:12]), "red", 3)["reaches_start"] is True


def test_a_count_over_a_window():
    c = P.count(_spx(), "red", 3, start="2026-11-01", live=True)
    assert (c["count"], c["total"], c["red"], c["green"]) == (3, 4, 3, 1)
    assert (c["first_day"], c["last_date"]) == ("2026-11-05", "2026-12-03") and c["today"]["date"] == "2026-12-10"
    assert P.count(_spx(), "green", None, last=3)["count"] == 0
    assert P.count(_spx(), "red", 3, start="2027-01-01") == {"error": "no such session in that window's history"}
    # a reply's slang is not a symbol: only a ticker the router read or an index by name
    assert P.symbol_of("dec 3 was red bro", [], lower=False) is None
    assert P.symbol_of("the nasdaq closed red dec 3", [], lower=False) == ("^IXIC", "Nasdaq Composite")


def test_the_days_a_reply_names_and_whether_it_disputes_the_answer():
    assert P.days_named("Dec 2, Spx closed 7393. Dec 3, Spx closed 7334", D10) == ["2026-12-02", "2026-12-03"]
    assert P.days_named("December 3 was bright red", D10) == ["2026-12-03"]
    assert P.days_named("12/3 and 2026-11-19, also yesterday and last thursday", D10) == [
        "2026-11-19", "2026-12-03", "2026-12-09"]
    assert P.days_named("dec 24 will be red", D10) == ["2025-12-24"]     # no year: the last such day
    assert P.days_named("feb 31 was red", D10) == []
    assert P.pushback("December 3 was bright red. Are you serious", D10)
    assert P.pushback("Dec 2, Spx closed 7393. Dec 3, Spx closed 7334", D10)
    assert P.pushback("count again", D10)
    assert not P.pushback("lol ok", D10) and not P.pushback("what happens on dec 16", D10)
    assert not P.pushback("is dec 16 a holiday", D10) and not P.pushback("was nov 26 a half day", D10)


def test_the_closes_of_a_disputed_day():
    rows = P.day_closes(_spx(), ["2026-12-02", "2026-12-03", "2026-11-26", "2026-01-05"])
    assert [r["date"] for r in rows] == ["2026-12-02", "2026-12-03", "2026-11-26"]    # nothing before the history
    assert rows[1] == {"date": "2026-12-03", "close": 7405.98, "prev_date": "2026-12-02", "prev_close": 7401.26,
                       "pct": 0.06, "sign": 1, "open": 7395.98, "high": 7425.98, "low": 7375.98,
                       "open_session": False}
    assert rows[2] == {"date": "2026-11-26", "no_session": True, "prev_date": "2026-11-25", "prev_close": 7182.78}


def test_the_lines_of_a_streak_a_count_and_a_disputed_day():
    base = {"status": "ok", "symbol": "^GSPC", "series": "^GSPC", "name": "S&P 500", "kind": "streak",
            "colour": "red", "weekday": 3}
    live = {**base, **P.streak(_spx(), "red", 3, live=True)}
    assert P.block_lines(live, D10) == [
        "→ **S&P 500** has closed red on **0** Thursdays in a row: the last one, Dec 3, closed up **0.06%** "
        "(**7,401.26** at the Dec 2 close to **7,405.98**)",
        "→ The **5** Thursdays before it closed red, Oct 22 to Nov 19",
        "→ Last 6 Thursdays, each close against the one before it: Dec 3 **+0.06%**, Nov 19 **-2.02%**, "
        "Nov 12 **-0.35%**, Nov 5 **-4.36%**, Oct 29 **-0.30%**, Oct 22 **-1.21%**. No session on Thu Nov 26",
        "→ Today, Thu Dec 10, is down **2.05%** with the session open, so it is not counted"]
    every = {**base, "weekday": None, **P.streak(_spx(), "red")}
    assert P.block_lines(every, D10)[0] == "→ **S&P 500** has closed red **3** sessions in a row, Dec 4 to Dec 10"
    one = {**base, **P.streak(_spx(), "red", 3)}
    assert P.block_lines(one, D10)[0] == "→ **S&P 500** has closed red on **1** Thursday in a row: Dec 10, down **2.05%**"
    cnt = {**base, "kind": "count", "label": "since the start of November",
           **P.count(_spx(), "red", 3, start="2026-11-01")}
    assert P.block_lines(cnt, D10)[0] == ("→ **S&P 500** closed red on **4** of 5 Thursdays since the start of "
                                          "November (Nov 5 to Dec 10), green on 1")
    # the closes of the days a reply named lead, and the block is the whole reply
    disputed = {**live, "day_closes": P.day_closes(_spx(), ["2026-12-03", "2026-11-26"])}
    lines = P.block_lines(disputed, D10)
    assert lines[0] == ("→ **S&P 500** closed at **7,405.98** on Thu Dec 3, up **0.06%** from **7,401.26** at the "
                        "Dec 2 close. Open 7,395.98, low 7,375.98, high 7,425.98")
    assert lines[1] == "→ **S&P 500** had no session on Thu Nov 26. The close before it was **7,182.78** on Nov 25"
    assert lines[2:] == P.block_lines(live, D10)
    for res in (live, cnt, disputed):
        assert A.build("price_stats", res, D10)["whole"] is True
    # a coin has days, not sessions
    coin = {**every, "series": "BTC-USD", "symbol": "BTC", "name": "Bitcoin"}
    assert P.block_lines(coin, D10)[0].startswith("→ **Bitcoin** has closed red **3** days in a row")
    for line in lines + P.block_lines(cnt, D10):
        assert "\u2014" not in line and ";" not in line


def test_execute_computes_a_streak_and_the_days_a_reply_named(monkeypatch):
    from report import market_data
    seen = []

    def fake(symbol, start, end=None, interval="1d", adjust=True):
        seen.append((symbol, start, interval, adjust))
        return _spx()

    monkeypatch.setattr(market_data, "fetch_price_history", fake)
    monkeypatch.setattr(P, "_today", lambda: D10)
    monkeypatch.setattr(P, "_in_session", lambda symbol, last: True)
    spec = P.parse("how many red Thursdays in a row", [], D10)
    r = asyncio.run(P._execute_price_stats({**spec, "days": ["2026-12-03", "not a date"]}))
    assert r["status"] == "ok" and r["count"] == 0 and r["today"]["date"] == "2026-12-10"
    assert [d["date"] for d in r["day_closes"]] == ["2026-12-03"]
    assert seen == [("^GSPC", "2025-11-05", "1d", False)]
    # a named day older than the statistic's own history widens the fetch
    asyncio.run(P._execute_price_stats({**spec, "days": ["2025-06-02"]}))
    assert seen[-1][1] == "2025-05-21"


# ------------------------------------- a pushback under a statistic's answer

def _stat_turn(asked="how many red Thursdays in a row"):
    return {"shape": R.PRICE_HISTORY, "tickers": [], "asked": asked, "factual": True}


def _reply_to_bot(own):
    return ("[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n\"→ **S&P 500** has closed red on **0** "
            f"Thursdays in a row\"\n\n[Alex's message to you]\n{own}")


@pytest.mark.parametrize("own, days", [
    ("December 3 was bright red. Are you serious", ["2026-12-03"]),
    ("Dec 2, Spx closed 7393. Dec 3, Spx closed 7334", ["2026-12-02", "2026-12-03"]),
    ("Why don't you just admit you're wrong and that December 3 was red", ["2026-12-03"]),
    ("count again", None),
])
def test_a_reply_that_disputes_a_statistic_computes_it_again_with_the_days_it_names(monkeypatch, own, days):
    monkeypatch.setattr(P, "_today", lambda: D10)
    r = R.classify(_reply_to_bot(own), turn=_stat_turn())
    assert r.shape == R.PRICE_HISTORY and r.reason == "price statistic", (r.shape, r.reason)
    spec = r.prefetch[0][1]
    assert (spec["kind"], spec["series"], spec.get("days")) == ("streak", "^GSPC", days)
    assert r.reask == "how many red Thursdays in a row" and r.follow_up == "complaint" and r.force_fact


def test_a_dispute_that_names_another_series_is_computed_on_it(monkeypatch):
    monkeypatch.setattr(P, "_today", lambda: D10)
    r = R.classify(_reply_to_bot("QQQ closed red on Dec 3"), turn=_stat_turn())
    assert r.prefetch[0][1]["series"] == "QQQ" and r.prefetch[0][1]["days"] == ["2026-12-03"]


def test_a_reply_that_disputes_nothing_is_not_asked_again(monkeypatch):
    monkeypatch.setattr(P, "_today", lambda: D10)
    for own in ("lol ok", "what about nvda earnings"):
        r = R.classify(_reply_to_bot(own), turn=_stat_turn())
        assert not r.reask, (own, r.reason)
    # under an answer that was not a statistic the branch stands down
    turn = {"shape": R.PRICE_HISTORY, "tickers": ["NVDA"], "asked": "nvda chart since march", "factual": True}
    assert R.classify(_reply_to_bot("Dec 3 was red"), turn=turn).reason != "price statistic"
