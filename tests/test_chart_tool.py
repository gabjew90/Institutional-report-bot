"""draw_chart (discord_bot/chart_tool.py, report/chart_render.py, 2026-12-30)."""
import asyncio
import io
from datetime import date

import pytest
from PIL import Image

import db
from discord_bot import chart_tool as ct
from discord_bot import follow_up
from report import chart_render as cr
from report import market_data

TODAY = date(2026, 12, 30)
# S&P 500 month ends of 2026, from Yahoo. The chart of 2026-12-30 00:17 UTC
# had 6,910.5, 7,120.2 and 7,310.8 for July, August and September.
CLOSES = {"2026-06": 7400.0, "2026-07": 7489.72, "2026-08": 7686.14, "2026-09": 7651.54, "2026-10": 7580.07,
          "2026-11": 7344.73, "2026-12": 7393.4}
COUNTS = [667, 890, 604, 926, 776, 483]
MONTHS = ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]


def run(args, turn=None, **kw):
    turn = turn or ct.Turn(wanted=True, **kw)
    return asyncio.run(ct.execute(args, turn, TODAY)), turn


@pytest.fixture
def prices(monkeypatch):
    asked = []

    def fetch(symbol, first, stop, interval, adjust):
        asked.append((symbol, first, interval, adjust))
        return [{"date": f"{m}-01", "open": c - 50, "high": c + 90, "low": c - 90, "close": c, "volume": 10}
                for m, c in CLOSES.items() if m >= first[:7]]
    monkeypatch.setattr(market_data, "fetch_price_history", fetch)
    return asked


@pytest.fixture
def messages(tmp_path, monkeypatch):
    monkeypatch.setattr(db.settings, "db_path", str(tmp_path / "t.db"))
    db.reset_connections()
    conn = db.get_connection()
    n = 0
    for day, word, k in (("2026-01-10", "moon", 4), ("2026-09-10", "moon", 2), ("2026-11-10", "moon", 3),
                         ("2026-12-30", "moon", 1), ("2026-12-02", "rug", 9)):
        for _ in range(k):
            n += 1
            conn.execute("INSERT INTO chat_messages (discord_message_id, channel_id, channel_name, author_id, content, "
                         "posted_at) VALUES (?, 1, 'stocks', 7, ?, ?)", (n, word, f"{day}T15:00:00"))
    conn.commit()
    yield conn
    db.reset_connections()


MOON = {"name": "moon", "sql": "SELECT strftime('%Y-%m', posted_at) AS m, COUNT(*) AS n FROM chat_messages "
                               "WHERE content = 'moon' AND posted_at BETWEEN :start AND ':end' GROUP BY m"}


def points(turn, i=0):
    return [tuple(p) for p in turn.figures["series"][i]["points"]]


# ---------------------------------------------------------------- the data

def test_the_correlation_is_computed_from_fetched_closes(prices):
    out, turn = run({"kind": "bar", "labels": MONTHS, "correlate": True, "data": [
        {"name": "Messages", "values": COUNTS}, {"name": "S&P 500", "symbol": "SPX"}]}, evidence=lambda: str(COUNTS))
    assert out["status"] == "ok"
    assert [v for _, v in points(turn, 1)] == [CLOSES[m] for m in MONTHS]
    assert turn.figures["correlation"] == {"r": 0.4, "n": 6}       # the bot had posted 0.14
    assert prices[0][0] == "^GSPC" and prices[0][3] is False


@pytest.mark.parametrize("invented", [False, True])
def test_an_index_over_dates_is_never_typed(invented):
    out, turn = run({"kind": "line", "labels": ["Jul 2026", "Aug 2026", "Sep 2026"], "invented": invented,
                     "data": [{"name": "S&P 500 close", "values": [6910.5, 7120.2, 7310.8]}]})
    assert out["status"] == "error" and "symbol" in out["error"] and turn.png is None


def test_a_projection_may_be_typed():
    assert not ct.is_market_history("S&P 500 target", ["2027", "2028", "2029"])
    assert not ct.is_market_history("Hours worked", ["Jul", "Aug", "Sep"])
    assert ct.is_market_history("$MU", ["Jul", "Aug", "Sep"])


def test_values_nobody_saw_are_refused_unless_they_are_a_joke_or_sourced():
    call = {"kind": "bar", "labels": ["Before", "After"], "data": [{"name": "IQ", "values": [104, 71]}]}
    out, turn = run(call, evidence=lambda: "nothing")
    assert out["status"] == "error" and "2 of the 2" in out["error"] and turn.failed == "call"
    assert "104" not in out["error"]         # or the same call would find its own values in the evidence
    out, turn = run({**call, "invented": True, "title": "Chat costs 33 points of IQ"}, evidence=lambda: "nothing")
    assert out["status"] == "ok" and "left_off" not in out
    assert turn.png and turn.spec["invented"]
    out, turn = run({**call, "source": "Fed SCF"}, evidence=lambda: "nothing")
    # the publisher is the model's word alone, so the image does not carry its name
    assert out["sources"] == [ct.UNVERIFIED] and any("credit no publisher" in x for x in out["reading"])
    out, turn = run({**call, "source": "Fed SCF"}, evidence=lambda: "104 and 71")
    assert out["sources"] == ["Fed SCF"]


def test_a_new_range_runs_the_same_query(messages):
    """2026-12-30 00:19: "Do it from January to December" counted other words."""
    out, first = run({"kind": "bar", "data": [MOON], "start": "2026-09-01", "title": "Moon talk", "by": "month"})
    assert points(first) == [("Sep", 2.0), ("Oct", 0), ("Nov", 3.0), ("Dec", 1.0)]    # a month without one is a zero
    prior = ct.stored(first)
    out, second = run({"start": "2026-01-01"}, prior=prior)
    assert second.spec["data"] == prior["spec"]["data"]
    assert dict(points(second)) | {"Jan": 4.0, "Sep": 2.0} == dict(points(second)) and len(points(second)) == 12
    assert "title" not in second.spec                       # the old finding was about the old dates


def test_a_series_is_added_beside_the_last_one(messages, prices):
    _, first = run({"kind": "bar", "data": [MOON], "start": "2026-09-01", "by": "month"})
    out, second = run({"data": [{"name": "S&P 500", "symbol": "^GSPC"}], "add": True, "correlate": True},
                      prior=ct.stored(first))
    assert [s["name"] for s in second.figures["series"]] == ["moon", "S&P 500"]
    assert points(second) == points(first)
    assert second.figures["correlation"]["n"] == 4


def test_the_channels_last_chart_is_dropped_for_a_new_subject():
    base = {"data": [MOON], "start": "2026-09-01", "by": "month", "kind": "bar", "title": "x"}
    new = {"data": [{"symbol": "MU"}]}
    assert ct.merged(new, base, loose=True) == new
    assert ct.merged(new, base)["start"] == "2026-09-01"


def test_the_query_errors_reach_the_model(messages, monkeypatch):
    out, _ = run({"kind": "bar", "data": [{"name": "x", "sql": MOON["sql"]}]})
    assert ":start" in out["error"]
    out, _ = run({"kind": "bar", "data": [MOON], "start": "2020-01-01", "end": "2020-02-01"})
    assert "no rows" in out["error"]
    out, _ = run({"kind": "bar", "data": [MOON], "start": "2026-01-01"}, chat_ok=False)
    assert "not a source" in out["error"]

    async def cut(args):
        return {"status": "ok", "rows": [{"a": "x", "b": 1}], "columns": ["a", "b"], "truncated": True}
    from discord_bot import ask_tools
    monkeypatch.setattr(ask_tools, "_execute_query_data", cut)
    out, _ = run({"kind": "bar", "data": [{"name": "x", "sql": "SELECT a, b FROM t"}]})
    assert "more rows" in out["error"]


def test_no_price_history_draws_nothing(monkeypatch):
    monkeypatch.setattr(market_data, "fetch_price_history", lambda *a: [])
    out, turn = run({"kind": "candles", "data": [{"symbol": "ZZZZ"}]})
    assert out["status"] == "error" and "never fill it" in out["error"] and turn.png is None


def test_several_symbols_are_compared_by_change(prices):
    out, turn = run({"kind": "line", "data": [{"symbol": "MU"}, {"symbol": "NVDA"}], "start": "2026-07-01",
                     "by": "month"})
    assert turn.figures["series"][0]["unit"] == "%"
    assert turn.figures["series"][0]["first"] == ["Jul", 1.21]      # against June's close


# ---------------------------------------------------------------- the words

def test_a_title_quotes_only_the_charts_figures(prices):
    call = {"kind": "line", "data": [{"symbol": "MU"}], "start": "2026-07-01", "by": "month"}
    out, turn = run(call)
    out, turn = run({"title": "MU up 300%"}, turn)
    assert "the title" in out["left_off"] and "300" not in out["left_off"] and turn.png
    assert "title" not in turn.spec and "300" not in turn.chart.title
    for good in ("S&P 500 members since July 2026", "MU topped at $7,686 in August", "Down 1.3% in six months"):
        _, turn = run(call)
        out, _ = run({"title": good}, turn)
        assert "left_off" not in out, good


def test_a_note_with_a_wrong_figure_is_left_off(prices):
    call = {"kind": "line", "data": [{"symbol": "MU"}], "start": "2026-07-01", "by": "month"}
    res = asyncio.run(ct.resolve(call, "", TODAY))
    ok, bad = ct._notes({"notes": [{"at": "max", "text": "Everyone bought here"}, {"at": "Nov", "text": "$9,999"},
                                   {"at": "Smarch", "text": "nope"}]}, res, "7686.14")
    assert ok == [(1, "Everyone bought here")] and bad == ["$9,999"]


def test_the_text_under_the_chart(prices):
    call = {"kind": "line", "data": [{"name": "MU", "symbol": "MU"}], "start": "2026-07-01", "by": "month"}
    _, turn = run(call)
    seen = str(turn.figures)
    joke = "→ It topped at $7,686.14. Skill issue."
    assert ct.settle(joke, turn, seen) == (joke, "")
    text, label = ct.settle("→ It made 412% this week.", turn, seen)
    assert label == "chart-text:caption" and "7,686" in text and "412" not in text
    assert ct.caption(None) == "" and ct.settle("x", ct.Turn(), "") == ("x", "")


def test_the_calls_are_limited(prices):
    turn = ct.Turn(wanted=True)
    for _ in range(ct.MAX_CALLS):
        run({"kind": "line", "data": [{"symbol": "MU"}]}, turn)
    out, _ = run({"kind": "line", "data": [{"symbol": "MU"}]}, turn)
    assert out["next"].startswith("No more drawing")


# ---------------------------------------------------------------- the store

def test_the_answer_keeps_its_chart_and_the_channel_finds_it(messages, prices):
    _, turn = run({"kind": "bar", "data": [MOON], "start": "2026-09-01", "by": "month"})
    db.record_ask_bot_answer(asker_user_id=7, channel_id=1, question="q", answer="a", turn={"chart": ct.kept(turn)})
    db.record_ask_bot_answer(asker_user_id=7, channel_id=1, question="q", answer="b", turn={"shape": "news_event"})
    assert db.recent_chart(1)["spec"]["data"] == [MOON]
    assert db.recent_chart(2) is None
    # a reply that draws nothing still carries the chart it was about
    assert ct.kept(ct.Turn(prior={"spec": 1})) == {"spec": 1}
    assert ct.kept(ct.Turn(prior={"spec": 1}, loose=True)) is None


# ---------------------------------------------------------------- the picture

def _pic(**kw):
    im = Image.open(io.BytesIO(cr.render(cr.Chart(footer="Yahoo Finance. Dec 30, 2026", **kw))))
    assert im.size == (1200, 960)
    return im


@pytest.mark.parametrize("kind", cr.KINDS)
def test_every_form_draws_awkward_data(kind):
    labels = [f"A rather long label number {i}" for i in range(9)]
    vals = [0, None, -40.5, 3, 3, 1e9, 2, 1, 0]
    two = [cr.Series("One with a very long name indeed", vals, "$", "a"), cr.Series("Two", vals[::-1], "%", "b")]
    bars = [{"open": 1, "high": 3, "low": 1, "close": 2, "volume": 0}, {"open": 2, "high": 2, "low": 2, "close": 2,
                                                                      "volume": None}]
    _pic(kind=kind, title="A title that runs much longer than any title should and has to wrap somewhere sensible",
         subtitle="s" * 200, labels=labels if kind != "candles" else ["Mon", "Tue"],
         series=two if kind in ("bar", "line", "scatter") else [cr.Series("One", vals if kind != "candles" else [2, 2])],
         candles=bars if kind == "candles" else [], notes=[(0, "note")], trend=True, log=False)


def test_one_point_and_all_zero_draw():
    _pic(kind="bar", title="One", labels=["a"], series=[cr.Series("x", [0])])
    _pic(kind="line", title="Flat", labels=["a", "b"], series=[cr.Series("x", [5, 5])])


# ---------------------------------------------------------------- dates

@pytest.mark.parametrize("labels,by", [
    (["2026-07", "2026-08"], "month"), (["2024", "2025"], "year"), (["2026-12-28", "2026-12-29"], "day"),
    (["2026-12-07", "2026-12-14", "2026-12-21"], "week"), (["Kyle", "BK"], ""), ([], "")])
def test_the_bucket_is_read_from_the_labels(labels, by):
    assert ct.guess_by(labels) == by


def test_a_month_still_running_is_marked(prices):
    res = asyncio.run(ct.resolve({"kind": "line", "data": [{"symbol": "MU"}], "start": "2026-07-01", "by": "month"},
                                 "", TODAY))
    assert res["partial"] == "2026-12" and ct.footer(res, TODAY) == "Yahoo Finance. Through Dec 30, 2026"


# ---------------------------------------------------------------- the review of 2026-12-30

def _sql(fmt, extra=""):
    return {"name": "moon", "sql": f"SELECT strftime('{fmt}', posted_at) AS p, COUNT(*) AS n FROM chat_messages "
                                   f"WHERE content = 'moon' {extra} GROUP BY p"}


def test_monthly_rows_are_never_shown_as_weeks(messages):
    """A reply "do it weekly" over a query grouped by month had drawn July to
    December as six weeks of February and March."""
    _, first = run({"kind": "bar", "data": [_sql("%Y-%m")]})
    out, _ = run({"by": "week"}, prior=ct.stored(first))
    assert out["status"] == "error" and "grouped by week" in out["error"]
    out, turn = run({"by": "week", "data": [_sql("%Y-%W")]}, prior=ct.stored(first))
    assert out["status"] == "ok" and turn.figures["by"] == "week" and turn.figures["series"][0]["total"] == 10


def test_week_labels_are_read_from_the_query():
    assert ct._own_bucket(["2026-01", "2026-12"], "strftime('%Y-%W', posted_at)") == "week"
    assert ct._own_bucket(["2026-01", "2026-12"], "strftime('%Y-%m', posted_at)") == "month"
    assert ct._own_bucket(["2026-01-05", "2026-02-09"], "date(posted_at)") == "day"
    assert ct._own_bucket(["Kyle", "BK"], "author_id") == ""


def test_a_ranking_replaces_a_monthly_chart(messages):
    _, first = run({"kind": "bar", "data": [MOON], "start": "2026-01-01", "by": "month"})
    who = {"name": "moon", "sql": "SELECT content, COUNT(*) FROM chat_messages GROUP BY content"}
    out, turn = run({"kind": "ranked", "data": [who]}, prior=ct.stored(first))
    assert out["drawn"] == "ranked" and points(turn) == [("moon", 10.0), ("rug", 9.0)]
    out, _ = run({"kind": "ranked", "data": [who], "by": "month"}, prior=ct.stored(first))
    assert out["status"] == "ok"
    out, _ = run({"kind": "bar", "by": "month", "invented": True, "labels": ["Jan", "Feb"],
                  "data": [{"name": "Brain cells", "values": [9, 2]}]})
    assert out["status"] == "ok"


def test_a_rate_is_neither_filled_nor_summed(messages):
    rate = {"name": "rate", "unit": "%", "sql": "SELECT strftime('%Y-%m', posted_at) AS m, 100.0*SUM(content='moon')/"
                                                "COUNT(*) AS r FROM chat_messages WHERE posted_at >= :start GROUP BY m"}
    _, turn = run({"kind": "line", "data": [rate], "start": "2026-01-01"})
    assert len(points(turn)) == 4 and turn.figures["series"][0]["lowest"] == ["Dec", 10.0]
    daily = {**rate, "sql": rate["sql"].replace("%Y-%m", "%Y-%m-%d")}
    out, _ = run({"kind": "line", "data": [daily], "start": "2026-01-01", "by": "month"})
    assert "several rows" in out["error"]
    out, turn = run({"kind": "bar", "data": [_sql("%Y-%m-%d")], "by": "month"})     # a count adds up
    assert turn.figures["series"][0]["total"] == 10 and turn.figures["by"] == "month"


def test_the_bar_fits_the_window_and_nothing_is_cut():
    assert ct._range_bars("2020-02-01", "2020-04-30", TODAY, "") == "day"
    assert ct._range_bars("2020-02-01", "", TODAY, "day") == "week"
    assert ct._range_bars("1950-01-01", "", TODAY, "week") == "year"


def test_a_long_bar_chart_becomes_a_ranking_in_order():
    n = 60
    call = {"kind": "bar", "labels": [f"T{i}" for i in range(n)], "invented": True,
            "data": [{"name": "x", "values": list(range(n))}]}
    out, turn = run(call)
    assert out["drawn"] == "ranked" and points(turn)[0] == ("T59", 59.0)


def test_five_series_are_refused_aloud_and_four_drawn(prices):
    five = [{"symbol": x} for x in ("MU", "NVDA", "AMD", "INTC", "AVGO")]
    out, _ = run({"kind": "line", "data": five})
    assert "at most 4" in out["error"]
    out, turn = run({"kind": "line", "data": five[:4]})
    assert len(turn.figures["series"]) == 4


def test_a_coin_is_the_coin(prices):
    out, turn = run({"kind": "line", "data": [{"symbol": "BTC"}]})
    assert prices[-1][0] == "BTC-USD" and turn.figures["series"][0]["name"] == "Bitcoin"


def test_a_companys_figures_may_be_typed_when_seen():
    call = {"kind": "bar", "labels": ["2024", "2025", "2026"], "data": [{"name": "NVDA revenue", "values": [61, 130, 216]}]}
    out, _ = run(call, evidence=lambda: "revenue 61 130 216")
    assert out["status"] == "ok"
    assert ct.is_market_history("NVDA close", ["2024", "2025"])


def test_refused_values_do_not_become_their_own_source():
    turn = ct.Turn(wanted=True)
    said = []
    turn.evidence = lambda: "\n".join(said)
    call = {"kind": "bar", "labels": ["A", "B"], "data": [{"name": "Rate", "values": [41.7, 33.2]}]}
    for _ in range(2):
        out, _ = run(call, turn)
        said.append(str(out))
        assert out["status"] == "error"


def test_an_invented_chart_is_no_source_for_the_next():
    joke = {"kind": "bar", "labels": ["A", "B"], "invented": True, "data": [{"name": "Rate", "values": [41.7, 33.2]}]}
    _, first = run(joke)
    prior = ct.stored(first)
    turn = ct.Turn(wanted=True, prior=prior, evidence=lambda: ct.earlier_note(prior))
    out, _ = run({"data": [{"name": "Real rate", "values": [41.7, 33.2]}], "labels": ["A", "B"]}, turn)
    assert out["status"] == "error"


def test_the_end_can_be_moved_to_today():
    base = {"data": [MOON], "start": "2026-01-01", "end": "2026-06-30"}
    assert ct._iso(ct.merged({"end": "today"}, base)["end"]) == ""
    assert "end" not in ct.merged({"start": "2026-08-01"}, base)


def test_a_reply_under_a_stock_chart_knows_the_stock(prices):
    _, turn = run({"kind": "line", "data": [{"symbol": "MU"}, {"symbol": "^GSPC"}]})
    assert follow_up.record("Chart MU", {"chart": turn}, [])["tickers"] == ["MU"]


@pytest.mark.parametrize("vals,unit", [([4.0, 4.05, 4.1, 4.15, 4.2], "%"), ([0.05, 0.055, 0.06, 0.065, 0.07], "$"),
                                       ([1e-5, 1.1e-5, 1.2e-5], "$"), ([0, 25, 50], "%"), ([0, 5000, 10000], "")])
def test_axis_labels_are_all_different(vals, unit):
    text = cr._tick_text(vals, unit)
    assert len(set(text)) == len(vals)


def test_a_yield_keeps_its_basis_points():
    assert cr.num(5.06, "%") == "5.06%" and cr.num(4.2, "%") == "4.2%" and cr.num(12.34, "%") == "12.3%"


def test_one_price_is_not_a_chart(monkeypatch):
    async def one(symbol, start, end, by):
        return {"symbol": symbol, "bars": {"2026-12-30": {"open": 1, "high": 1, "low": 1, "close": 1}}, "base": None}
    monkeypatch.setattr(ct, "_price", one)
    out, turn = run({"kind": "line", "data": [{"symbol": "TON"}]})
    assert "single price" in out["error"] and turn.failed == "data" and not turn.png


def test_date_words_in_the_filter_do_not_name_the_bar(messages):
    q = {"name": "m", "sql": "SELECT date(posted_at) AS d, COUNT(*) FROM chat_messages "
                             "WHERE posted_at >= date(:start,'start of month') GROUP BY d"}
    assert ct._own_bucket(["2026-12-01", "2026-12-08"], q["sql"]) == "day"
    assert ct._own_bucket(["2026-12-01"], "SELECT strftime('%Y-%m-01', posted_at), COUNT(*) FROM t") == "month"
    assert ct._own_bucket(["2026-12-07"], "SELECT date(posted_at, 'weekday 0', '-6 days'), COUNT(*) FROM t") == "week"
    _, turn = run({"kind": "bar", "data": [q], "start": "2026-10-01"})
    assert turn.figures["by"] == "day"


def test_months_can_be_ranked(messages):
    _, turn = run({"kind": "ranked", "by": "month", "data": [{"name": "all", "sql":
                   "SELECT strftime('%Y-%m', posted_at) m, COUNT(*) FROM chat_messages GROUP BY m"}]})
    got = [v for _, v in points(turn)]
    assert got == sorted(got, reverse=True)


def test_a_weekly_rate_over_new_year_says_how_to_label_it():
    row = {"name": "rate", "labels": ["2025-52", "2026-00"], "values": [1.0, 2.0], "counts": False, "own": "week"}
    with pytest.raises(ct.ChartError, match="Monday"):
        ct._bucketed(row, "week")
    assert list(ct._bucketed({**row, "adds": True}, "week").values()) == [3.0]


def test_one_month_by_month_shows_its_days():
    assert ct._range_bars("2026-12-01", "", TODAY.replace(month=12, day=30), "month") == "day"
    assert ct._range_bars("2026-10-01", "", TODAY.replace(month=12, day=30), "month") == "month"


@pytest.mark.parametrize("name,yes", [("S&P 500 close, earnings season", True), ("NVDA share price after earnings", True),
                                      ("NVDA price after earnings", True), ("NVDA earnings", False), ("gold demand", False),
                                      ("S&P 500 during earnings season", True), ("10-year Treasury yield on auction days", True),
                                      ("VIX around earnings", True), ("Bitcoin price vs ETF demand", True),
                                      ("S&P 500 EPS", False), ("Change in the S&P 500", True), ("Trades in NVDA", False)])
def test_a_price_is_a_price_whatever_else_the_name_says(name, yes):
    assert ct.is_market_history(name, ["2026-07", "2026-08"]) is yes


def test_two_counts_share_one_axis(messages):
    rug = {"name": "rug", "sql": MOON["sql"].replace("moon", "rug")}
    out, turn = run({"kind": "bar", "data": [MOON, rug], "start": "2026-01-01", "by": "month"})
    assert out["status"] == "ok"
    res = asyncio.run(ct.resolve(turn.spec, "", TODAY))
    assert len({s.scale for s in res["series"]}) == 1


def test_four_panels_are_refused(messages, prices):
    out, _ = run({"kind": "bar", "by": "month", "start": "2026-01-01",
                  "data": [MOON, {"symbol": "MU"}, {"symbol": "^GSPC", "show": "level"}, {"symbol": "^TNX"}]})
    assert "panel" in out["error"]


def test_a_text_answer_under_a_chart_is_not_about_its_stock(prices):
    _, first = run({"kind": "line", "data": [{"symbol": "MU"}]})
    turn = ct.Turn(prior=ct.stored(first))
    trace = [{"tool": "lookup_ticker_snapshot", "status": "ok", "args": {"symbol": "NVDA"}}]
    assert follow_up.record("any NVDA news", {"chart": turn}, trace)["tickers"] == ["NVDA"]
    _, oil = run({"kind": "line", "data": [{"symbol": "CL=F"}]})
    assert follow_up.record("chart oil", {"chart": oil}, [])["tickers"] == []


def test_a_ranking_of_months_has_no_first_or_last(messages):
    _, turn = run({"kind": "ranking", "by": "month", "start": "2026-01-01", "data": [MOON]})
    row = turn.figures["series"][0]
    assert "last" not in row and "change_first_to_last_pct" not in row and row["highest"][1] == max(v for _, v in points(turn))


def test_a_week_named_in_an_inner_query_is_a_week():
    q = "SELECT wk, COUNT(*) FROM (SELECT date(posted_at,'weekday 0','-6 days') AS wk FROM chat_messages) GROUP BY wk"
    assert ct._own_bucket(["2026-12-07", "2026-12-14"], q) == "week"


def test_typed_units_keep_their_own_axis():
    out, turn = run({"kind": "bar", "labels": ["A", "B"], "invented": True, "data": [
        {"name": "Cope", "unit": "$", "values": [61e9, 130e9]}, {"name": "Hope", "unit": "%", "values": [60, 71]}]})
    assert out["status"] == "ok"
    s = asyncio.run(ct.resolve(turn.spec, "", TODAY))["series"]
    assert cr._axis_of(s[0]) != cr._axis_of(s[1])


def test_a_coin_trades_every_day():
    assert ct._range_bars("2025-10-01", "", TODAY.replace(year=2026, month=12, day=30), "day", True) == "week"
    assert ct._coin("$btc") == "BTC-USD" and ct._coin("MU") == ""


def test_a_new_form_is_not_drawn_from_the_old_order():
    call = {"kind": "bar", "labels": [f"Wk {i}" for i in range(60)], "invented": True,
            "data": [{"name": "x", "values": list(range(60))}]}
    _, turn = run(call)
    _, turn = run({"kind": "line"}, turn)
    assert points(turn)[-1] == ("Wk 59", 59.0)


def test_a_coin_chart_names_no_stock(prices):
    _, turn = run({"kind": "line", "data": [{"symbol": "BTC-USD"}]})
    assert follow_up.record("chart bitcoin", {"chart": turn}, [])["tickers"] == []


def test_the_open_month_ends_on_the_newest_daily_close(monkeypatch):
    from report import market_data
    bar = lambda d, c: {"date": d, "open": c, "high": c, "low": c, "close": c, "volume": 1}
    monkeypatch.setattr(ct, "_today", lambda: TODAY.replace(year=2026, month=12, day=30))
    monkeypatch.setattr(market_data, "fetch_price_history", lambda sym, a, b, interval, adj: (
        [bar("2026-12-29", 7393.4), bar("2026-12-30", 7332.3)] if interval == "1d"
        else [bar("2026-10-01", 7580.0), bar("2026-11-01", 7344.7), bar("2026-12-01", 7393.4)]))
    got = asyncio.run(ct._price("^GSPC", "2026-11-01", "", "month"))["bars"]
    assert got["2026-12"]["close"] == 7332.3 and got["2026-12"]["low"] == 7332.3 and got["2026-11"]["close"] == 7344.7


def test_the_log_line_carries_the_figures_and_the_query(messages):
    """The review reads the ask log alone (2026-12-30)."""
    _, turn = run({"kind": "bar", "by": "month", "data": [_sql("%Y-%m")]})
    line = ct.log_line(turn)
    row = turn.figures["series"][0]
    assert "\n" not in line and "query: SELECT" in line.replace("select", "SELECT")
    assert all(f"{p[0]} {p[1]:g}" in line for p in row["points"] if p[1] is not None)
    long = {"name": "SPY", "unit": "$", "points": [[f"Oct {i}", 700 + i] for i in range(1, 21)],
            "first": ["Oct 1", 701], "last": ["Oct 20", 720], "highest": ["Oct 20", 720], "lowest": ["Oct 1", 701]}
    assert ct._drawn(long) == ("SPY ($), 20 points: first Oct 1 701, last Oct 20 720, "
                               "highest Oct 20 720, lowest Oct 1 701")
    assert "20 points kept, every 3th: first" in ct._drawn({**long, "points_shown": "every 3th"})
    assert ct.log_line(None) == ""


# ------------------------------------------ the live test of 2026-12-30: 12 charts, the four that were wrong

def test_a_change_since_january_starts_from_the_last_close_of_december(monkeypatch):
    """Jan 1 2026 is a Thursday. The weekly bar before that week closed on Dec
    26, and the Nasdaq 100 was posted up 7.12% on the year against 8.79%."""
    bar = lambda d, c: {"date": d, "open": c, "high": c, "low": c, "close": c, "volume": 1}
    monkeypatch.setattr(ct, "_today", lambda: TODAY)
    monkeypatch.setattr(market_data, "fetch_price_history", lambda sym, a, b, interval, adj: (
        [bar("2025-12-31", 25249.85), bar("2026-01-01", 1.0)] if interval == "1d" and b
        else [bar("2026-12-30", 27468.57)] if interval == "1d"
        else [bar("2025-12-22", 25644.0), bar("2025-12-29", 25206.0), bar("2026-12-28", 27468.57)]))
    g = asyncio.run(ct._price("^NDX", "2026-01-01", "", "week"))
    assert g["base"] == 25249.85 and round((g["bars"]["2026-12-28"]["close"] / g["base"] - 1) * 100, 2) == 8.79
    assert asyncio.run(ct._price("^NDX", "2025-12-29", "", "week"))["base"] == 25644.0      # a Monday: the bar before


def test_a_title_written_before_the_data_is_left_off(prices):
    """"Inverse correlation holds as equities grind higher", over a SPY down 4.42%."""
    call = {"kind": "line", "data": [{"symbol": "MU"}], "start": "2026-07-01", "by": "month"}
    out, turn = run({**call, "title": "MU grinds higher"})
    assert "title" not in turn.spec and "`title`" in out["next"] and turn.png
    out, turn = run({"title": "MU goes to the moon"}, turn)          # sarcasm over a falling line is the bot's to make
    assert turn.spec["title"] == "MU goes to the moon"
    prior = {"spec": turn.spec, "figures": turn.figures}
    _, again = run({"kind": "bar"}, ct.Turn(wanted=True, prior=prior))
    assert again.spec["title"] == "MU goes to the moon"              # same data in another form keeps it
    _, typed = run({"kind": "bar", "labels": ["a", "b"], "invented": True, "title": "Peak IQ",
                    "data": [{"name": "IQ", "values": [130, 85]}]})
    assert typed.spec["title"] == "Peak IQ"


def test_the_volatility_index_gets_its_own_panel(prices):
    _, turn = run({"kind": "line", "data": [{"symbol": "SPY"}, {"symbol": "^VIX"}], "start": "2026-07-01", "by": "month"})
    assert [r["unit"] for r in turn.figures["series"]] == ["$", ""]
    _, turn = run({"kind": "line", "data": [{"symbol": "SPY"}, {"symbol": "MU"}, {"symbol": "^VIX"}],
                   "start": "2026-07-01", "by": "month"})
    assert [r["unit"] for r in turn.figures["series"]] == ["%", "%", ""]


def test_the_reading_says_how_much_a_correlation_is_worth(prices):
    out, _ = run({"kind": "line", "labels": MONTHS, "correlate": True, "data": [
        {"name": "Messages", "values": [15, 27, 22, 31, 12, 21]}, {"symbol": "SPX"}]},
        evidence=lambda: "15 27 22 31 12 21")
    said = " | ".join(out["reading"])
    assert "the correlation is strong, but 6 points prove nothing" in said and "do not peak together" in said
    assert "S&P 500 ends lower" in said


def test_a_falling_yield_is_not_said_to_rise(monkeypatch):
    bar = lambda d, c: {"date": d, "open": c, "high": c, "low": c, "close": c, "volume": 1}
    monkeypatch.setattr(market_data, "fetch_price_history", lambda sym, a, b, interval, adj: [
        bar("2026-07-01", 4.6), bar("2026-08-01", 4.3), bar("2026-09-01", 4.1)])
    out, _ = run({"kind": "line", "data": [{"symbol": "^TNX"}, {"symbol": "^TYX"}], "start": "2026-07-01",
                  "end": "2026-09-30", "by": "month"})
    assert sum("ends lower" in x for x in out["reading"]) == 2


def test_four_series_with_a_level_among_them_still_fit(prices):
    for four in (("SPY", "MU", "QQQ", "^VIX"), ("^IRX", "^FVX", "^TNX", "^TYX")):
        out, turn = run({"kind": "line", "data": [{"symbol": x} for x in four], "start": "2026-07-01", "by": "month"})
        assert out["status"] == "ok" and len(turn.figures["series"]) == 4


def test_an_unverified_series_does_not_become_its_own_source():
    call = {"kind": "line", "labels": ["2024", "2025", "2026"], "source": "ASPS",
            "data": [{"name": "Cost", "unit": "$", "values": [7500, 7700, 7850]}]}
    out, turn = run(call, evidence=lambda: "")
    turn.evidence = lambda: str(out)                      # the tool's own reply is in the turn by now
    again, _ = run({"kind": "bar"}, turn)
    assert again["sources"] == [ct.UNVERIFIED]
    turn.evidence = lambda: str({"result": out}) + " a search says 7500, 7700 and 7850"
    found, _ = run({"kind": "line", "log": True, "end": "2026-12-31"}, turn)
    assert found["sources"] == ["ASPS"]


def test_a_verified_source_survives_a_reply():
    call = {"kind": "bar", "labels": ["2024", "2025", "2026"], "source": "Fed SCF",
            "data": [{"name": "Cost", "unit": "$", "values": [7500, 7700, 7850]}]}
    out, turn = run(call, evidence=lambda: "7500 7700 7850")
    assert out["sources"] == ["Fed SCF"]
    out, _ = run({"kind": "line"}, ct.Turn(wanted=True, evidence=lambda: "", prior={"spec": turn.spec, "figures": turn.figures}))
    assert out["sources"] == ["Fed SCF"]


def test_a_title_written_from_the_figures_survives_a_new_form(prices):
    _, turn = run({"kind": "line", "data": [{"symbol": "MU"}], "start": "2026-07-01", "by": "month"})
    _, turn = run({"kind": "bar", "title": "MU gives it all back"}, turn)
    assert turn.spec["title"] == "MU gives it all back"


def test_a_missing_base_is_asked_for_twice_and_then_said(monkeypatch):
    bar = lambda d, c: {"date": d, "open": c, "high": c, "low": c, "close": c, "volume": 1}
    asked = []

    def fetch(sym, a, b, interval, adj):
        if interval == "1d":
            asked.append(b)
            return None
        return [bar("2025-12-22", 100.0), bar("2025-12-29", 101.0), bar("2026-01-05", 110.0)]
    monkeypatch.setattr(market_data, "fetch_price_history", fetch)
    out, _ = run({"kind": "line", "data": [{"symbol": "MU", "show": "change"}], "start": "2026-01-01",
                  "end": "2026-01-31", "by": "week"})
    assert asked == ["2026-01-01"] * 2 and "approximate" in out["reading"][0]


def test_a_change_is_measured_from_where_the_line_begins(monkeypatch):
    """Rows that begin in March trim a price asked for from January. Measured
    from January it fell from +20% to +5% and read "ends higher"."""
    bar = lambda d, c: {"date": d, "open": c, "high": c, "low": c, "close": c, "volume": 1}
    monkeypatch.setattr(market_data, "fetch_price_history", lambda *a: [
        bar("2025-12-01", 100.0), bar("2026-01-01", 110.0), bar("2026-02-01", 125.0),
        bar("2026-03-01", 120.0), bar("2026-04-01", 105.0)])
    out, _ = run({"kind": "line", "start": "2026-01-01", "end": "2026-04-30", "by": "month",
                  "labels": ["2026-03", "2026-04"], "invented": True, "data": [
        {"name": "Fed rate", "values": [4.0, 4.2]},
        {"symbol": "MU", "show": "change"}]})
    row = next(r for r in out["figures"]["series"] if r["name"] != "Fed rate")
    assert row["first"][1] == -4.0 and row["last"][1] == -16.0
