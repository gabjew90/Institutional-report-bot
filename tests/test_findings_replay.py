"""Fixed /ask failures that must not come back.

Each test asks a question the bot once answered wrongly, runs it through the
code that decides the answer (the router, the reading's plan, the lines code
posts, a dated-facts block) and asserts the fixed behaviour. The model's own
words are not tested here.

A test is added with a fix, never with a finding: what an audit or the room
read turns up goes to the findings log in the private repository
(`ask-qc/findings-queue.md`), and the quality-audit skill says when it is
acted on. Until 2026-12-16 this file also listed every open observation.
Those lists are in the private repository, `ask-qc/history/`.

Use the question as asked with invented payloads, never a member's messages.
"""
from __future__ import annotations

import pathlib
import sys
from datetime import date

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))   # for the run by hand

from discord_bot import ask_router as R

FC = "fantasy-football"


def finding(fid: str, source: str, fix: str = ""):
    """Where the failure was seen and what fixed it, for the reader."""
    return lambda fn: fn


def _route(q: str, ch: str = "general", **kw):
    return R.classify(q, fantasy_enabled=True, channel_name=ch, **kw)


def _tools(r) -> list[str]:
    return [t for t, _ in r.prefetch]


def _args(r, tool: str) -> list[dict]:
    return [a for t, a in r.prefetch if t == tool]


def _league_topics(r) -> list[str]:
    return [a.get("topic") for a in _args(r, R.T_FANTASY)]


def _reading(*asked, members=("ASKER",)):
    return {"v": 3, "request": True, "domain": "league", "tickers": [], "members": list(members),
            "asked": list(asked), "note": ""}


@finding("room-2026-11-11-thursday-returns", "room read 11-11 21:27 and 21:28", fix="price_stats, 2026-11-21")
def test_a_weekday_average_is_computed_in_code():
    from discord_bot import price_stats as P
    for q, tickers, symbol in (("what is the average qqq return on Thursdays for 2026", ["QQQ"], "QQQ"),
                               ("What is the average return for the Nasdaq on Thursdays in 2026", [], "^IXIC")):
        r = _route(q)
        assert r.shape == R.PRICE_HISTORY and r.reason == "price statistic", q
        assert _args(r, "price_stats")[0]["symbol"] == symbol
        spec = P.parse(q, tickers, today=date(2026, 11, 11))
        assert (spec["kind"], spec["weekday"], spec["start"]) == ("weekday", 3, "2026-01-01")


@finding("room-2026-11-12-amat-result", "room read 11-12 21:19", fix="stock body, 2026-11-13")
def test_a_result_question_fetches_the_report_and_the_news():
    for q in ("did amat earnings drop", "did amat earnings droo"):
        r = _route(q)
        assert r.tickers == ["AMAT"], q
        assert {"lookup_earnings_date", "ticker_news", "lookup_ticker_snapshot"} <= set(_tools(r))


@finding("room-2026-11-16-standings", "room read 11-16 04:43 to 04:49; audit run 12 F1", fix="league_table, 2026-11-19")
def test_standings_and_a_past_week_read_the_league_table():
    from discord_bot import league_lines as L
    from tests.test_league_table import _build
    r = _route("Show me standings", FC, asker_manager="BK")
    assert r.shape == R.FANTASY and "table" in _league_topics(r)
    past = "Who were the top 6 at the end of week 6 and what were their scores"
    r = _route(past, FC, asker_manager="BK")
    assert [a.get("week") for a in _args(r, R.T_FANTASY) if a.get("topic") == "table"] == [6]
    # the standings as of an earlier week are that week's, not today's
    assert _build(through=2)["through_week"] == 2
    assert L.view("No I meant the overall standings at the end of week 6") == "standings"


@finding("room-2026-11-16-playoff-projection", "room read 11-16 04:55", fix="league_table, 2026-11-19")
def test_who_makes_the_playoffs_is_the_tables_estimate():
    from discord_bot import league_lines as L
    q = "Who do you project will make playoffs"
    r = _route(q, FC, asker_manager="BK")
    assert r.shape == R.FANTASY and "table" in _league_topics(r)
    assert L.view(q) == "playoffs"


@finding("room-2026-11-17-earnings-clock", "room read 11-16 18:00, 11-17 21:04 and 21:26, 11-24 21:35",
         fix="asked_fact, 2026-11-21")
def test_a_clock_time_question_runs_the_search_for_exactly_that():
    for q, symbol in (("clanker nvda earnings time", "NVDA"), ("what time are nvda earninfs released", "NVDA"),
                      ("what time is Nvidia earnings call", "NVDA"), ("what time is Dell earnings call ?", "DELL")):
        r = _route(q)
        assert r.shape == R.EARNINGS_DATE, q
        assert _args(r, "asked_fact") and _args(r, "asked_fact")[0]["symbol"] == symbol, q


@finding("room-2026-11-20-two-stock-cause", "room read 11-20 21:38", fix="move_cause, 2026-11-21")
def test_a_cause_question_searches_every_stock_it_names():
    r = _route("what happened with CRWD and ZS stocks right now after hours")
    assert r.shape == R.NEWS_EVENT and r.tickers == ["CRWD", "ZS"]
    assert [a["symbol"] for a in _args(r, "ticker_news")] == ["CRWD", "ZS"]


@finding("room-2026-11-25-what-the-room-said", "room read 11-25 23:58; audit run 14 A2", fix="room_lines, 2026-11-29")
def test_what_was_said_in_chat_fetches_the_rooms_messages():
    turn = {"shape": "price", "tickers": ["NBIS"], "asked": "nbis", "factual": True}
    r = _route("Go deeper on what was said in chat, why should I invest here, give me the scoop", turn=turn)
    assert r.tickers == ["NBIS"] and "room_said" in _tools(r)


@finding("room-2026-11-26-cliff-notes", "room read 11-26 12:07", fix="2026-12-09")
def test_cliff_notes_of_the_chat_is_a_recap():
    r = R.classify("give me cliff notes for this chat the last 10 hours", channel_name="general", channel_id=42)
    assert r.shape == R.CHAT_HISTORY and r.reason == "chat recap"
    assert _args(r, R.T_RECAP) == [{"hours": 10.0, "channel_id": 42}]
    # the words stay a recap word only beside the chat or a window
    assert R.classify("cliff notes on NVDA earnings", channel_name="general", channel_id=42).shape != R.CHAT_HISTORY


@finding("room-2026-11-30-top-5-football", "room read 11-30 01:08; audit run 15 A3", fix="dce1f1ec7")
def test_the_top_five_in_the_football_channel_is_the_league():
    r = _route("who is in the top 5", FC, asker_manager="BK")
    assert r.shape == R.FANTASY and "table" in _league_topics(r)


@finding("room-2026-11-30-who-holds-a-stock", "room read 11-30 22:51; audit run 15 A1 and A2", fix="holdings, 2026-12-02")
def test_who_holds_a_stock_is_read_from_the_log():
    from discord_bot import holdings_question as H
    spec = H.parse("what ACCH positions do people have and how are they performing", {"ACCH", "NVDA"})
    assert spec and spec["ticker"] == "ACCH"


@finding("audit16-F1-avg-ppg", "room read 12-07 01:24; audit run 16 F1", fix="4787e3ffb, bc32e0d24")
def test_points_per_game_in_the_football_channel_is_the_team_not_the_stock():
    q = "what's my avg PPG"
    old = _route(q, FC, asker_manager="BK")
    assert old.shape == R.FANTASY, "never PPG Industries"
    new = R.apply_league_reading(old, q, _reading("league_points"), asker_manager="BK")
    assert "table" in _league_topics(new) and new.asked == ["league_points"] and new.tickers == []


@finding("room-2026-12-08-mention-is-no-ticker", "room read 12-08 17:15 and 17:16", fix="4787e3ffb")
def test_a_members_mention_is_never_a_stock():
    r = _route("what are the odds of @BK (bankerkyle) missing the playoffs", FC, asker_manager="Ry")
    assert r.shape == R.FANTASY and r.tickers == [] and "table" in _league_topics(r)
    assert R.extract_tickers("what are the odds of @BK (bankerkyle) missing the playoffs") == []


@finding("audit16-A5-fed-direction", "audit run 16 A5; room read 12-08 19:42", fix="6a917cb28 and 2026-12-09")
def test_a_jobs_print_question_carries_where_the_fed_stands(monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from discord_bot import dated_facts as F
    from tests.test_dated_facts import OCT, SCHEDULE, SEP
    real = F.fed_lines
    monkeypatch.setattr(F, "fed_lines", lambda today, *a, **k: real(today, [OCT, SEP], SCHEDULE))
    now = datetime(2026, 12, 3, 17, 0, tzinfo=ZoneInfo("America/New_York"))
    for q in ("what happens to market if nfp is good tomorrow", "fed only raising by 25bps?"):
        assert "raising rates, not cutting" in F.fed_note(q, now), q


@finding("audit16-A22-ah-earnings", "audit run 16 A22", fix="2026-12-09")
def test_ah_earnings_is_the_after_hours_slate():
    r = _route("full list of ah earnings")
    assert r.shape == R.EARNINGS_SLATE and R.T_SLATE in _tools(r)
    # a named company keeps the question about the company
    assert _route("TSLA ah earnings move").shape != R.EARNINGS_SLATE


# ---------------------------------------- fixed 2026-12-09, written as open

@finding("audit16-A2-two-stocks-one-field", "room read 12-01 20:15; audit run 16 A2", fix="2026-12-09")
def test_a_field_asked_of_two_stocks_fetches_both():
    r = _route("what is the forward p/E of SPCX vs TSLA")
    assert {a["symbol"] for a in _args(r, "lookup_ticker_snapshot")} == {"SPCX", "TSLA"}


@finding("audit16-A2-reply-names-the-other-stock", "audit run 16 A2", fix="2026-12-09")
def test_a_reply_that_names_another_company_is_about_that_company():
    turn = {"shape": "price", "tickers": ["SPCX"], "asked": "what is the forward p/E of SPCX vs TSLA",
            "factual": True}
    assert _route("now what is teslas forward p/e", turn=turn).tickers == ["TSLA"]


@finding("audit16-A3-price-target-is-no-quote", "audit run 16 A3", fix="2026-12-09")
def test_a_price_target_question_is_not_answered_with_the_quote():
    turn = {"shape": "price", "tickers": ["LAES"], "asked": "laes", "factual": True}
    r = _route("what is its price target", turn=turn)
    # a field of the snapshot, so the posted lines carry Yahoo's analyst
    # targets (tests/test_stock_fields.py), not the quote alone
    assert r.tickers == ["LAES"] and r.reason == R.TARGET_FIELD
    assert not R._PRICE_RE.search("what is its price target")


@finding("audit16-A14-every-named-stock", "room read 12-03 21:26; audit run 16 A14", fix="2026-12-09")
def test_a_question_about_three_companies_fetches_all_three():
    r = _route("explain memory and quantum and all of that to me like I'm 5. "
               "What does MU and NBIS and SNDK even do?")
    fetched = {a.get("symbol") for _, a in r.prefetch} | {s for _, a in r.prefetch for s in a.get("symbols") or []}
    assert {"MU", "NBIS", "SNDK"} <= fetched


@finding("audit16-A7-trading-hours", "room read 12-07 20:29; audit run 16 A7", fix="2026-12-09")
def test_a_question_about_overnight_trading_carries_the_dated_hours():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from discord_bot import dated_facts as F
    now = datetime(2026, 12, 7, 20, 29, tzinfo=ZoneInfo("America/New_York"))
    note = F.hours_note("After tonight can I short ?", now)
    assert "overnight" in note.lower() and "9:00 PM to 4:00 AM ET" in note


# ---- the stock plan chosen by the reading (2026-12-09) ----------------------

def _stock_reading(sym, *asked, tickers=None):
    return {"v": 3, "request": True, "domain": "stock", "tickers": tickers or [sym], "members": [],
            "asked": list(asked)}


@finding("room-2026-12-01-asked-fact-under-a-rundown", "room read 12-01 16:40 and 16:41; audit run 16 A1",
         fix="the stock plan, 2026-12-09")
def test_a_narrow_question_about_a_stock_gets_no_rundown():
    q = "what is Thiel's $122m PLTR purchase worth now"
    r = R.classify(q)
    assert r.shape == R.TICKER_OPINION and r.reason == "ticker with no other shape"
    new = R.apply_stock_reading(r, q, _stock_reading("PLTR", "stake"))
    # the stock's data, no outline and no rundown: the model answers the one question
    assert new.shape == R.FOLLOW_UP and new.reason.startswith("reading: stake")
    assert [t for t, _ in new.prefetch] == [t for t, _ in r.prefetch]


@finding("room-2026-12-02-call-premium-under-a-rundown", "room read 12-02 20:25; audit run 16 A8",
         fix="the stock plan, 2026-12-09")
def test_a_question_about_option_premium_gets_the_chain_and_no_rundown():
    q = "how much call premium on FRMI today"
    r = R.classify(q)
    new = R.apply_stock_reading(r, q, _stock_reading("FRMI", "options_flow"))
    # the chain is in the turn and the rundown is not posted
    assert new.shape == R.FOLLOW_UP and new.prefetch[0][0] == R.T_CHAIN


@finding("room-2026-12-10-red-thursdays", "room read 12-10 16:50 and 16:51 (three answers)",
         fix="price_stats streak and disputed-day closes, 2026-12-11")
def test_a_streak_is_computed_in_code_and_a_disputed_day_gets_its_closes(monkeypatch):
    from discord_bot import answer_block as A, price_stats as P
    day = date(2026, 12, 10)
    monkeypatch.setattr(P, "_today", lambda: day)
    q = "how many red Thursdays in a row"
    r = _route(q)
    assert r.shape == R.PRICE_HISTORY and r.reason == "price statistic"
    spec = _args(r, "price_stats")[0]
    assert (spec["kind"], spec["colour"], spec["weekday"], spec["series"]) == ("streak", "red", 3, "^GSPC")
    # the Thursdays the posted answer got wrong: Nov 12 closed lower, and Dec 3 higher by 0.06%
    closes = [("2026-11-04", 7688.62), ("2026-11-05", 7353.73), ("2026-11-11", 7619.38), ("2026-11-12", 7592.40),
              ("2026-11-18", 7323.63), ("2026-11-19", 7175.83), ("2026-12-02", 7401.26), ("2026-12-03", 7405.98),
              ("2026-12-09", 7258.07), ("2026-12-10", 7109.10)]
    bars = [{"date": d, "close": c} for d, c in closes]
    res = {"status": "ok", **spec, **P.streak(bars, "red", 3, live=True)}
    blk = A.build("price_stats", res, day)
    assert blk["whole"] and "**0** Thursdays in a row" in blk["lines"][0] and "up **0.06%**" in blk["lines"][0]
    assert "Nov 12 **-0.35%**" in blk["lines"][2]
    # "Dec 3 was red" under that answer: the count again, with that day's closes
    turn = {"shape": R.PRICE_HISTORY, "tickers": [], "asked": q, "factual": True}
    reply = ("[MESSAGE BEING REPLIED TO \u2014 from omniwiz \u2014 user_id 1]\n\"zero\"\n\n"
             "[Alex's message to you]\nDec 2, Spx closed 7393. Dec 3, Spx closed 7334")
    again = _route(reply, turn=turn)
    assert again.reason == "price statistic" and again.reask == q
    assert _args(again, "price_stats")[0]["days"] == ["2026-12-02", "2026-12-03"]


@finding("room-2026-12-11-airline-stocks", "room read 12-11 13:09", fix="ask_router.names_sector, 2026-12-11")
def test_a_question_about_one_sector_is_not_answered_with_the_index_closes():
    q = "why are airline stocks ripping this morning?"
    r = _route(q)
    assert r.reason != "the market today" and not _args(r, R.T_PRICE), (r.reason, r.prefetch)
    assert R.names_sector(q) and R.names_sector("chip names are dumping today")
    assert not R.names_sector("any reason stocks are tanking today")
    # the market as a whole still gets its three quotes and the code-run search
    for whole in ("why are stocks down today", "why are the markets dying today", "why are US stocks ripping"):
        m = _route(whole)
        assert m.reason == "the market today" and not R.names_sector(whole), whole


# ------------------------------------------- fixed, pinned by another test

@finding("room-2026-12-10-claim-in-the-replied-to-message", "room read 12-10 18:50",
         fix="code searches for the event a stock question is about and posts it, with no rundown "
             "(discord_bot/event_search.py)")
def test_a_question_about_a_reported_event_searches_the_event_and_posts_no_rundown():
    """"when was this announced" under a member's post that Broadcom was
    raising $70B in debt got five lines of the earnings report: the model
    reader had made it a news turn on AVGO, the results were out, and the
    news search was for the stock's week."""
    q = ('[MESSAGE BEING REPLIED TO — from Alex — user_id 123]\n"Avgo raising 70b in debt"\n\n'
         "[Jordan's message to you]\nwhen was this announced")
    news = R._route_for_kind(R.NEWS_EVENT, ["AVGO"], "when was this announced")
    assert R.T_NEWS in [t for t, _ in news.prefetch]
    reading = {"request": True, "domain": "stock", "tickers": ["AVGO"],
               "asked": ["corporate_event", "news"], "note": ""}        # the reading stored with the turn
    r = R.apply_event_reading(news, q, reading)
    assert [t for t, _ in r.prefetch] == [R.T_EVENT, R.T_SNAPSHOT, R.T_NEWS]
    args = r.prefetch[0][1]
    assert (args["ask"], args["about"]) == ("when was this announced", "Avgo raising 70b in debt")
    # a press report is posted as one, and a search that finds nothing denies nothing
    from discord_bot import event_search as E
    found = {"status": "ok", "symbol": "AVGO", "whole": True, "ask": args["ask"], "reported": True,
             "announced": False, "date": "2026-08-21", "first": "", "terms": [], "answer": "", "unstated": "",
             "event": "Broadcom is in talks to raise $70 billion to $80 billion in debt", "source": "CNBC",
             "sources": []}
    assert E.block_lines(found, date(2026, 12, 10)) == [
        "→ Broadcom is in talks to raise $70 billion to $80 billion in debt "
        "(reported Aug 21, not announced by the company, CNBC)."]
    assert "neither confirmed nor ruled out" in E.block_lines({"status": "no_data", "symbol": "AVGO"})[0]


@finding("room-2026-12-11-deal-terms", "room read 12-11 15:30 to 15:38",
         fix="a reply about a deal, and a reply under an answer about one, search the deal again "
             "(ask_router.apply_event_reading)")
def test_a_reply_about_a_deals_terms_searches_the_deal():
    """"And what is the math? What price was stock sold" under an answer
    about CoreWeave's $3B placement was answered three times with "lower
    than the headline price": the turn carried the stock's data and nothing
    searched the placement."""
    bot = "→ CoreWeave (**$CRWV**) priced its **$3 billion** equity and warrant offering at **$60 per share**"
    turn = {"shape": "unknown", "tickers": ["CRWV"], "asked": "explain this part", "factual": True}

    def q(own):
        return f'[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n"{bot}"\n\n[Jordan\'s message to you]\n{own}'
    first = q("And what is the math? What price was stock sold")
    r = R.classify(first, turn=turn)
    assert r.shape == R.FOLLOW_UP and R.T_NEWS in [t for t, _ in r.prefetch]
    deal = {"request": True, "domain": "stock", "tickers": ["CRWV"], "asked": ["deal", "valuation"], "note": ""}
    out = R.apply_event_reading(r, first, deal, turn)
    assert [t for t, _ in out.prefetch] == [R.T_EVENT, R.T_SNAPSHOT, R.T_NEWS]
    assert "equity and warrant offering" in out.prefetch[0][1]["about"]
    # the third ask was read as a company figure: under an answer about the event it is still the event
    after = dict(turn, shape="follow_up", event="CoreWeave priced a $3 billion placement")
    third = q("So with the math what price was the stock actually sold at, it's not 60")
    figure = dict(deal, asked=["company_figure"])
    out = R.apply_event_reading(R.classify(third, turn=after), third, figure, after)
    assert out.prefetch[0][0] == R.T_EVENT and "CoreWeave priced a $3 billion placement" in out.prefetch[0][1]["about"]


@finding("audit17-A2-reminder-request-not-recognised", "audit run 17 A2 (12-09 21:00)",
         fix="a request to be told when something happens keeps its answer under one line saying no "
             "message will come (action_claims.notify_first)")
def test_a_request_to_be_told_when_something_happens_is_a_reminder_request():
    """"tell me as soon as avgo reports" got the report's rundown and no
    line saying the bot cannot notify anyone: the detector reads "ping me
    when" and not these."""
    from discord_bot import action_claims as AC
    rundown = "\u2192 **AVGO** reports Thu Dec 10 after the close."
    for q in ("tell me as soon as avgo reports", "remind me when avgo reports", "let me know when nvda drops"):
        assert AC.is_reminder_request(q), q
        assert AC.notify_first(rundown, q) == (AC.NOTIFY_LINE + "\n\n" + rundown, True), q
    # "tell me when X reports" asks for the date
    assert AC.notify_first(rundown, "tell me when avgo reports") == (rundown, False)


@finding("review-12-30-reminder-by-date-not-recognised", "owner's review of 12-28 to 12-30 (12-29 21:44)",
         fix="a reminder asked for by date is a reminder request (action_claims._WHEN)")
def test_a_reminder_asked_for_next_month_is_never_accepted():
    from discord_bot import action_claims as AC
    posted = "noted. January 29, 2027. we\u2019ll check if the thesis actually printed."
    assert AC.guard(posted, "remind me next month about this") == (AC.HONEST_LINE, True)


@finding("audit17-A1-vix-quote-before-the-open", "audit run 17 A1 (12-09 13:34, 12-11 13:09 and 13:10)",
         fix="an index print from after the last session is a live print (ask_tools.mark_live_index)")
def test_a_vix_print_before_the_open_is_not_called_its_last_close():
    """8:09 AM ET on 12-11: "VIX last close 25.71 (-2.0% that session)". It
    had closed at 26.23, up 26.5%. The VIX is computed overnight, and the
    S&P 500 is not."""
    from datetime import datetime, timezone
    from discord_bot import ask_tools as T
    from discord_bot import market_direction as MD
    from discord_bot import price_block as PB
    thu = date(2026, 12, 10)                                   # the last session before Friday's open

    def at(day, hour_utc, minute=0):
        return int(datetime(2026, 12, day, hour_utc, minute, tzinfo=timezone.utc).timestamp())
    vix = T.mark_live_index({"symbol": "^VIX", "price": 25.71, "change_pct": -1.98, "prev_close": 26.23},
                            at(11, 13, 8), "PRE-MARKET", thu)
    assert vix["data_freshness"] == "live_outside_session" and "not the last session's move" in vix["note"]
    assert PB.quote_line(vix, "PRE-MARKET") == "\u2192 **VIX** at **25.71** now, -2.0% from the last close."
    # the S&P 500's last print is Thursday's close: nothing changes for it
    spx = T.mark_live_index({"symbol": "^GSPC", "price": 7046.57, "change_pct": -2.91}, at(10, 21),
                            "PRE-MARKET", thu)
    assert "data_freshness" not in spx
    assert PB.quote_line(spx, "PRE-MARKET") == "\u2192 **SPX** last close **7,046.57** (-2.9% that session)."
    # a print from the evening session, the same day's date, is live too. The 4:15 PM close is not
    assert T.mark_live_index({"symbol": "^VIX", "price": 26.0}, at(11, 1, 30), "AFTER-HOURS",
                             thu)["data_freshness"] == "live_outside_session"
    assert "data_freshness" not in T.mark_live_index({"symbol": "^VIX", "price": 26.23}, at(10, 21, 15),
                                                     "AFTER-HOURS", thu)
    assert "data_freshness" not in T.mark_live_index({"symbol": "^VIX", "price": 26.0}, at(11, 15), "OPEN", thu)
    # the Nikkei's last print at 8 AM New York is its own close, hours old: not the level now
    assert "data_freshness" not in T.mark_live_index({"symbol": "^N225", "price": 50100.0}, at(11, 6, 30),
                                                     "PRE-MARKET", thu, now_ts=at(11, 13, 9))
    assert T.mark_live_index({"symbol": "^VIX", "price": 25.71}, at(11, 13, 8), "PRE-MARKET", thu,
                             now_ts=at(11, 13, 9))["data_freshness"] == "live_outside_session"
    # the one-line market read says the same
    ndx = {"symbol": "^NDX", "price": 25980.12, "change_pct": -3.25}
    line = MD.market_line({"status": "ok", "session": "PRE-MARKET", "quotes": [spx, ndx, vix]})
    assert line == ("\u2192 US stocks in the last session: **S&P 500** -2.9%, **Nasdaq-100** -3.2%, "
                    "**VIX** 25.71 now (-2.0% from its last close).")


@finding("audit17-A3-news-line-with-no-words", "audit run 17 A3 (12-11 13:10)",
         fix="a dated line with no words is no news line (news_tool.dated_lines, move_cause.fresh_lines)")
def test_a_date_and_a_publisher_with_nothing_between_them_is_not_posted():
    """"Dec 11: (CNN Business)." was posted as the reason for a 2.9% drop:
    the market search came back as four lines of a date and a publisher."""
    from discord_bot import move_cause as M
    from discord_bot import news_tool as N
    fri = date(2026, 12, 11)
    bare = "2026-12-11 (CNN Business)\n2026-12-11 (BNN Bloomberg)\n2026-12-11 (The Motley Fool)"
    assert N.dated_lines(bare, today=fri) == []
    # the words on the line below belong to the date above them
    split = "2026-12-11 (CNN Business)\nStocks fell after hot inflation data lifted Treasury yields."
    assert N.dated_lines(split, today=fri) == [
        "2026-12-11: Stocks fell after hot inflation data lifted Treasury yields (CNN Business)"]
    whole = "2026-12-11: Treasury yields rose after hot producer prices (Reuters)"
    assert N.dated_lines(whole + "\n" + bare, today=fri) == [whole]
    # a digest stored before the fix: the cause lines skip the empty ones
    news = {"status": "ok", "symbol": "MARKET", "digest": bare + "\n" + whole, "sources": []}
    assert M.fresh_lines(news, today=fri) == ["2026-12-11: Treasury yields rose after hot producer prices (Reuters)"]
    quotes = {"status": "ok", "session": "PRE-MARKET", "quotes": [
        {"symbol": "^GSPC", "price": 7046.57, "change_pct": -2.91},
        {"symbol": "^NDX", "price": 25980.12, "change_pct": -3.25}]}
    empty = {"status": "ok", "symbol": "MARKET", "digest": bare, "sources": []}
    body = M.build(R.market_prefetch(), [quotes, empty], "why are markets down", today=fri)
    out, _ = M.compose("\u2192 No reported cause.", body)
    assert "(CNN Business)" not in out and "found nothing on the US market" in out


def _league_week_13(asker: str) -> dict:
    """The league through week 13 of 2026 with the managers' names replaced:
    records and points for as Sleeper had them on 12-08 (the bottom two
    teams' points are placeholders), one week left, top 6 in."""
    rows = [("T01", 9, 4, 1807.88, "T04"), ("T02", 9, 4, 1777.94, "T07"), ("T03", 8, 5, 1780.50, "T06"),
            ("T04", 7, 6, 1670.46, "T01"), ("T05", 7, 6, 1669.30, "T08"), ("T06", 7, 6, 1659.88, "T03"),
            ("T07", 7, 6, 1602.62, "T02"), ("T08", 6, 7, 1656.66, "T05"), ("T09", 6, 7, 1654.60, "T10"),
            ("T10", 6, 7, 1519.38, "T09"), ("T11", 5, 8, 1500.00, "T12"), ("T12", 1, 12, 1300.00, "T11")]
    by_pf = sorted(rows, key=lambda r: -r[3])
    odds = {"T04": 0.74, "T09": 0.29}
    teams = [{"seed": i, "manager": m, "wins": w, "losses": l, "ties": 0, "points_for": pf,
              "points_against": 1600.0, "points_for_rank": by_pf.index(row) + 1,
              "points_per_game": round(pf / 13, 1), "remaining": [{"week": 14, "opponent": opp}],
              "playoff_odds": odds.get(m, 0.5), "expected_wins": w + 0.5}
             for i, (row) in enumerate(rows, 1) for (m, w, l, pf, opp) in [row]]
    return {"status": "ok", "topic": "table", "table": {
        "status": "ok", "through_week": 13, "regular_season_weeks": 14, "playoff_spots": 6, "weeks_left": 1,
        "week_in_progress": None, "is_current": True, "asker": asker, "teams": teams}}


@finding("audit17-F1-another-teams-margins", "audit run 17 F1 (12-08 19:21)",
         fix="one team's path to first place and the playoffs is posted by code (league_lines._path)")
def test_a_teams_path_is_computed_from_its_own_row():
    """"How can I make sure I win this league" from the 9th-place team was
    answered "you hold fragile margins of 67.84 ... and 1.16": the
    4th-place team's margins, worked by the model from the table."""
    from discord_bot import league_lines as L
    q = "how can I make sure I win this league"
    r = _route(q, FC, asker_manager="T09")
    assert r.shape == R.FANTASY and "table" in _league_topics(r)
    # the reading's plan carries the table whatever fact it put first
    lineup = R.apply_league_reading(r, q, _reading("league_lineup"), asker_manager="T09")
    assert "table" in _league_topics(lineup)
    lines = L.block_lines(_league_week_13("T09"), q)
    assert lines[0] == ("\u2192 **T09** is 9th of 12 at 6-7 through week 13, with **1,654.6** points for (8th). "
                        "Top 6 make the playoffs and 1 week is left.")
    assert lines[1] == ("\u2192 First place is out of reach: **T01** (9-4), **T02** (9-4) and **T03** (8-5) cannot "
                        "be caught, because **T09** can finish at most 7-7.")
    assert lines[2].startswith("\u2192 A playoff spot is not settled. My own estimate is **29%**")
    # its own gaps on points for: 51.98 ahead of one rival, 14.70 behind another
    assert "**T07** 7-6, 51.98 behind" in lines[3] and "**T05** 7-6, 14.70 ahead" in lines[3]
    assert "67.84" not in lines[3] and "1.16 " not in lines[3]
    assert lines[4] == "\u2192 Left to play: week 14 against **T10** (6-7, **116.9** a game)."
    # what is certain is said as certain, and only then
    top = L.block_lines(_league_week_13("T01"), "have I clinched the playoffs")
    assert any("has clinched a playoff spot" in ln for ln in top)
    last = L.block_lines(_league_week_13("T12"), "can I still make the playoffs")
    assert any("**T12** is eliminated" in ln for ln in last)
    # the league's odds are still the league's
    everyone = L.block_lines(_league_week_13("T09"), "what are everyone's playoff odds")
    assert everyone[0].startswith("\u2192 Playoff odds through week 13") and len(everyone) == 13
    # a lineup question that mentions the playoffs keeps the model's answer
    assert L.block_lines(_league_week_13("T09"), "who should I start to make the playoffs",
                         asked=["league_lineup"], about_asker=True) == []


@finding("audit17-F2-schedule-list-read-as-standings", "audit run 17 F2 (12-08 16:33)",
         fix="a first-place question about one team gets that team's path, and a schedule asked about "
             "one team gets its row (league_lines)")
def test_will_i_get_to_first_place_is_not_a_list_of_every_teams_opponent():
    """The reply got all twelve teams ranked by this week's opponent, and
    the room read rank 12 as last place."""
    from discord_bot import league_lines as L
    q = "If I drone strike my remaining opponents, will I get to first place"
    lines = L.block_lines(_league_week_13("T04"), q)
    assert lines[1] == ("\u2192 First place is out of reach: **T01** (9-4) and **T02** (9-4) cannot be caught, "
                        "because **T04** can finish at most 8-6.")
    assert len(lines) == 5 and not any(ln.startswith("\u2192 12.") for ln in lines)
    # the schedule asked about one team is that team's row
    mine = L.block_lines(_league_week_13("T04"), "do I have the toughest remaining schedule")
    assert mine == ["\u2192 **T04** (7-6) has week 14 left: T01. Those opponents have averaged **139.1** a week "
                    "through week 13, the hardest of 12 remaining schedules."]
    # asked of the league it is still the list, and the header says what the ranking is
    every = L.block_lines(_league_week_13("T04"), "who has the toughest remaining schedule")
    assert len(every) == 13 and "This ranks each team's opponents, not the standings." in every[0]


# ---- audit run 18 (2026-12-13T03:25Z to 2026-12-15T04:27Z) ----

@finding("audit18-A1-comparison-planned-on-the-wrong-stock", "audit run 18 A1 (12-14 15:19); room read: mocked",
         fix="several companies the reading and the message both name are each fetched, the reading's first "
             "leads, and the valuation words are word-bounded (ask_router.apply_stock_reading, _VALUATION)")
def test_a_comparison_question_is_planned_on_the_stock_it_asks_about():
    """"Is Wingstop more of a McDonald's type stock or more of a cava type
    stock" was planned on CAVA alone. The patterns read the one lowercase
    symbol. The reading named WING first, with MCD and CAVA, and the plan
    took the reading's fact and kept the patterns' ticker. Cava's multiples
    were posted as a "Valuation" line that names no company."""
    q = "is Wingstop more of a McDonald\u2019s type stock or more of a cava type stock"
    r = R.classify(q)
    new = R.apply_stock_reading(r, q, _stock_reading("WING", "valuation", "view", tickers=["WING", "MCD", "CAVA"]))
    # each company is in the plan with its own snapshot, the one asked about first
    assert new.tickers == ["WING", "MCD", "CAVA"] and new.shape == R.FOLLOW_UP
    assert new.reason == "reading: valuation, 3 companies' data and no rundown"
    assert [a.get("symbol") for a in _args(new, "lookup_ticker_snapshot")] == ["WING", "MCD", "CAVA"]
    assert _args(new, R.T_PRICE)[0]["symbols"] == ["WING", "MCD", "CAVA"]
    # a view asked of several also carries each company's notes
    view = R.apply_stock_reading(r, q, _stock_reading("WING", "view", tickers=["WING", "MCD", "CAVA"]))
    assert [a.get("symbol") for a in _args(view, R.T_RESEARCH)] == ["WING", "MCD", "CAVA"]
    # a company the message does not name is not fetched, and one stock keeps the one-stock plan
    one = R.apply_stock_reading(r, q, _stock_reading("CAVA", "valuation", tickers=["CAVA", "CMG"]))
    assert one.tickers == ["CAVA"] and one.reason == "reading: valuation, the stock's data and no rundown"
    # "type" is not "P/E": no valuation line is asked for by these words
    import re
    from discord_bot import price_block as PB
    assert not re.search(R._VALUATION, q, re.I)
    for words in ("odds HPE beats earnings", "what type of companies would that be", "were hype and zec the same price"):
        assert not re.search(R._VALUATION, words, re.I), words
    for words in ("what is the forward pe", "CAVA P/E", "nvda pe ratio", "what multiple does it trade at", "valuation?"):
        assert re.search(R._VALUATION, words, re.I), words
    # and a company line posted alone says whose figures it carries
    assert PB.named("\u2192 **Valuation:** P/E 10x.", "CAVA") == "\u2192 **CAVA valuation:** P/E 10x."


@finding("audit18-A2-contrast-read-as-a-denial", "audit run 18 A2 (12-14 15:19)",
         fix="'rather than' denies a stake or a deal, not ownership of stores (absence_claims._RATHER_NOUN)")
def test_a_contrast_is_not_a_denial():
    """The first draft answered the question. The denial check read "rather
    than direct store ownership" as a denied stake, a web-only retry was
    forced, and the retry's answer was about the other company."""
    from discord_bot import absence_claims as A
    draft = ("\u2192 **Business model:** Wingstop is a franchisor, running a near-100% franchised system where "
             "revenue flows primarily from royalties and ad-fund fees rather than direct store ownership, whereas "
             "Cava owns and operates almost all of its restaurants.")
    assert not A.check(draft, "")[1]
    # the denial the pattern was written for is still one
    assert A.check("The Pentagon holds contracts rather than a direct equity stake in the company.", "")[1]


@finding("audit18-F1-league-odds-during-a-week-in-progress", "audit run 18 F1 (12-14 00:10); room read: mocked",
         fix="the league's odds use the one-team view's rule for 100% and 0% and say when a week is in "
             "progress (league_lines._playoffs, _settled)")
def test_league_odds_say_a_week_is_in_progress_and_what_is_not_settled():
    """Asked on the Sunday evening of the last regular-season week: the
    odds were through the week before, no line said the week being played
    was not counted, and "100%" and "0%" were posted for teams whose
    records had settled nothing (the one-team view says over 99% and
    under 1% there, and says the week in progress is not counted)."""
    from discord_bot import league_lines as L
    res = _league_week_13("T03")
    res["table"]["week_in_progress"] = 14
    for t in res["table"]["teams"]:
        t["playoff_odds"] = {"T03": 1.0, "T10": 0.0}.get(t["manager"], t["playoff_odds"])
    lines = L.block_lines(res, "based on current standings who\u2019s projected to go to playoffs")
    assert lines[0].startswith("\u2192 Playoff odds through week 13")
    assert any("Week 14 is in progress and is not counted" in ln for ln in lines)
    assert "**over 99%**" in next(ln for ln in lines if "**T03**" in ln)
    assert "**under 1%**" in next(ln for ln in lines if "**T10**" in ln)
    # where the records alone decide it, it is said plainly
    done = _league_week_13("T01")
    for t in done["table"]["teams"]:
        t["playoff_odds"] = {"T01": 1.0, "T12": 0.0}.get(t["manager"], t["playoff_odds"])
    lines = L.block_lines(done, "what are everyone's playoff odds")
    assert "**100%**" in next(ln for ln in lines if "**T01**" in ln)
    assert "**0%**" in next(ln for ln in lines if "**T12**" in ln)
    assert not any("in progress" in ln for ln in lines)


@finding("owner-2026-12-15-working-notes-posted", "owner's screenshot, 12-15 13:32 (a gif under the PPI alert)",
         fix="the model's working notes are cut from the answer in code (plan_leak.cut), and a reply that is "
             "only a reaction gets no print figures (dated_facts.print_keys, follow_up.reacts)")
def test_working_notes_are_cut_and_a_gif_gets_no_print_figures():
    """The answer opened with the model's notes to itself: the tone
    directive read back, the asker called "the user", orders to itself,
    joined to the first arrow with nothing between. The print's figures
    were then recited to a member who had posted a gif."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from discord_bot import dated_facts as F, plan_leak as P
    posted = ("Dial 0 (straight, no unprovoked heat). The user posted a Gordon Ramsay gif (\"Bully\") in "
              "response to the hot PPI print rundown.\nAnswer plainly and accurately from the PPI print data.\n\n"
              "- Core PPI +0.4% m/m vs +0.2% expected, 4.9% y/y\n- Headline PPI -0.1% m/m vs -0.1% expected, "
              "5.7% y/y\n\nKeep it direct, concise, and dense. No fluff.\u2192 **Core PPI** rose **+0.4%** on the "
              "month.\n\n\u2192 **Headline PPI** dropped **-0.1%** matching expectations.")
    kept, cut = P.cut(posted)
    assert cut and kept.startswith("\u2192 **Core PPI** rose") and kept.endswith("matching expectations.")
    assert "Dial" not in kept and "user" not in kept and "fluff" not in kept
    # an answer with no notes is not touched
    plain = "\u2192 **Core PPI** rose **+0.4%**.\n\n\u2192 The user base of the app grew 12%."
    assert P.cut(plain) == (plain, 0)
    # the gif itself asks nothing about the print
    posts = {"ppi": {"day": "2026-12-15", "content": "Nov PPI: Hotter than expected",
                     "lines": ["Core PPI +0.4% on the month vs +0.2% expected"]}}
    own = "https://klipy.com/gifs/gordon-ramsay-bully"
    q = ('[MESSAGE BEING REPLIED TO \u2014 from omniwiz \u2014 user_id 1]\n"@everyone Nov PPI: Hotter than expected"'
         "\n\n[Alex's message to you]\n" + own)
    at = datetime(2026, 12, 15, 8, 32, tzinfo=ZoneInfo("America/New_York"))
    assert F.print_note(own, q, at, posts) == ""
    assert F.print_note("how hot is that", q.replace(own, "how hot is that"), at, posts).startswith("PRINT FACTS")


def _plain_reading(domain, asked, tickers=(), request=True):
    return {"v": 3, "request": request, "domain": domain, "tickers": list(tickers), "members": [],
            "asked": list(asked), "note": ""}


def _vetoed(q, reading, ch="stonks-yapping", **kw):
    r = _route(q, ch, **kw)
    assert R.ticker_veto_wanted(r, q), (q, r.reason)
    out = R.apply_ticker_veto(r, q, reading)
    if R.stock_reading_wanted(out):
        out = R.apply_stock_reading(out, q, reading)
    return r, out


@finding("room-2026-12-18-opex-psa", "room read 12-18 12:56, 13:00 and 15:04", fix="apply_ticker_veto, 2026-12-19")
def test_a_capitalised_word_the_reading_does_not_call_a_ticker_is_dropped():
    # options expiry read as the Tradr OPEX fund, a pistol as Public Storage
    for q, reading in (("is it worth trading any 0DTE today since its OPEX",
                        _plain_reading("market", ["trading_rules", "view"])),
                       ("what can you tell me about the PSA X5.7",
                        _plain_reading("general", ["definition", "general_fact"]))):
        r, out = _vetoed(q, reading)
        assert r.tickers and out.shape == R.UNKNOWN and not out.tickers and not out.prefetch, q
    # the follow-up after the asker said he meant quad witching kept the fund
    q = ('[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n"→ Quad witching brings heavy volume.'
         '\n\nData: Google search"\n\n[Wock\'s message to you]\nRight, is it worth to trade any 0dte today bc of this')
    turn = {"shape": "follow_up", "tickers": ["OPEX"], "factual": True,
            "asked": "is it worth trading any 0DTE today since its OPEX"}
    r, out = _vetoed(q, _plain_reading("market", ["trading_rules", "options_contract"]), turn=turn)
    assert r.tickers == ["OPEX"] and not out.tickers and not out.prefetch
    # a ticker the reading names, a stock question, a cashtag, a failed reading: the route stands
    q = "what can you tell me about the PSA X5.7"
    r = _route(q, "stonks-yapping")
    assert R.apply_ticker_veto(r, q, _plain_reading("general", ["what_it_does"], ["PSA"])) is r
    assert R.apply_ticker_veto(r, q, _plain_reading("stock", ["what_it_does"])) is r
    assert R.apply_ticker_veto(r, q, None) is r
    assert not R.ticker_veto_wanted(_route("what is $PSA"), "what is $PSA")


@finding("room-2026-12-17-check-this", "room read 12-17 22:29", fix="apply_ticker_veto, 2026-12-19")
def test_a_request_under_a_claim_is_not_a_reaction():
    q = ('[MESSAGE BEING REPLIED TO — from Monsoon — user_id 3]\n"Micron said, “we not gonna comment on guidance  “"'
         "\n\n[Wock's message to you]\ncheck this please")
    r, out = _vetoed(q, _plain_reading("stock", ["earnings_result", "earnings_expectation"], ["MU"]))
    assert r.reason.startswith("reaction to a") and out.shape == R.EARNINGS_DATE and out.tickers == ["MU"]
    assert R.T_NEWS in _tools(out)
    # a reaction the reading also calls one keeps the price
    assert R.apply_ticker_veto(r, q, _plain_reading("stock", ["none"], ["MU"], request=False)) is r
    # a request about the room keeps the price, one about something else is the
    # catch-all for the model reader to read
    assert R.apply_ticker_veto(r, q, _plain_reading("stock", ["chat_quote"], ["MU"])) is r
    out = R.apply_ticker_veto(r, q, _plain_reading("general", ["general_fact"]))
    assert out.shape == R.UNKNOWN and not out.reason and not out.prefetch
    # the replay's other cases: a reading that names no ticker keeps the stock
    out = R.apply_ticker_veto(r, q, _plain_reading("stock", ["earnings_result"]))
    assert out.tickers == ["MU"] and out.pattern_shape == R.UNKNOWN


def test_the_veto_leaves_a_cashtag_an_index_and_a_fund_alone():
    # a cashtag in the message replied to, for a ticker carried from it
    q = '[MESSAGE BEING REPLIED TO — from Sam — user_id 3]\n"$PSA breaking out"\n\n[Wock\'s message to you]\nthoughts?'
    r = _route(q, "stonks-yapping")
    assert r.tickers == ["PSA"]
    assert R.apply_ticker_veto(r, q, _plain_reading("general", ["general_fact"])) is r
    # a reaction under a post about an index or a fund keeps its quote
    for sym in ("SPX", "SPY"):
        r = R.Route(shape=R.UNKNOWN, tickers=[sym], reason="reaction to an answer about a ticker: price only")
        assert not R.ticker_veto_wanted(r, "so what does this mean for tomorrow")


# ---- the trade log read as wins (owner's acceptance criteria, 2026-12-31) ----

_WHO = 960001
_WHO_CH = 960000001


def _screens(cases):
    """Each (ticker, contract, caption, screen, percentage as read) stored
    through the writer as a close, then counted. The screens are invented,
    in the shape of the ones misread."""
    from datetime import datetime, timedelta, timezone

    import db
    conn = db.get_connection()

    def clean():
        conn.execute("DELETE FROM analyst_trades WHERE author_id = ?", (_WHO,))
        conn.execute("DELETE FROM chat_messages WHERE author_id = ?", (_WHO,))
        conn.commit()
    clean()
    now = datetime.now(timezone.utc)
    try:
        for i, (ticker, ct, strike, caption, screen, gain) in enumerate(cases):
            mid, at = 960000100 + 10 * i, (now - timedelta(hours=20 - i)).isoformat()
            conn.execute("INSERT INTO chat_messages (discord_message_id, channel_id, channel_name, author_id, "
                         "author_username, author_display, content, posted_at, image_ocr_text, image_ocr_status) "
                         "VALUES (?, ?, 'gains', ?, 'm', 'M', ?, ?, ?, 'success')",
                         (mid, _WHO_CH, _WHO, caption, at, screen))
            conn.commit()
            db.record_analyst_trade(
                discord_message_id=mid, discord_attachment_id=mid + 1, author="m", author_id=_WHO,
                posted_at=at, image_url="https://x/y.png", caption=caption, is_trade=True, gemini_json={},
                ticker=ticker, contract_type=ct, strike=strike, action="close", gain_pct=gain,
                tracking_mode="member")
        tally = db.trade_tally(author_ids=[_WHO], days=30)
        return tally, db.biggest_trades(author_ids=[_WHO])
    finally:
        clean()


@finding("scoreboard-2026-12-30-quote-card", "audit 12-31", fix="exit_evidence.percent_field, 2026-12-31")
def test_a_million_percent_quote_card_is_no_win():
    card = "TEXT:\n9,000 Call\n$90.00 +\nBreakeven\n9,090.00\nTo breakeven\n+0.05%\n+{}% Today"
    t, big = _screens([("SPX", "call", 9000.0, "", card.format("1,200,000.00"), 1200000.0),
                       ("SPX", "call", 9100.0, "", card.format("2,100,000.00"), 2100000.0)])
    assert (t["wins"], t["exits"], t["avg_win_pct"]) == (0, 0, None)
    assert big["trades"] == [] and big["exit"] is None


@finding("ledger-2026-12-18-held-screens", "audit 12-31", fix="exit_evidence, 2026-12-31")
def test_two_screens_of_a_held_position_are_no_close():
    held = ("TEXT:\nSPY $700 Call\nYour position\nContracts\n+3\nAverage cost\n$0.07\nToday's return\n"
            "+$40.00 (+180.00%)\nTotal return\n+$39.00 (+170.00%)\nSimulate my returns\nExercise\nTrade")
    t, _ = _screens([("SPY", "call", 700.0, "look at her go", held, 170.0),
                     ("SPY", "call", 700.0, "look at her go", held.replace("180.00", "200.00"), 200.0)])
    assert (t["wins"], t["losses"], t["exits"]) == (0, 0, 0)


@finding("ledger-2026-12-17-unrealized-perp", "audit 12-31", fix="exit_evidence.percent_field, 2026-12-31")
def test_an_unrealized_return_beside_a_realized_amount_is_no_win():
    perp = ("TEXT:\nXYZUSDT Short 10X\nUnrealized PnL(ROE)\n+200.00 USDT\n(+30.50%)\nRealized PnL\n+900.00 USDT\n"
            "Entry Price\n84.00\nQty\nClose\nFlash Close")
    for caption in ("ended up fine", "closed half"):
        t, big = _screens([("XYZ", "crypto", None, caption, perp, 30.5)])
        assert (t["wins"], t["winning_exits"], big["trades"], big["exit"]) == (0, 0, [], None), caption
    # the same screen with the percentage under the realized field, position closed
    done = perp.replace("Unrealized PnL(ROE)\n+200.00 USDT\n(+30.50%)\n", "").replace(
        "+900.00 USDT", "+900.00 USDT\n(+41.20%)")
    t, _ = _screens([("XYZ", "crypto", None, "closed it", done, 41.2)])
    assert (t["wins"], t["avg_win_pct"]) == (1, 41.2)


@finding("ask-2026-12-30-highest-win", "ask log 12-30 20:27", fix="trade_tally big_lines, 2026-12-31")
def test_the_highest_win_ever_is_one_trade_and_never_an_average():
    from discord_bot import trade_tally as TT
    spec = TT.parse("Who has the highest % call out win ever ?")
    assert spec and spec["big"] == "win" and spec["callouts"]
    trade = {"trader": 7, "ticker": "XYZ", "contract_type": "call", "strike": 215.0, "gain_pct": 350.0,
             "posted_at": "2026-11-04T15:00:00", "callout": True}
    lines = TT.lines({"status": "ok", "big": "win", "callouts": True, "names": {7: "**M**"}, "subject": "",
                      "window_label": "", "contract_type": None, "ticker": None, "in_channel": "",
                      "found": {"trades": [trade], "callout": None, "exit": None, "uncalled": None,
                                "log_starts": "2026-05-03"}})
    assert lines[0] == "→ Biggest winning callout on record: **M** XYZ 215C, **+350%**, closed Nov 4"
    assert not any(w in " ".join(lines).lower() for w in ("average", "avg"))


@finding("ask-2026-12-30-scoreboard-sql", "ask log 12-30 20:27", fix="data_access.TRADE_COLUMNS, 2026-12-31")
def test_performance_cannot_be_counted_from_the_models_sql():
    import data_access as D
    from discord_bot import ask_tools as A
    assert "trade_scoreboard" not in D.OPEN_TABLES
    for q in ("SELECT author, AVG(gain_pct) FROM trade_scoreboard GROUP BY author",
              "SELECT author, SUM(gain_pct > 0) FROM analyst_trades GROUP BY author"):
        assert "lookup_trade_log" in D.trade_result_error(q)
    # who traded what, and when, stays open to it
    assert D.trade_result_error("SELECT author, ticker, posted_at, entry_price FROM analyst_trades") is None
    desc = str(A._build_query_data_tool())
    assert "analyst_trades" in desc and "trade_scoreboard" not in desc


@finding("ledger-2026-12-21-first-price", "audit 12-31", fix="positions._lot_for, rederive_exits, 2026-12-31")
def test_a_sale_is_measured_from_its_own_entry_and_not_the_first_one_logged():
    from analyst_log import positions as P
    base = {"ticker": "XYZ", "contract_type": "call", "strike": 800.0, "extraction_source": "image", "caption": ""}
    log = [("12-14T15:10", "open", "2026-12-14", 2.6), ("12-21T15:25", "open", "2026-12-21", 2.0),
           ("12-21T15:34", "close", "2026-12-21", 2.5), ("12-21T15:45", "open", "2026-12-21", None),
           ("12-21T15:51", "close", "2026-12-21", 4.6)]
    rows = [dict(base, id=i, posted_at=f"2026-{at}:00", action=a, expiry=x, price=px, gain_pct=None)
            for i, (at, a, x, px) in enumerate(log)]
    got = P.position_of(P.build(rows))
    assert [P.entry_price(got[i]) for i in (0, 2, 4)] == [2.6, 2.0, None]
    assert got[0]["status"] == "expired_no_exit"        # the first week's was never sold


@finding("ledger-2026-12-23-weekly-root", "audit 12-31", fix="positions.root, 2026-12-31")
def test_an_entry_on_the_index_and_a_sale_on_its_weekly_root_are_one_trade():
    from datetime import date
    from analyst_log import tally as T
    base = {"author_id": 7, "contract_type": "call", "strike": 7000.0, "expiry": "2026-12-23"}
    t = T.build([dict(base, id=1, ticker="SPX", action="open", posted_at="2026-12-23T20:44:00"),
                 dict(base, id=2, ticker="SPXW", action="close", gain_pct=95.0, posted_at="2026-12-23T20:46:00")],
                since="2026-12-01", today=date(2026, 12, 31))
    assert (t["wins"], t["callout_wins"], t["expired_no_exit"]) == (1, 1, 0)


@finding("ledger-evidence-block-under-a-joke", "ask log 12-03 05:18, 12-30 00:27 and 20:21",
         fix="rank_evidence.wanted, 2026-12-31")
def test_a_lookup_that_fed_a_joke_puts_no_record_under_it():
    """A member asked whether someone deserved to be fired. The model looked
    the asker up for material, and the joke went out over the asker's racism
    rank, trade record and two of their messages."""
    from discord_bot import rank_evidence as E
    looked_up = {"mode": "single_user", "users": [{
        "display_name": "M", "user_id": 1, "trader_rank": 14, "trader_rank_total": 61,
        "trader_evidence": {"wins": 0, "losses": 0, "ghosted": 3, "receipt_points": 0, "window_days": 21},
        "racism_rank": 2, "racism_rank_total": 31,
        "racism_evidence": {"race_edged": 147, "racial_slurs": 73, "messages": 2639, "per_100": 5.6,
                            "window_days": 30, "coverage": 1.0, "examples": [{"date": "2026-12-30", "text": "x"}]}}]}
    joke = ("playing roulette with your Q4 bonus on 0DTE micron puts while your boss thinks you're modeling DCFs "
            "is a quick way to find out what severance looks like.")
    assert E.footer(joke, [looked_up], "Deserves to get fire ?") == ""
    # the next question that night asked for the rank, and keeps its record
    assert "racism #2/31" in E.footer("you're right behind him at #2.", [looked_up], "Who is ranked #1 in chat")
