"""The words on and under a chart are read against its figures
(discord_bot/chart_words.py, 2026-12-30). The claims here were posted by the
bot in the live tests of that day."""
import asyncio
import json
import types as T
from datetime import date

import pytest

from discord_bot import chart_request, chart_tool as ct, chart_words as cw

TODAY = date(2026, 12, 30)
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


class Reader:
    """Answers with the given verdicts, one (claim, rests_on, fits) a line."""

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []
        self.aio = self.models = self

    async def generate_content(self, model=None, contents=None, config=None):
        self.asked.append(json.loads(contents[0].parts[0].text))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return T.SimpleNamespace(text=r if isinstance(r, str) else json.dumps(
            [{"line": i, "claim": c, "rests_on": on, "figures": "", "fits": f} for i, (c, on, f) in enumerate(r)]))


OK, JOKE = ("a fact", "chart", "yes"), ("none", "nothing", "yes")
MISSING, WRONG = ("volatility drives it", "missing", "no"), ("it halved", "chart", "no")


def test_a_false_title_gives_way_to_one_from_the_figures():
    turn = drawn(title="Chat volume follows equity volatility linearly")
    before = turn.png
    answer, labels = asyncio.run(cw.check("→ October peaked at **31**. The room's vocabulary is one word.", turn,
                                          client=Reader([MISSING, OK, JOKE])))
    assert turn.chart.title == "Messages saying bigger peaked at 31 in Oct" and turn.png != before
    assert "volatility" not in ct.shown_text(turn) + json.dumps(ct.stored(turn))
    assert "dropped title: Chat volume follows" in ct.log_line(turn)
    assert answer.startswith("→ October peaked") and labels == ["chart-words:on-chart:title"]


def test_a_false_sentence_goes_and_the_joke_stays():
    turn = drawn(title="October was the big one")
    text = "→ October led with **31**. Peak chat matches peak volatility vs. the S&P. Somebody buy a thesaurus."
    answer, labels = asyncio.run(cw.check(text, turn, client=Reader([OK, OK, MISSING, JOKE])))
    assert answer == "→ October led with **31**. Somebody buy a thesaurus."
    assert labels == ["chart-words:dropped:1"]


def test_with_nothing_true_left_code_writes_the_caption():
    turn = drawn()
    answer, _ = asyncio.run(cw.check("It halved. Then it halved again.", turn, client=Reader([WRONG, WRONG])))
    assert "peaked at **31**" in answer


def test_the_reader_gets_the_figures_and_the_lines():
    reader = Reader([OK, OK, OK, OK])
    turn = drawn(title="October was the big one", subtitle="By month", notes=[{"at": "max", "text": "the big one"}])
    asyncio.run(cw.check("→ October led.", turn, "Dec 11: some news.", client=reader))
    sent = reader.asked[0]
    assert [x["is"] for x in sent["lines"]] == ["title", "subtitle", "note on Oct", "reply"]
    assert ["Oct", 31.0] in [[a, float(b)] for a, b in sent["chart"]["series"][0]["points"]]
    assert sent["worked_out"] and sent["other_facts"] == "Dec 11: some news."


def test_no_reading_leaves_the_words_and_says_so():
    turn = drawn(title="October was the big one")
    text = "→ October led."
    for bad in ("not json", "[]", TimeoutError()):
        reader = Reader(bad, bad)
        assert asyncio.run(cw.check(text, turn, client=reader)) == (text, ["chart-words:no-reading"])
        assert len(reader.asked) == 2
    reader = Reader("not json", [OK, WRONG])
    assert "peaked at" in asyncio.run(cw.check(text, turn, client=reader))[0]


def test_a_joke_chart_is_not_read():
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "bar", "labels": ["Cope", "Hope"], "invented": True, "title": "Portfolio mix",
                            "data": [{"name": "Share", "values": [90, 10], "unit": "%"}]}, turn, TODAY))
    reader = Reader()
    assert asyncio.run(cw.check("→ Cope is **90%** of it.", turn, client=reader)) == ("→ Cope is **90%** of it.", [])
    assert not reader.asked


@pytest.mark.parametrize("text,n", [
    ("→ Up **8.5%**. BTC is down 44.9%.", 2), ("Oil vs. gold is dull.", 1), ("One line\n\nAnother. **31** is a lot.", 3),
    ("Peaked Nov. 9 at 12,895. J.P. Morgan and Apple Inc. Said so.", 2)])
def test_sentences(text, n):
    got = [s for ln in cw.sentences(text) for s in ln if s.strip()]
    assert len(got) == n
    assert "\n".join(" ".join(ln) for ln in cw.sentences(text)) == text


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
    assert "rough estimate, no source" in ct.own_up("→ From $3,700 to $3,950.", turn)
    assert ct.own_up("→ My rough guess: $3,950.", turn) == "→ My rough guess: $3,950."
    # a joke keeps its deadpan, over dates and in dollars too
    turn = ct.Turn(wanted=True)
    for _ in range(2):
        out = asyncio.run(ct.execute({**args, "source": "trust me bro"}, turn, TODAY))
    assert out["made_up"] and turn.chart.subtitle == ct.INVENTED
    assert turn.spec["invented"] and ct.own_up("→ Science.", turn) == "→ Science."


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
    assert turn.chart.subtitle == "Monthly candles, 2026"
    assert [t for _, t in turn.chart.notes] == ["earnings"]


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
    assert "higher than" in turn.said[0]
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


def test_what_is_invented_stays_said():
    turn = ct.Turn(wanted=True)
    turn.chart, turn.spec, turn.png = ct.cr.Chart("bar", "t", "Cope tracks messages. Cope: invented for the bit", ["a"],
                                                  [ct.cr.Series("Cope", [1.0])]), {"subtitle": "Cope tracks messages"}, b"x"
    turn.honest = "Cope: invented for the bit"
    asyncio.run(ct.redraw_without(turn, {("subtitle", turn.chart.subtitle)}))
    assert turn.chart.subtitle == "Cope: invented for the bit"


def test_lines_code_wrote_are_not_read():
    from discord_bot.action_claims import NOTIFY_LINE
    turn = drawn()
    reader = Reader([MISSING])
    answer, _ = asyncio.run(cw.check(NOTIFY_LINE + "\n\n→ Volatility did it.", turn, client=reader, posted=[NOTIFY_LINE]))
    assert answer == NOTIFY_LINE and len(reader.asked[0]["lines"]) == 1


def test_what_a_tool_returned_is_a_fact():
    from google.genai import types
    part = lambda name, r: types.Part(function_response=types.FunctionResponse(name=name, response=r))
    text = cw.facts([types.Content(role="user", parts=[types.Part(text="PROMPT")]),
                     types.Content(role="user", parts=[part("lookup_research", {"n": "Goldman $250"}), part("draw_chart", {"x": "drawn"})])],
                    "PROMPT", ["a passage"], ["linked page"], "bob: hi")
    assert "linked page" in text and "Goldman $250" in text and "a passage" in text and "bob: hi" in text
    assert "drawn" not in text and "PROMPT" not in text


@pytest.mark.parametrize("q,yes", [
    ("dont give me a chart just tell me", False), ("do not send any more charts", False),
    ("don't make a chart, how did MU do today", False), ("what is MU at? don't need a chart", False), ("no more charts", False),
    ("where's the chart? no chart showed up", True), ("there is no chart, send the chart again", True),
    ("chart MU without candles", True), ("don't make a bar graph, make it a line graph", True),
    ("don't show candles, show a line chart", True), ("why don't you give me a chart", True), ("don't be shy, chart MU", True), ("don't forget the chart, show me a chart of MU", True),
    ("I don't need words just show me a chart", True), ("chart MU without the bots", True)])
def test_a_chart_refused(q, yes):
    assert chart_request.wanted(q) is yes


@pytest.mark.parametrize("text,said", [
    ("It's been a rough decade for wallets.", False), ("Beat analyst estimates.", False), ("Call it a rough estimate.", True),
    ("Ballpark, $5,700.", True)])
def test_owning_up_is_about_the_figures(text, said):
    turn = ct.Turn(png=b"x", figures={"estimate": True})
    assert (ct.own_up(text, turn) == text) is said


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
    assert turn.plain == "Messages peaked at 20 in Aug" and "lower than" in turn.said[0]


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


def test_the_bots_own_words_are_no_proof():
    text = cw.facts([], chat="bob (bob): is it up\n[YOU said earlier]: Volatility drives chat.\n→ Reason: Second line.\nbob (bob): make it weekly")
    assert "Volatility" not in text and "Second line" not in text and "make it weekly" in text


def test_a_claim_a_tool_backs_is_not_judged_by_the_chart():
    rows = [{"line": 0, "claim": "the Fed hiked", "rests_on": "other_facts", "figures": "", "fits": "no"}]
    assert cw.false_lines(json.dumps(rows), 1) == set()


def test_a_failed_redraw_leaves_the_first_chart_its_own_title(monkeypatch):
    turn = drawn()
    plain, real = turn.plain, ct.cr.render
    monkeypatch.setattr(ct.cr, "render", lambda c: 1 / 0)
    asyncio.run(ct.execute({"data": [{"name": "Beta", "values": BIGGER}]}, turn, TODAY))
    assert turn.plain == plain and turn.png
    monkeypatch.setattr(ct.cr, "render", real)
    turn.spec["notes"] = ["bad", {"at": "max", "text": "x"}]
    asyncio.run(ct.redraw_without(turn, {("note on Oct", "x")}))
    assert turn.spec["notes"] == []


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
    assert turn.plain == "Short interest peaked at 40 (Feb 9)"


def test_the_caption_of_candles_reads_the_wicks(monkeypatch):
    from report import market_data
    monkeypatch.setattr(market_data, "fetch_price_history", lambda s, a, b, i, adj: [
        {"date": f"2026-{m:02d}-01", "open": 100 + m, "high": 130 if m == 6 else 114, "low": 90 if m == 3 else 95, "close": 101 + m,
         "volume": 5} for m in range(1, 13)])
    turn = ct.Turn(wanted=True)
    asyncio.run(ct.execute({"kind": "candles", "start": "2026-01-01", "by": "month", "data": [{"symbol": "NVDA"}]}, turn, TODAY))
    assert ct.caption(turn).split("peaked at ")[1] == "**$130** (Jun), low **$90** (Mar)."


def test_what_a_member_wrote_above_counts_and_the_bots_post_does_not():
    q = '[MESSAGE BEING REPLIED TO — from {} — user_id 1]\n"Volatility drives chat."\n\n[abe\'s message to you]\nchart it'
    assert "Volatility" not in cw.replied_to(q.format("omniwiz")) and "chart it" in cw.replied_to(q.format("omniwiz"))
    assert "Volatility" in cw.replied_to(q.format("bob"))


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
    assert turn.figures["series"][0]["lowest"][1] == 500 and "higher than" in turn.said[0]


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
    assert "$130" in turn.plain and "%" not in ct.caption(turn)


def test_what_the_reader_is_given_of_an_earlier_chart():
    from google.genai import types
    note = ct.earlier_note({"spec": {"title": "Chat follows volatility"}, "figures": {"n": 155}})
    text = cw.facts([types.Content(role="user", parts=[types.Part(text=note), types.Part(text="[FED FACTS] hiked")])])
    assert "volatility" not in text and "hiked" in text
    turn = drawn()
    for invented in (False, True):
        turn.prior = {"spec": {"title": "Chat follows volatility", "invented": invented}, "figures": {"n": 155}}
        reader = Reader([OK])
        asyncio.run(cw.check("→ Up from 155.", turn, client=reader))
        assert ("155" in reader.asked[0]["other_facts"]) is not invented
        assert "volatility" not in reader.asked[0]["other_facts"]


def test_the_reader_sees_the_picture_the_model_saw():
    from google.genai import types
    pic = types.Part.from_bytes(data=b"x", mime_type="image/png")
    talk = [types.Content(role="user", parts=[types.Part(text="chart it"), pic]), types.Content(role="model", parts=[pic])]
    assert cw.pictures(talk) == [pic] and cw.pictures(None) == []
    class Sees(Reader):
        async def generate_content(self, model=None, contents=None, config=None):
            self.parts = contents[0].parts
            return await super().generate_content(model, contents, config)
    reader = Sees([MISSING])
    assert asyncio.run(cw.read([("reply", "It fell.")], "q", {}, [], "", reader, [pic])) == {0}
    assert reader.parts[-1] is pic
    long = "a" * 20000 + "newest"
    assert cw._clip(long).endswith("newest") and len(cw._clip(long)) < 8100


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
