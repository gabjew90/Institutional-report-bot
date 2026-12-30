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
    assert out["status"] == "error" and "104" in out["error"] and turn.failed == "data"
    out, turn = run({**call, "invented": True, "title": "Chat costs 33 points of IQ"}, evidence=lambda: "nothing")
    assert out["status"] == "ok" and "left_off" not in out
    assert turn.png and turn.spec["invented"]
    out, turn = run({**call, "source": "Fed SCF"}, evidence=lambda: "nothing")
    assert out["sources"] == ["Fed SCF (web search, unchecked)"]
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
    out, turn = run({**call, "title": "MU up 300%"})
    assert "300%" in out["left_off"] and "title" in turn.spec and turn.png
    for good in ("S&P 500 members since July 2026", "MU topped at $7,686 in August", "Down 1.3% in six months"):
        out, _ = run({**call, "title": good})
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
