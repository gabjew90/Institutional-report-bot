"""The words on and under a chart: code writes the facts, the model the joke
(discord_bot/chart_words.py, 2026-12-30). The false claims here were posted by
the bot in the live tests of that day."""
import asyncio
import json
from datetime import date

import pytest

from discord_bot import chart_request, chart_tool as ct, chart_words as cw

TODAY = date(2026, 12, 30)


@pytest.fixture(autouse=True)
def _the_day_is_fixed(monkeypatch):
    """A date in another year is written with its year, so in January 2027
    three of these would fail, and a red run stops the deploy."""
    monkeypatch.setattr(cw, "date", type("Fixed", (date,), {"today": classmethod(lambda cls: TODAY)}))


MONTHS = ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]
BIGGER = [15, 27, 22, 31, 12, 21]


def drawn(**args):
    turn = ct.Turn(wanted=True, question="chart how often we say bigger", evidence=lambda: str(BIGGER))
    base = {"kind": "bar", "labels": MONTHS, "data": [{"name": "Messages saying bigger", "values": BIGGER}]}
    out = asyncio.run(ct.execute({**base, **args}, turn, TODAY))
    assert out["status"] == "ok", out
    if args.get("title") and not turn.spec.get("title"):
        asyncio.run(ct.execute({k: args[k] for k in ("title", "subtitle", "notes") if args.get(k)}, turn, TODAY))
    return turn


def said(turn):
    return " ".join(cw.facts(turn.figures, turn.spec))


def test_the_title_and_the_facts_are_codes():
    turn = drawn(title="Chat volume follows equity volatility linearly", notes=[{"at": "max", "text": "vol spike"}])
    assert turn.chart.title == "Messages saying bigger peaked at 31 in Oct" and turn.chart.notes == []
    assert "volatility" not in ct.shown_text(turn) + json.dumps(ct.stored(turn)) + ct.log_line(turn)
    answer, labels = cw.words("→ October led with **31**. Peak chat matches peak volatility. Somebody buy a thesaurus.", turn)
    assert answer == said(turn) + "\n\nSomebody buy a thesaurus." and labels == ["chart-words:joke"]
    assert said(turn) == ("**Messages saying bigger** went from **15** (Jul) to **21** (Dec), up **40%**. It was highest at "
                          "**31** (Oct) and lowest at **12** (Nov).")
    assert cw.words("It halved. Then it crashed.", turn) == (said(turn), ["chart-words:facts-only"])
    assert cw.words("", turn)[0] == ct.caption(turn) == said(turn)


def test_a_joke_chart_keeps_the_models_words():
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "bar", "labels": ["Cope", "Hope"], "invented": True, "title": "Portfolio mix",
                            "data": [{"name": "Share", "values": [90, 10], "unit": "%"}]}, turn, TODAY))
    assert turn.chart.title == "Portfolio mix"
    assert cw.words("→ Cope is **90%** of it.", turn) == ("→ Cope is **90%** of it.", [])


def _moved(**ends):
    return {"by": "day", "series": [{"name": n, "unit": "%", "measured_from": "0% at the start", "first": ["Oct 1", 0.0],
                                     "last": ["Dec 30", v], "highest": ["Oct 6", max(v, 2)], "lowest": ["Nov 20", min(v, -2)]}
                                    for n, v in ends.items()]}


@pytest.mark.parametrize("line,figs,kept", [
    # posted by the bot over charts that said otherwise
    ("Crypto spent the back half of the year getting dragged straight down.", _moved(Bitcoin=-45, Nasdaq=9), False),
    ("A textbook inverse correlation.", _moved(GLD=-22, TNX=13), False), ("Equities grind higher.", _moved(SPY=-4), False),
    ("It peaked at $234.", _moved(NVDA=-28), False), ("Chat volume follows volatility.", {}, False),
    ("According to the surgeons, it is worth it.", {}, False), ("The Fed did this because it hates you.", {}, False),
    ("Everything here got dumped in October.", _moved(NVDA=-28), False),
    # jokes, and a direction the chart did take
    ("Somebody check on the guys who bought the top.", _moved(NVDA=-28), True), ("This room could bankrupt a casino.", {}, True),
    ("NVDA dumped harder than your ex.", _moved(NVDA=-28), True), ("NVDA dumped harder than your ex.", _moved(NVDA=28), False),
    ("NVDA dumped harder than your ex.", _moved(NVDA=-28, MU=30), False), ("The dollar menu may outlive us all.", {}, True),
    ("Half of you retards bought it anyway.", _moved(NVDA=-28), True), ("$NVDA holders have moved on to scratch-offs.", {}, True)])
def test_a_joke_claims_nothing(line, figs, kept):
    assert bool(cw.joke(line, figs)) is kept


@pytest.mark.parametrize("line", ["OK.", "Here's the chart.", "Data: Yahoo", "Those numbers are my rough estimate, no source verified."])
def test_what_is_no_joke_is_left_off(line):
    assert cw.joke(line) == ""


def test_a_question_beside_the_chart_is_answered():
    turn = drawn()
    turn.question = "chart how often we say bigger and explain why"
    answer, labels = cw.words("Raw 99.\n\nPosition sizes got stupid.", turn, settled="Position sizes got stupid.")
    assert answer == said(turn) + "\n\nPosition sizes got stupid." and labels == ["chart-words:with-answer"]
    assert cw.words("99", turn, settled=ct.caption(turn))[0] == said(turn)


def test_lines_code_wrote_stay():
    from discord_bot.action_claims import NOTIFY_LINE
    turn = drawn()
    assert cw.words(NOTIFY_LINE + "\n\n→ Volatility did it.", turn, posted=[NOTIFY_LINE])[0] == NOTIFY_LINE + "\n\n" + said(turn)


@pytest.mark.parametrize("own,kept", [
    ("Messages containing 'bigger', all channels", True), ("Monthly mentions, Jul to Dec 2026", True),
    ("Top 10 by messages since Jul 2", True), ("Mentions vs S&P 500 (r = 0.62)", False), ("128 total", False),
    ("Chat follows volatility", False), ("Usage collapsed in the fall", False)])
def test_a_subtitle_says_what_is_counted(own, kept):
    turn = drawn(subtitle=own)
    assert (turn.chart.subtitle == own) is kept and turn.chart.subtitle


def test_months_by_name_are_months_and_nothing_stored_is_no_zero(monkeypatch):
    """"January to December" over a log that starts in July: six zeros, and no
    period on the chart for the facts to read."""
    async def rows(q, start, end):
        return ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], [("n", [0] * 6 + BIGGER)]

    async def log_start():
        return "2026-07-02"
    monkeypatch.setattr(ct, "_query", rows)
    monkeypatch.setattr(ct, "_log_start", log_start)
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "line", "start": "2026-01-01", "end": "2026-12-31", "data": [
        {"name": "Mentions", "sql": "SELECT m, COUNT(c.posted_at) FROM months LEFT JOIN chat_messages c GROUP BY m"}]}, turn, TODAY))
    assert turn.figures["by"] == "month" and [p[1] for p in turn.figures["series"][0]["points"]] == BIGGER
    assert turn.plain == "Mentions peaked at 31 in Oct"
    assert "The chat log starts Jul 2, so nothing before that is counted." in said(turn)
    assert [t for _, t in turn.chart.notes] == ["High 31", "Low 12"]


def test_month_names_need_one_window():
    d = lambda labels, a, b="": ct._dated_months(labels, a, b, TODAY)
    assert d(["Nov", "Dec"], "2026-11-01") == ["2026-11", "2026-12"] and d(["Nov", "Jan"], "2025-11-01", "2026-02-01") == ["2025-11", "2026-01"]
    assert d(["Jan", "Feb"], "2024-01-01") == ["Jan", "Feb"] and d(["BK", "Abe"], "2026-01-01") == ["BK", "Abe"]


def test_billions_are_billions():
    turn = ct.Turn(wanted=True, evidence=lambda: "76.4 77.7 92.3")
    asyncio.run(ct.execute({"kind": "bar", "labels": ["Q4 FY25", "Q1 FY26", "Q2 FY26"], "subtitle": "Last 3 reported quarters, in billions USD",
                            "data": [{"name": "MSFT revenue ($B)", "unit": "$", "values": [76.4, 77.7, 92.3]}]}, turn, TODAY))
    assert turn.chart.title == "MSFT revenue ends at its high, $92.3B"
    assert said(turn) == "**MSFT revenue** went from **$76.4B** (Q4 FY25) to **$92.3B** (Q2 FY26), up **20.8%**."
    asyncio.run(ct.execute({"kind": "line"}, turn, TODAY))
    assert turn.chart.title == "MSFT revenue ends at its high, $92.3B" and turn.figures["series"][0]["points"][-1][1] == 92.3e9


def test_facts_of_a_comparison_and_a_link():
    figs = {**_moved(SPY=-4.42, VIX=3.18), "since": "2026-10-01", "correlation": {"r": -0.75, "n": 63}}
    assert " ".join(cw.facts(figs, {})) == ("**SPY** is down **4.42%** and **VIX** is up **3.18%** since Oct 1. "
                                            "When one was high the other was usually low (r = -0.75 over 63 days).")
    link = lambda r, n: cw._link({"r": r, "n": n}, "month")
    assert "loose link" in link(-0.30, 31) and "next to no link" in link(0.09, 53) and "prove nothing" in link(0.8, 6)
    assert "prove nothing" not in link(0.8, 12)


def test_facts_of_a_count(monkeypatch):
    _, turn = counted(monkeypatch, ["2026-08", "2026-09", "2026-10", "2026-11", "2026-12"], [27, 22, 31, 12, 9], date(2026, 12, 10))
    assert said(turn) == ("**Messages** peaked at **31** in Oct, with a low of **12** in Nov. The total is **101**. "
                          "Dec is not over yet.")


def test_facts_of_a_ranking():
    figs = {"by": "category", "series": [{"name": "Messages", "unit": "", "highest": ["BK", 9], "lowest": ["Abe", 5], "points": [["Abe", 5], ["BK", 9], ["Wock", 7]]}]}
    assert cw.facts(figs, {"kind": "ranked"}) == ["**BK** leads with **9**, then Wock at 7 and Abe at 5."]


# ------------------------------------------------ the other misses of that test

@pytest.mark.parametrize("q,yes", [
    ("now just since october, weekly", True), ("weekly, since october", True), ("since october by week please", True),
    ("don't do the chart by month, do it by week", True), ("I don't want this chart weekly, make it monthly", True),
    ("don't show the chart by day, show it by week", True), ("don't make this chart by day do it by week", True),
    ("don't do the chart like that do it monthly", True), ("don't chart it", False),
    ("since october my weekly calls are dead", False), ("weekly calls since october", False)])
def test_two_changes_in_one_reply(q, yes):
    assert chart_request.changes(q) is yes


def test_real_prices_marked_invented_are_an_estimate():
    turn = ct.Turn(wanted=True)
    args = {"kind": "line", "labels": ["2017", "2018", "2019"], "invented": True, "source": "ASPS / Industry Estimates",
            "title": "A decade of inflation", "data": [{"name": "Average cost", "values": [3700, 3850, 3950], "unit": "$"}]}
    out = asyncio.run(ct.execute(args, turn, TODAY))
    assert out["status"] == "error" and "do not go together" in out["error"]
    out = asyncio.run(ct.execute({k: v for k, v in args.items() if k != "invented"}, turn, TODAY))
    assert out["sources"] == [ct.UNVERIFIED] and not turn.spec.get("invented")
    assert cw.words("→ From $3,700 to $3,950.", turn)[0].endswith(cw.ESTIMATE)
    # a joke keeps its deadpan, over dates and in dollars too
    turn = ct.Turn(wanted=True)
    for _ in range(2):
        out = asyncio.run(ct.execute({**args, "source": "trust me bro"}, turn, TODAY))
    assert out["made_up"] and turn.chart.subtitle == ct.INVENTED
    assert turn.spec["invented"] and cw.words("→ Science.", turn)[0] == "→ Science."


def test_every_bar_keeps_its_name():
    names = ["Theta Decay", "Far OTM Strike", "Holding Past Expiry", "IV Crush"]
    args = {"kind": "bar", "labels": names, "invented": True, "data": [{"name": "Share", "values": [30, 45, 15, 10]}]}
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute(args, turn, TODAY))
    assert turn.chart.kind == "ranked" and turn.chart.labels == names
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({**args, "labels": ["Mon", "Tue", "Wed", "Thu"]}, turn, TODAY))
    assert turn.chart.kind == "bar"


def test_a_price_chart_names_its_own_bars_and_prints_its_high_once(monkeypatch):
    from report import market_data
    monkeypatch.setattr(market_data, "fetch_price_history", lambda s, a, b, i, adj: [
        {"date": f"2026-{m:02d}-01", "open": 100 + m, "high": 110 + m, "low": 90, "close": 101 + m, "volume": 5}
        for m in range(1, 13)])
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "candles", "start": "2026-01-01", "by": "month", "subtitle": "Daily candles, 2026",
                            "notes": [{"at": "max", "text": "High at $113"}, {"at": "2026-05", "text": "earnings"}],
                            "data": [{"symbol": "NVDA"}]}, turn, TODAY))
    assert turn.chart.subtitle == "Monthly candles, Jan to Dec" and turn.chart.notes == []


def test_a_short_first_week_is_not_the_low(monkeypatch):
    async def rows(sql, start, end):
        return ["2026-10-26", "2026-11-02", "2026-11-09", "2026-11-16", "2026-12-28"], [("n", [147, 11613, 12895, 9890, 30])]
    monkeypatch.setattr(ct, "_query", rows)
    turn = ct.Turn(wanted=True)
    sql = "SELECT date(posted_at,'weekday 0','-6 days') w, COUNT(*) n FROM chat_messages WHERE posted_at >= :start GROUP BY w"
    out = asyncio.run(ct.execute({"kind": "bar", "start": "2026-11-01", "by": "week",
                                  "data": [{"name": "Messages", "sql": sql}]}, turn, TODAY))
    row = out["figures"]["series"][0]
    assert row["points"][0][1] == 147 and "2026-11-01" in out["figures"]["first_period"]
    assert row["lowest"][1] not in (147, 30) and row["first_full"][1] == 11613


# -------------------------------------------------- found by the code review

def counted(monkeypatch, rows_of, values, today=TODAY, sql="SELECT m, COUNT(*) n FROM chat_messages WHERE posted_at >= :start GROUP BY m",
            more=None, **args):
    async def rows(q, start, end):
        return rows_of, [("n", values)]
    monkeypatch.setattr(ct, "_query", rows)
    turn = ct.Turn(wanted=True, evidence=lambda: str(more))
    data = [{"name": "Messages", "sql": sql}] + ([{"name": "Other", "values": more}] if more else [])
    out = asyncio.run(ct.execute({"kind": "bar", "start": "2026-08-01", "data": data, **args}, turn, today))
    assert out["status"] == "ok", out
    return out["figures"], turn


def test_an_unfinished_month_is_no_fall(monkeypatch):
    m = ["2026-09", "2026-10", "2026-11", "2026-12"]
    figs, turn = counted(monkeypatch, m, [5, 10, 20, 30], date(2026, 12, 10), start="2026-09-01")
    row = figs["series"][0]
    assert row["change_first_full_to_last_full_pct"] == 300.0 and not [k for k in row if k.startswith("change_high")]
    # cut off by an end date
    figs, turn = counted(monkeypatch, ["2026-08", *m[:3]], [500, 510, 505, 120], end="2026-11-08",
                         sql="SELECT m, COUNT(*) n FROM chat_messages WHERE posted_at BETWEEN :start AND :end GROUP BY m")
    assert figs["series"][0]["lowest"] == ["Aug", 500] and "only to 2026-11-08" in figs["last_period"]
    # today, on a daily count
    figs, turn = counted(monkeypatch, ["2026-12-28", "2026-12-29", "2026-12-30"], [500, 510, 20], start="2026-12-28")
    assert figs["series"][0]["lowest"][1] == 500
    # a month with one day to go is a month
    figs, turn = counted(monkeypatch, m, [5, 10, 20, 3], start="2026-09-01")
    assert figs["series"][0]["lowest"] == ["Dec", 3]


def test_an_unfinished_month_is_not_correlated(monkeypatch):
    figs, _ = counted(monkeypatch, ["2026-08", "2026-09", "2026-10", "2026-11", "2026-12"], [100, 120, 140, 160, 5],
                      date(2026, 12, 2), more=[10, 12, 14, 16, 17], labels=["2026-08", "2026-09", "2026-10", "2026-11", "2026-12"])
    assert figs["correlation"] == {"r": 1.0, "n": 4}


def test_tomorrow_in_utc_is_tonight_in_new_york(monkeypatch):
    figs, _ = counted(monkeypatch, ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"], [510, 500, 300, 9],
                      start="2026-12-28")
    assert [p[1] for p in figs["series"][0]["points"]] == [510, 500, 309]


@pytest.mark.parametrize("sql,yes", [
    ("SELECT m, COUNT(*) FROM t", True), ("SELECT m, COUNT(DISTINCT author_id) FROM t", False),
    ("SELECT m, SUM(n) OVER (ORDER BY m) FROM t", False)])
def test_people_and_running_totals_do_not_add_up(sql, yes):
    assert ct._adds(sql) is yes


@pytest.mark.parametrize("q,yes", [
    ("dont give me a chart just tell me", False), ("do not send any more charts", False),
    ("don't make a chart, how did MU do today", False), ("what is MU at? don't need a chart", False), ("no more charts", False),
    ("where's the chart? no chart showed up", True), ("there is no chart, send the chart again", True),
    ("chart MU without candles", True), ("don't make a bar graph, make it a line graph", True),
    ("don't show candles, show a line chart", True), ("why don't you give me a chart", True), ("don't be shy, chart MU", True), ("don't forget the chart, show me a chart of MU", True),
    ("I don't need words just show me a chart", True), ("chart MU without the bots", True)])
def test_a_chart_refused(q, yes):
    assert chart_request.wanted(q) is yes


def test_a_claim_about_closes_is_left_alone():
    res = {"by": "day", "sources": ["Yahoo Finance"]}
    assert ct._true_bars("Worst weekly close since April", res) == "Worst weekly close since April"
    assert ct._true_bars("Weekly candles", res) == "Daily candles"


def test_the_title_of_candles_reads_the_wick(monkeypatch):
    from report import market_data
    monkeypatch.setattr(market_data, "fetch_price_history", lambda s, a, b, i, adj: [
        {"date": f"2026-{m:02d}-01", "open": 100 + m, "high": 130 if m == 6 else 102 + m, "low": 90, "close": 101 + m,
         "volume": 5} for m in range(1, 13)])
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "candles", "start": "2026-01-01", "by": "month", "data": [{"symbol": "NVDA"}]}, turn, TODAY))
    assert "$130" in turn.plain and "(Jun" in turn.plain


# -------------------------------------------------- the second code review

def test_a_count_of_dates_to_come_stays_where_it_is(monkeypatch):
    figs, _ = counted(monkeypatch, ["2026-11", "2026-12", "2027-01", "2027-06"], [40, 50, 300, 200], start="2026-11-01",
                      sql="SELECT strftime('%Y-%m', expiry) m, COUNT(*) n FROM analyst_trades WHERE posted_at >= :start GROUP BY m")
    pts = dict(map(tuple, figs["series"][0]["points"]))
    assert pts["Dec '26"] == 50 and pts["Jan '27"] == 300 and pts["Jun '27"] == 200 and "last_period" not in figs


def test_a_word_gone_quiet_ends_at_zero(monkeypatch):
    figs, turn = counted(monkeypatch, ["2026-07", "2026-08"], [15, 20], start="2026-01-01")
    assert [p[1] for p in figs["series"][0]["points"]] == [15, 20, 0, 0, 0, 0]
    assert turn.plain == "Messages peaked at 20 in Aug"


def test_distinct_people_have_empty_months_and_one_scale(monkeypatch):
    sql = "SELECT m, COUNT(DISTINCT author_id) n FROM chat_messages WHERE posted_at >= :start GROUP BY m"
    figs, turn = counted(monkeypatch, ["2026-08", "2026-10", "2026-12"], [5, 6, 7], sql=sql)
    assert [p[1] for p in figs["series"][0]["points"]] == [5, 0, 6, 0, 7] and turn.chart.series[0].scale == "count"


def test_a_query_with_its_own_dates_is_sent_back():
    turn = ct.Turn(wanted=True)
    out = asyncio.run(ct.execute({"kind": "bar", "start": "2026-09-01", "end": "2026-10-31", "data": [
        {"name": "n", "sql": "SELECT strftime('%Y-%m', posted_at) m, COUNT(*) FROM chat_messages WHERE posted_at >= "
                             "'2026-07-01' GROUP BY m"}]}, turn, TODAY))
    assert out["status"] == "error" and ":start and :end" in out["error"]


def test_weekdays_keep_their_order_when_the_title_comes(monkeypatch):
    days = ["Monday mornings", "Tuesday mornings", "Wednesday mornings", "Thursday mornings", "Friday mornings"]
    _, turn = counted(monkeypatch, days, [3, 9, 2, 8, 4], sql="SELECT d, COUNT(*) FROM chat_messages GROUP BY d")
    asyncio.run(ct.execute({"title": "Tuesday talks"}, turn, TODAY))
    assert turn.chart.kind == "ranked" and turn.chart.labels == days


def test_the_code_title_never_calls_an_old_or_short_bar_now(monkeypatch):
    week = ["2026-12-14", "2026-12-21", "2026-12-28"]
    _, turn = counted(monkeypatch, week, [12895, 9890, 30], date(2026, 12, 29), start="2026-12-14")
    assert turn.plain == "Messages peaked at 12,895 (Dec 14)"
    from report import market_data
    monkeypatch.setattr(market_data, "fetch_price_history", lambda s, a, b, i, adj: [
        {"date": f"2025-{m:02d}-01", "open": 100, "high": 130 if m == 2 else 110, "low": 90, "close": 105, "volume": 5}
        for m in range(1, 5)])
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "candles", "start": "2025-01-01", "end": "2025-04-30", "by": "month",
                            "data": [{"symbol": "NVDA"}]}, turn, TODAY))
    assert "$130" in turn.plain and "now" not in turn.plain


def test_no_fitted_line_reads_an_unfinished_month(monkeypatch):
    fits = []
    real = ct.cr.fit_line
    monkeypatch.setattr(ct.cr, "fit_line", lambda xs, ys: fits.append(list(ys)) or real(xs, ys))
    m = ["2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]
    for kind, args in (("scatter", {"more": [10, 12, 14, 16, 17], "labels": m}), ("line", {"trend": True})):
        counted(monkeypatch, m, [100, 120, 140, 160, 5], date(2026, 12, 2), kind=kind, **args)
    assert fits and all(len(f) == 4 for f in fits)


# --------------------------------------------------- the third code review

def test_repeated_words_do_not_hang_the_bot():
    import time
    t = time.perf_counter()
    for w in ("in 2026 ", "since october ", "by week, ", "no chart ", "dont show me the "):
        chart_request.changes((w * 60)[:290] + "x")
        chart_request.wanted((w * 80)[:500] + "x")
    assert time.perf_counter() - t < 1


@pytest.mark.parametrize("where,ok", [
    ("posted_at >= :start AND posted_at < '2026-10-01'", False), ("date(posted_at) >= '2026-10-01'", False),
    ("date(posted_at) = '2026-12-29'", True), ("expiry = '2026-12-18'", True), ("posted_at BETWEEN :start AND :end", True)])
def test_typed_dates(where, ok):
    assert bool(ct._TYPED_BOUND_RE.search(f"SELECT a, COUNT(*) FROM t WHERE {where} GROUP BY a")) is not ok


def test_expiries_are_not_posting_dates():
    assert not ct._by_posting("SELECT expiry, COUNT(*) FROM analyst_trades WHERE posted_at >= :start GROUP BY expiry")
    assert not ct._by_posting("SELECT strftime('%Y-%m', expiry) m, COUNT(*) FROM analyst_trades WHERE posted_at >= :start GROUP BY m")
    assert ct._by_posting("SELECT strftime('%Y-%m', posted_at) m, COUNT(*) FROM chat_messages GROUP BY m")
    assert ct._by_posting("SELECT m, COUNT(*) FROM (SELECT date(posted_at) m FROM chat_messages) GROUP BY m")


def test_a_scatter_of_two_short_months_still_draws(monkeypatch):
    counted(monkeypatch, ["2026-11", "2026-12"], [100, 5], date(2026, 12, 10), kind="scatter", start="2026-11-15",
            more=[10, 12], labels=["2026-11", "2026-12"])


def test_old_typed_values_are_not_now():
    turn = ct.Turn(wanted=True, evidence=lambda: "30 40 22")
    asyncio.run(ct.execute({"kind": "line", "labels": ["2026-02-02", "2026-02-09", "2026-02-16"],
                            "data": [{"name": "short interest", "values": [30, 40, 22]}]}, turn, TODAY))
    assert turn.plain == "Short interest peaked at 40 (week of Feb 9)"


def test_the_caption_of_candles_reads_the_wicks(monkeypatch):
    from report import market_data
    monkeypatch.setattr(market_data, "fetch_price_history", lambda s, a, b, i, adj: [
        {"date": f"2026-{m:02d}-01", "open": 100 + m, "high": 130 if m == 6 else 114, "low": 90 if m == 3 else 95, "close": 101 + m,
         "volume": 5} for m in range(1, 13)])
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "candles", "start": "2026-01-01", "by": "month", "data": [{"symbol": "NVDA"}]}, turn, TODAY))
    assert ct.caption(turn).endswith("The high was **$130** (Jun) and the low **$90** (Mar).")


# -------------------------------------------------- the fourth code review

NOTES = "SELECT strftime('%Y-%m', uploaded_at) m, {} n FROM pdf_files WHERE uploaded_at >= :start GROUP BY m"


@pytest.mark.parametrize("number,unit", [("COUNT(*)", None), ("SUM(cost)", "$")])
def test_an_open_month_is_no_low_whatever_is_counted(monkeypatch, number, unit):
    async def rows(q, start, end):
        return ["2026-09", "2026-10", "2026-11", "2026-12"], [("n", [500, 510, 520, 40])]
    monkeypatch.setattr(ct, "_query", rows)
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "bar", "start": "2026-09-01", "data": [
        {"name": "Notes", "sql": NOTES.format(number), **({"unit": unit} if unit else {})}]}, turn, date(2026, 12, 5)))
    assert turn.figures["series"][0]["lowest"][1] == 500


def test_a_top_three_has_no_zeros(monkeypatch):
    sql = "SELECT date(posted_at) d, COUNT(*) n FROM chat_messages WHERE posted_at >= :start GROUP BY d ORDER BY n DESC LIMIT {}"
    days = ["2026-12-01", "2026-12-03", "2026-12-09"]
    figs, _ = counted(monkeypatch, days, [900, 800, 700], sql=sql.format(3), start="2026-11-01")
    assert [p[1] for p in figs["series"][0]["points"]] == [900, 800, 700]
    figs, _ = counted(monkeypatch, days, [900, 800, 700], sql=sql.format(500), start="2026-11-01")
    assert 0 in [p[1] for p in figs["series"][0]["points"]]          # a limit it did not reach cuts nothing


def test_a_count_beside_an_older_series(monkeypatch):
    m = ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]
    figs, turn = counted(monkeypatch, m[2:], [12, 100, 110, 120, 130], start="2026-08-28", more=[1, 2, 3, 4, 5, 6, 7], labels=m)
    assert figs["first_period"].startswith("Aug is short") and turn.chart.series[0].values[:2] == [None, None]
    assert figs["series"][0]["lowest"] == ["Sep", 100]


def test_the_window_of_a_query():
    case = ("SELECT CASE WHEN posted_at >= '2026-06-01' THEN 'after' ELSE 'before' END w, COUNT(*) n FROM chat_messages "
            "WHERE posted_at >= :start GROUP BY w")
    assert ct._select_list(case)[0].startswith("CASE") and len(ct._select_list(case)) == 2
    inner = ("SELECT d, COUNT(*) FROM (SELECT date(posted_at) d, ROW_NUMBER() OVER (PARTITION BY author_id) r FROM "
             "chat_messages) WHERE r=1 GROUP BY d")
    assert ct._counts(inner)
    assert not ct._counts("SELECT d, SUM(n) OVER w FROM (SELECT date(posted_at) d, COUNT(*) n FROM t GROUP BY d) WINDOW w AS (ORDER BY d)")
    assert not ct._counts("WITH x AS (SELECT date(posted_at) d, COUNT(*) n FROM t GROUP BY d) SELECT d, SUM(n) OVER (ORDER BY d) FROM x")


def test_candles_are_prices_even_when_a_change_was_shown(monkeypatch):
    from report import market_data
    monkeypatch.setattr(market_data, "fetch_price_history", lambda s, a, b, i, adj: [
        {"date": f"2026-{m:02d}-01", "open": 100, "high": 130, "low": 90, "close": 101 + m, "volume": 5} for m in range(1, 13)])
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "candles", "start": "2026-01-01", "by": "month",
                            "data": [{"symbol": "NVDA", "show": "change"}]}, turn, TODAY))
    assert "$130" in turn.plain and "went from **$102**" in ct.caption(turn)


@pytest.mark.parametrize("said", ["don't send me charts like that", "don't give me a chart like last time, just tell me"])
def test_a_refusal_with_like_is_a_refusal(said):
    assert not chart_request.wanted(said) and not chart_request.changes(said)


def test_a_running_total_inside_a_with_has_no_zeros():
    for total in ("SUM(n)", "SUM(COUNT(*))", "SUM(COALESCE(n,0))"):
        assert not ct._counts(f"WITH t AS (SELECT m, {total} OVER (ORDER BY m) AS total FROM x) SELECT m, total FROM t")


def test_candles_of_two_stocks_compare_in_percent(monkeypatch):
    from report import market_data
    monkeypatch.setattr(market_data, "fetch_price_history", lambda s, a, b, i, adj: [
        {"date": f"2026-{m:02d}-01", "open": 100, "high": 130, "low": 90, "close": 101 + m, "volume": 5} for m in range(1, 13)])
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "candles", "start": "2026-01-01", "by": "month",
                            "data": [{"symbol": "NVDA"}, {"symbol": "MU"}]}, turn, TODAY))
    assert turn.png and all(s.unit == "%" for s in turn.chart.series)


# ------------------------------------------------------ the third live test

SQL = "SELECT strftime('%Y-%m', posted_at), COUNT(*) FROM chat_messages WHERE content LIKE '%bigger%' GROUP BY 1 ORDER BY 1"


def _market(monkeypatch, by="1mo"):
    from report import market_data
    asked = []

    def fetch(s, a, b, i, adj):
        asked.append((s, i))
        step = 7 if i == "1wk" else 1
        if i == "1mo":
            return [{"date": f"2026-{m:02d}-01", "open": 100, "high": 130, "low": 90, "close": 100 + m, "volume": 5} for m in range(5, 13)]
        d0 = date(2026, 9, 28)
        return [{"date": (d0 + ct.timedelta(days=k * step)).isoformat(), "open": 100, "high": 130, "low": 90, "close": 100 + k, "volume": 5}
                for k in range(0, 13 if step == 7 else 90)]
    monkeypatch.setattr(market_data, "fetch_price_history", fetch)
    return asked


def test_a_correlation_typed_out_from_the_last_chart_is_drawn(monkeypatch):
    """Five calls were refused: the count was copied by hand and the index typed."""
    async def rows(q, start, end):
        return ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"], [("n", [15, 27, 22, 31, 12, 21])]
    monkeypatch.setattr(ct, "_query", rows)
    asked = _market(monkeypatch)
    first = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "line", "start": "2026-07-01", "data": [{"name": "Mentions", "unit": "count", "sql": SQL}]}, first, TODAY))
    for labels in ({}, {"labels": ["Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], "invented": True, "source": "Yahoo"}):
        turn = ct.Turn(wanted=True, prior=ct.stored(first), question="Now correlate that with the sp500 same timeframe")
        out = asyncio.run(ct.execute({"kind": "line", "correlate": True, "start": "2026-07-01", "end": "2026-12-31", "data": [
            {"name": "Mentions", "unit": "count", "values": [15, 27, 22, 31, 12, 21]},
            {"name": "S&P 500 Change %", "unit": "%", "values": [-0.13, 2.62, -0.45, -0.93, -3.1, -0.3]}], **labels}, turn, TODAY))
        assert out["status"] == "ok", out
        assert turn.figures["correlation"]["n"] >= 5 and asked[-1][0] == "^GSPC"
        assert turn.spec["data"][0]["sql"] == SQL and turn.spec["data"][1] == {"symbol": "^GSPC"}


def test_a_typed_series_that_copies_nothing_is_still_checked():
    turn = ct.Turn(wanted=True)
    out = asyncio.run(ct.execute({"kind": "line", "labels": ["2024", "2025"], "data": [{"name": "Tacos", "values": [3, 9]}]}, turn, TODAY))
    assert out["status"] == "error" and not turn.png


@pytest.mark.parametrize("said,by", [("now just since october, weekly", "week"), ("chart it by month", "month"),
                                     ("daily candles please", "day"), ("chart NVDA this year", ""),
                                     ("weekly or monthly", ""), ("Do it from January to December", "")])
def test_the_bar_size_the_asker_named(said, by):
    assert ct._bar_asked(said) == by


def test_weekly_is_drawn_weekly(monkeypatch):
    _market(monkeypatch)
    turn = ct.Turn(wanted=True, question="now just since october, weekly")
    asyncio.run(ct.execute({"kind": "candles", "start": "2026-10-01", "data": [{"symbol": "NVDA"}]}, turn, TODAY))
    assert turn.figures["by"] == "week" and turn.spec["by"] == "week"


def test_long_bar_names_are_whole(monkeypatch):
    from report import chart_render as cr
    said = []
    real = cr._Pen.text
    monkeypatch.setattr(cr._Pen, "text", lambda self, x, y, t, *a, **k: (said.append(t), real(self, x, y, t, *a, **k))[1])
    names = ["Buying weekly lottos near resistance", "Holding past theta death", "Averaging down on a red day", "Closing right before the rip"]
    cr.render(cr.Chart(kind="ranked", title="t", subtitle="", labels=names, series=[cr.Series("Share", [48, 27, 15, 10], "%")],
                       notes=[], stat="", footer=""))
    assert "\u2026" not in "".join(said) and all(set(n.split()) <= set(" ".join(said).split()) for n in names)


# ------------------------------------- the code review of the code-written words

def test_a_zero_in_the_turn_vouches_for_nothing():
    with pytest.raises(ct.ChartError):
        ct._check_typed("Micron revenue", ["FY24", "FY25"], [812345, 4.7], False, "SPY 0% change")
    with pytest.raises(ct.ChartError):
        ct._check_typed("Subscribers", ["a", "b"], [25e6, 12e6], False, "on Nov 25, 12 people")
    with pytest.raises(ct.ChartError):
        ct._check_typed("Micron revenue", ["FY24", "FY25"], [812345, 4.7], False, "SPY 0% change, 812,000 shares")


@pytest.mark.parametrize("q,more", [
    ("chart MU, is it a buy here?", True), ("analyze MU technicals and graph it", True), ("chart MU, when does it report", True),
    ("Do it from January to December", False), ("can you chart MU since october", False), ("can we get a chart of NVDA this year", False),
    ("can i see NVDA vs BTC on a graph", False), ("chart our net worth", False), ("add NVDA and SMH to it", False),
    ("who posts the most in here? put the top 10 on a graph", False), ("how much are tits these days?  show me a chart over past ten years", False)])
def test_what_is_asked_beside_the_chart(q, more):
    turn = drawn()
    turn.question = q
    answer, labels = cw.words("It trades at 9x earnings.", turn, settled="It trades at 9x earnings.")
    assert ("9x" in answer) is more and (labels == ["chart-words:with-answer"]) is more
    turn.question, turn.wanted = "look at MU", False
    assert "9x" in cw.words("It trades at 9x earnings.", turn, settled="It trades at 9x earnings.")[0]


@pytest.mark.parametrize("name,sub,title,extra,k", [
    ("MSFT revenue", "in billions USD", "", {}, 1e9), ("Revenue ($M)", "", "", {}, 1e6), ("Kloh account", "", "Kloh's road to a million", {}, 1),
    ("Kloh account", "in millions", "", {"invented": True}, 1), ("Sales", "Six months of sales", "", {}, 1)])
def test_only_a_unit_scales_the_money(name, sub, title, extra, k):
    got = ct._in_dollars({"data": [{"name": name, "unit": "$", "values": [5, 20]}], "subtitle": sub, "title": title, **extra})
    assert (got["data"][0]["values"] if got.get("data") else None) == [5 * k, 20 * k]


@pytest.mark.parametrize("labels,yes", [
    (["Q4 FY25", "Q1 FY26", "Q2 FY26"], True), (["Q2 FY26", "Q1 FY26", "Q4 FY25"], False), (["2017", "2018"], True),
    (["Nov", "Dec", "Jan"], True), (["Dec", "Nov"], False), (["Q1 2025", "Q2 2025"], True), (["Oct '25", "Jan '26"], True), (["BK", "Abe"], False)])
def test_quarters_are_a_time_order_only_oldest_first(labels, yes):
    rows = [{"name": "n", "unit": "", "points": [[x, i] for i, x in enumerate(labels)]}]
    assert cw.ordered(rows, {"kind": "bar"}) is yes and not cw.ordered(rows, {"kind": "ranked"})


def test_months_to_come_are_not_zeros(monkeypatch):
    names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    figs, turn = counted(monkeypatch, names, [4, 5, 6, 7, 8, 7, 15, 27, 9, 0, 0, 0], date(2026, 9, 10), start="2026-01-01",
                         end="2026-12-31", kind="line", sql="SELECT m, COUNT(c.id) FROM months LEFT JOIN chat_messages c GROUP BY m")
    assert figs["series"][0]["last"] == ["Sep", 9] and "Sep is not over yet." in said(turn) and "low of **4** in Jan" in said(turn)


def test_a_long_leaderboard_names_its_leader(monkeypatch):
    async def rows(q, start, end):
        return [f"m{i}" for i in range(70)], [("n", [70 - i for i in range(70)])]
    monkeypatch.setattr(ct, "_query", rows)
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "ranked", "data": [{"name": "Messages", "sql": "SELECT a, COUNT(*) FROM chat_messages GROUP BY a"}]}, turn, TODAY))
    assert said(turn) == "**m0** leads with **70**, then m1 at 69 and m2 at 68."


def test_a_late_listing_is_not_measured_from_the_start(monkeypatch):
    from report import market_data
    d0 = date(2026, 6, 15)
    bars = [{"date": (d0 + ct.timedelta(days=i)).isoformat(), "open": 40, "high": 60, "low": 30, "close": 40 + i, "volume": 5} for i in range(9)]
    monkeypatch.setattr(market_data, "fetch_price_history", lambda s, a, b, i, adj: [x for x in bars if a <= x["date"] <= (b or "9")] or None)
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "line", "start": "2026-01-01", "by": "day", "data": [{"symbol": "IPOX", "show": "change"}]}, turn, TODAY))
    assert "since Jun 15" in said(turn) and "Jan 1" not in said(turn) + turn.chart.subtitle


def test_an_unfinished_month_of_money_is_no_fall(monkeypatch):
    figs, turn = counted(monkeypatch, ["2026-10", "2026-11", "2026-12"], [100000, 120000, 5000], date(2026, 12, 5), start="2026-10-01",
                         data=[{"name": "Premium", "unit": "$", "sql": "SELECT strftime('%Y-%m', posted_at) m, SUM(cost) n FROM t WHERE posted_at >= :start GROUP BY m"}])
    assert "to **$120,000** (Nov), up **20%**" in said(turn) and "Dec is not over yet." in said(turn)
    figs, turn = counted(monkeypatch, ["2026-10", "2026-11", "2026-12"], [5, 5, 2], date(2026, 12, 5), start="2026-10-01")
    assert "stayed at **5** through Nov. Dec is not over yet." in said(turn)


def test_a_joke_chart_with_no_reply_has_a_caption():
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "bar", "labels": ["Cope", "Hope"], "invented": True, "title": "Portfolio mix",
                            "data": [{"name": "Share", "values": [90, 10], "unit": "%"}]}, turn, TODAY))
    assert ct.caption(turn) == "Portfolio mix. Numbers invented for the bit."


@pytest.mark.parametrize("line", ["Congrats <@123456789012345678>, you own this mess.", "Diamond_hands is cooked.",
                                  "Your 401k called, it wants a divorce.", "0DTE is a lifestyle."])
def test_digits_that_claim_nothing(line):
    assert cw.joke(line) == line


def test_people_counted_each_month_have_no_total(monkeypatch):
    figs, turn = counted(monkeypatch, ["2026-09", "2026-10", "2026-11"], [40, 42, 38], start="2026-09-01", end="2026-11-30",
                         sql="SELECT strftime('%Y-%m', posted_at) m, COUNT(DISTINCT author_id) n FROM chat_messages WHERE posted_at BETWEEN :start AND :end GROUP BY m")
    assert said(turn) == "**Messages** peaked at **42** in Oct, with a low of **38** in Nov."


@pytest.mark.parametrize("line,kept", [
    ("SpaceX is private, so this is RKLB", True), ("I left out the S&P 500 because only four fit.", True),
    ("Gold is out because it crashed", False)])
def test_what_the_chart_leaves_out_is_said(line, kept):
    turn = drawn(caveat=line)
    assert (line.rstrip(".") + "." in said(turn)) is kept


def test_a_member_named_mark_is_no_month():
    assert ct._dated_months(["Mark", "Marcus"], "2026-01-01", "", TODAY) == ["Mark", "Marcus"]
    assert ct._dated_months(["May"], "2026-01-01", "", TODAY) == ["May"] and not cw._when("Mark")


def test_dollars_beside_each_other_share_a_scale():
    d = lambda name, v: {"name": name, "unit": "$", "values": v}
    got = ct._in_dollars({"data": [d("Revenue ($B)", [92.3, 95.1]), d("Net income", [20.1, 22.4]), d("EPS", [3.1, 3.2])]})["data"]
    assert [x["values"][0] for x in got] == [92.3e9, 20.1e9, 3.1]


def test_the_names_of_the_bars_are_read_for_harm():
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "bar", "labels": ["Buy a van", "Second step"], "invented": True, "title": "x",
                            "data": [{"name": "Fun", "values": [90, 10]}]}, turn, TODAY))
    assert "Buy a van" in ct.shown_text(turn)
    assert "Oct" not in ct.shown_text(drawn())


def test_who_lost_most_comes_first(monkeypatch):
    async def rows(q, start, end):
        return ["C", "A", "B"], [("n", [-5, -80, -20])]
    monkeypatch.setattr(ct, "_query", rows)
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "ranked", "data": [{"name": "Loss", "unit": "%", "sql": "SELECT a, MIN(gain) FROM analyst_trades GROUP BY a"}]}, turn, TODAY))
    assert turn.chart.labels == ["A", "B", "C"] and turn.chart.title == "A is lowest at -80%"
    assert said(turn) == "**A** is lowest at **-80%**, then B at -20% and C at -5%."


@pytest.mark.parametrize("line", ["Somebody shut Abe up.", "Man needs to calm down.", "Pull up a chair, Abe is typing.",
                                  "Everything but the kitchen sink.", "Drop the phone and go outside."])
def test_an_idiom_is_no_direction(line):
    assert cw.joke(line) == line


def test_an_answer_with_a_figure_survives_and_a_story_about_the_chart_does_not():
    turn = drawn()
    turn.question = "chart MU and what's its P/E"
    text = "MU trades at 14 times earnings. Crypto got dragged straight down all half. Seek help."
    assert cw.words(text, turn, settled=text)[0] == said(turn) + "\n\nMU trades at 14 times earnings. Seek help."


def test_one_price_is_measured_from_the_close_before(monkeypatch):
    from report import market_data
    bar = lambda d, c: {"date": d, "open": c, "high": c, "low": c, "close": c, "volume": 1}
    monkeypatch.setattr(market_data, "fetch_price_history", lambda s, a, b, i, adj: [
        bar("2026-06-01", 100.0), bar("2026-07-01", 120.0), bar("2026-08-01", 125.0), bar("2026-09-01", 130.0)])
    for symbols in (["MU"], ["MU", "NVDA"]):
        turn = ct.Turn(wanted=True)
        asyncio.run(ct.execute({"kind": "line", "start": "2026-07-01", "end": "2026-09-30", "by": "month",
                                "data": [{"symbol": x} for x in symbols]}, turn, TODAY))
        assert "**MU** was up **30%**" in said(turn)
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "line", "start": "2026-07-01", "end": "2026-09-30", "by": "month", "data": [{"symbol": "MU"}]}, turn, TODAY))
    assert said(turn).startswith("**MU** was up **30%** from Jul 1 to Sep, from **$100** to **$130**.")


def test_the_title_and_the_facts_read_quarters_alike():
    turn = ct.Turn(wanted=True, evidence=lambda: "70.1 76.4 90.4 80.3")
    out = asyncio.run(ct.execute({"labels": ["Q1 FY26", "Q2 FY26", "Q3 FY26", "Q4 FY26"], "data": [
        {"name": "MSFT revenue ($B)", "unit": "$", "values": [70.1, 76.4, 90.4, 80.3]},]}, turn, TODAY))
    assert turn.chart.title == "MSFT revenue peaked at $90.4B in Q3 FY26" and out["posted_by_the_system"] == said(turn)
    assert "went from" in said(turn)


def test_a_figure_per_user_is_not_in_billions():
    d = lambda name, v: {"name": name, "unit": "$", "values": v}
    got = ct._in_dollars({"data": [d("Revenue ($B)", [35.6]), d("Revenue per user", [11.2]), d("Average order", [9])]})["data"]
    assert [x["values"][0] for x in got] == [35.6e9, 11.2, 9]


def test_one_scale_for_revenue_and_income_in_millions():
    d = lambda name, v: {"name": name, "unit": "$", "values": v}
    got = ct._in_dollars({"data": [d("Revenue ($M)", [26974, 130497]), d("Net income ($M)", [4368, 72880])]})["data"]
    assert [x["values"][1] for x in got] == [130497e6, 72880e6]


def test_a_yield_moves_in_points():
    r = {"name": "10-year yield", "unit": "%", "first": ["Jan 1", 4.0], "last": ["Dec 30", 4.5], "highest": ["Dec 30", 4.5],
         "lowest": ["Jan 1", 4.0], "base": 4.0, "change_first_to_last_pct": 12.5}
    for since in ("Jan 1", ""):
        assert "12.5" not in cw._row(r, "day", since=since) and "**4.5%**" in cw._row(r, "day", since=since)


def test_nothing_is_posted_twice():
    turn = drawn(caveat="SpaceX is private, so this is RKLB")
    assert cw.words(ct.caption(turn), turn) == (said(turn), ["chart-words:facts-only"])
    turn.question = "chart MU and what's its P/E"
    line = "→ No message will come from me. Set an alert."
    got = cw.words(f"{line}\n\nIt trades at 9x.", turn, settled=f"{line}\n\nIt trades at 9x.", posted=[line])[0]
    assert got == f"{line}\n\n{said(turn)}\n\nIt trades at 9x."
