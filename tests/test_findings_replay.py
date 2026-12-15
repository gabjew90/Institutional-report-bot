"""Every finding, replayed (2026-12-09, the second half of the loop in the
owner's direction of 2026-12-08: "turn each room-outcome and QC finding into
a replay test so a fixed miss can't come back").

A finding is an answer the nightly room read says did not land
(discord_bot/room_outcome.py) or a row of a quality audit. Each one is in
exactly one of three lists here:

- a function under `@finding(...)`: the question is run again through the
  code that decides its answer (the router, the reading's plan, the lines
  code posts, a dated-facts block) and the fixed behaviour is asserted. An
  `open` finding is a strict expected failure: the test states what fixed
  looks like, fails today, and the run goes red the day it passes until its
  status is changed to fixed.
- COVERED: fixed, and pinned by a test that already lives beside its module.
- NO_CHECK: nothing code decides can be asserted yet, with the reason. The
  model's own wording, a feed or an uploader, a decision that is the
  owner's, or code that is not built.

What a replay cannot show: the words the model writes. A finding whose
cause was the model as the source of a fact stays in NO_CHECK until code
owns that fact, which is the point of the plan.

Scope when written: the 41 answers the room read flagged from 2026-11-09 to
2026-12-09 and the rows of audit run 16 (2026-12-08). Earlier audits' fixes
are pinned by the tests written with them. A new finding gets its entry
here in the change that fixes it, or as `open` when it is only recorded.

`py -3.12 tests/test_findings_replay.py` prints the counts.
"""
from __future__ import annotations

import importlib
import pathlib
import sys
from datetime import date

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))   # for the run by hand

from discord_bot import ask_router as R

FC = "fantasy-football"
REGISTRY: list[dict] = []


def finding(fid: str, source: str, status: str = "fixed", fix: str = ""):
    assert status in ("fixed", "open"), status

    def deco(fn):
        REGISTRY.append({"id": fid, "source": source, "status": status, "fix": fix, "check": fn.__name__})
        if status == "open":
            return pytest.mark.xfail(strict=True, reason=f"open finding: {fid}")(fn)
        return fn
    return deco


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


# ------------------------------------------------------------------ fixed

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


COVERED = [
    ("owner-2026-12-15-ppi-title-ignored-the-revision", "owner, 2026-12-15 (the November PPI alert)", "2026-12-15",
     "tests.test_print_alerts::test_golden_dec15_ppi_a_hot_month_cancelled_by_a_revision"),
    ("audit18-M1-one-date-on-two-messages", "audit run 18 M1 (profiles of 12-14 and 12-15)", "2026-12-14",
     "tests.test_profile_guards::test_a_bullet_from_two_days_gives_both_dates"),
    ("audit17-C1-monday-sheet-economic-unavailable", "audit run 17 C1 (sheets for 11-16, 12-07, 12-14)", "2026-12-13",
     "tests.test_calendar_data::test_with_no_feed_the_monday_sheet_reads_the_agencies_schedule"),
    ("owner-2026-12-13-purge-report-channel", "owner, 2026-12-13 (the purge's count posted in the stocks room)",
     "2026-12-13",
     "tests.test_analyst_purge::test_the_report_goes_to_the_ops_channel_and_only_when_rows_were_deleted"),
    ("room-2026-12-10-denied-a-reported-debt-raise", "room read 12-10 18:50 (the answer of 18:50:57)", "2026-12-11",
     "tests.test_absence_claims::test_a_denial_of_something_announced_is_read_whatever_the_thing_is"),
    ("room-2026-12-10-reply-to-the-cpi-alert", "room read 12-10 13:33", "2026-12-10",
     "tests.test_dated_facts::test_the_response_check_accepts_a_figure_the_block_carries"),
    ("harness-2026-12-10-reaction-from-articles", "harness run 12-10 21:07", "2026-12-10",
     "tests.test_dated_facts::test_the_reaction_line_is_posted_for_todays_session_only"),
    ("process-2026-12-10-calendar-waited-on-fred", "worker log 12-10 13:33", "2026-12-10",
     "tests.test_fred_actuals::test_one_timeout_skips_fred_instead_of_waiting_once_per_series"),
    ("print-2026-12-09-fomc-title-mixed-signals", "the 12-09 FOMC alert, owner", "2026-12-09 night",
     "tests.test_print_alerts::test_fomc_truth_table"),
    ("trades-2026-12-stale-expiry-closes", "check of stored closes against the feed", "2026-12-09 night",
     "tests.test_expiry_recheck::test_a_close_that_is_the_day_befores_is_corrected"),
    ("print-2026-12-09-fomc-alert-not-posted", "live check of the 12-09 FOMC alert", "e50847689",
     "tests.test_print_watch::test_todays_statement_is_found_in_the_feed_on_a_one_digit_day"),
    ("audit16-A4-slur-board", "audit run 16 A4", "2026-12-08 stopgap",
     "tests.test_room_rank::test_a_board_asked_for_by_the_word_itself_runs"),
    ("audit16-F3-total-points", "audit run 16 F3", "bc32e0d24",
     "tests.test_league_plan::test_a_teams_points_are_its_total_rank_average_high_and_low"),
    ("audit16-F5-last-result", "audit run 16 F5", "bc32e0d24",
     "tests.test_league_plan::test_the_last_result_is_posted_when_no_week_is_in_progress"),
    ("audit16-P3-profile-bundle", "audit run 16 P3", "c152eb808",
     "tests.test_profile_lane::test_a_line_separator_in_a_message_does_not_split_a_row"),
    ("room-2026-11-30-pdf-attachments", "room read 11-30 23:04 to 23:06; audit run 15 A2", "dce1f1ec7",
     "tests.test_ask_pdf_attachment::test_a_pdf_becomes_its_text"),
    ("audit15-A1-screens-of-held-positions", "room read 11-30 22:51; audit run 15 A1", "c9d31b191",
     "tests.test_holdings::test_three_members_who_only_showed_their_position_all_hold_it"),
    ("room-2026-12-08-fed-question", "room read 12-08 19:42", "6a917cb28",
     "tests.test_dated_facts::test_the_block_is_for_questions_about_the_fed"),
    ("audit16-F2-lowest-projected", "room read 12-08 02:25; audit run 16 F2", "2026-12-09",
     "tests.test_week_rank::test_every_team_is_ranked_and_a_close_pair_is_not_called"),
    ("audit16-F2-told-it-missed-a-team", "room read 12-08 02:25; audit run 16 F2", "2026-12-09",
     "tests.test_week_rank::test_a_pushback_under_a_league_answer_asks_the_question_again"),
]

# ------------------------------------------------- nothing to assert yet
# kind: model (the model's own words or judgment), process (a feed, a job,
# the uploader), owner (waits on a decision), unbuilt (code will decide it,
# and the code is not written).

NO_CHECK = [
    # the room read, 2026-11-09 to 2026-12-09
    ("room-2026-11-09-net-worth-ranks", "room read 11-09 22:46", "open", "model",
     "figures from web pages, called inaccurate by a member; not verified either way"),
    ("room-2026-11-11-dollar-return", "room read 11-11 14:22", "open", "model",
     "arithmetic over a caller's trades; the tally lists dollars per contract since 2026-11-11"),
    ("room-2026-11-12-adding-down", "room read 11-12 15:50", "open", "model", "a reaction to a stock view; cause not found"),
    ("room-2026-11-13-why-it-shut-down", "room read 11-13 21:10", "open", "model",
     "the asker asked for the reason again after a web answer"),
    ("room-2026-11-16-odds-as-a-percentage", "room read 11-16 17:27", "open", "owner",
     "whether the bot states a probability as a percentage is the owner's call"),
    ("room-2026-11-23-positions-list", "room read 11-23 21:51", "open", "model",
     "a view on several positions left one out"),
    ("room-2026-11-24-denied-a-real-article", "room read 11-24 19:12 and 19:15", "open", "model",
     "a denial in the room's register that a published article contradicted"),
    ("room-2026-12-01-same-news-asked-twice", "room read 12-01 14:46", "open", "model",
     "another member asked for the same news a minute later; no fault found in the answer"),
    ("audit16-A1-position-value", "room read 12-01 16:40 and 16:41; audit run 16 A1", "open", "unbuilt",
     "what a dated purchase is worth now: no code computes it, and the kept-draft rule cut the line that did. "
     "Measured 2026-12-10: 2 of 1,155 logged questions, both this one incident, and the plan of 12-09 now "
     "answers it directly with the model's multiplication, so a search and a computed line wait for a second case"),
    ("audit16-A8-call-premium", "room read 12-02 20:25; audit run 16 A8", "open", "unbuilt",
     "the options summary carries no dollar premium"),
    ("room-2026-12-05-guess-the-coin", "room read 12-05 16:19", "open", "model", "a guessing game"),
    ("room-2026-12-09-term-defined-wrong", "room read 12-09 15:00", "open", "model", "a trading term defined wrongly"),
    ("room-2026-12-10-gamma-flip", "room read 12-10 14:57", "open", "model",
     "no feed carries dealer gamma and the answer said so, then named an open-interest zone the chain summary "
     "does not hold (it has totals, not strikes). No such question in 1,155 before it"),
    # audit run 17 (2026-12-08T16:29Z to 2026-12-13T03:25Z), recorded and not fixed: the owner picks
    ("audit17-A4-reaction-under-a-trade-log-post", "audit run 17 A4 (12-10 14:35)", "open", "unbuilt",
     "a one-word reaction under the bot's own 'Logged: OPEN ...' post got the stock's price and a research "
     "rundown: that post is no answer, and the price-only route still let the model fetch research"),
    ("audit17-A5-member-phrase-defined", "audit run 17 A5 (12-09 14:50, two answers)", "open", "model",
     "a member's phrase ('2 dots') was defined as standard shorthand for two rate cuts with no source, and "
     "the dot count was 18 where the bot's answer 21 minutes earlier said 19"),
    ("audit17-A6-decision-already-out", "audit run 17 A6 (12-09 20:22)", "open", "model",
     "'FOMC is landing today' 82 minutes after the decision was posted: the question named no Fed word, so "
     "the dated Fed block was not in the turn"),
    ("audit17-A7-grades-on-balance-sheet-figures", "audit run 17 A7 (12-09 20:31, 12-11 15:21)", "open", "owner",
     "'a massive $66.2B in total debt against just $4.23B in cash', 'robust coverage', and 'Wait on both "
     "names' to a would-you-buy question: the grade check reads a grade word next to the metric's name, not "
     "one in front of its figure, and whether the bot gives a buy or wait is the owner's call"),
    ("audit17-F3-broken-bold-around-a-projection", "audit run 17 F3 (12-08 19:21, 20:05)", "open", "unbuilt",
     "'**Zay Flowers (**16.7**)**': the model bolded a name and its figure together and the figure bolding "
     "split it"),
    ("room-2026-12-11-warrant-value", "room read 12-11 15:30 to 15:38", "open", "unbuilt",
     "what a share cost net of the warrants sold with it: the event search posts the terms and says no page "
     "states a net price. An estimate of the warrant's value (an option model on the stock's own volatility) "
     "is not built: one incident"),
    # audit run 18 (2026-12-13T03:25Z to 2026-12-15T04:27Z): A1, A2, F1 and M1 were fixed on 12-14, these wait
    ("audit18-A3-halt-resumption-time", "audit run 18 A3 (12-14 21:43)", "open", "unbuilt",
     "after a 20% market-wide halt 'trading remains frozen until the market reopens at 9:30 AM ET': the "
     "exchanges' rule filings of September 2026 put the resumption at 4:00 AM ET or later on the next trading "
     "day. The dated trading-hours list does not carry the halt rules, and a circuit-breaker question does "
     "not get the block"),
    ("audit18-A4-reply-read-without-its-scenario", "audit run 18 A4 (12-14 21:43)", "open", "model",
     "'what happens to my 0DTE' under an answer about a market-wide halt was answered as a plain expiry "
     "question ('the option is gone'), and the next member took it that puts cannot pay in a halt"),
    ("audit18-A5-spac-price-from-memory", "audit run 18 A5 (12-14 18:54)", "open", "unbuilt",
     "a past corporate event asked on a price-history route: the reading said corporate_event, the event "
     "search runs on other shapes only, the model gave the SPAC price and sponsor from memory (both right) "
     "and the footer credited the price feed for them"),
    ("audit18-A6-levels-in-desk-idiom", "audit run 18 A6 (12-14 23:46)", "open", "model",
     "a where-does-it-bottom question answered in desk idiom with levels of the model's own. The window's "
     "low was in the price payload and not stated, and the unverified-figures hedge was posted under a "
     "live quote"),
    ("audit18-F2-losers-bracket-format", "audit run 18 F2 (12-14 14:20)", "open", "unbuilt",
     "the league's own consolation bracket is in Sleeper's API and no topic of the league tool fetches it: "
     "the format was described in general terms"),
    ("audit18-P1-no-research-since-12-08", "audit run 18 P1", "open", "process",
     "no research arrived from 12-09 to 12-14, so the pulses of 12-10, 12-11 and 12-14 were light"),
    ("room-2026-12-14-joke-about-the-question", "room read 12-14 16:40", "fixed", "model",
     "the reader's false alarm: a member joked about the question asked, not about the answer. Nothing to fix"),
    # audit run 16 rows not listed above
    ("audit16-A6-link-summary", "audit run 16 A6", "open", "unbuilt",
     "a link in the question is neither read by code nor refused, outside one site"),
    ("audit16-A9-unsourced-name", "audit run 16 A9", "open", "model", "a company named with no source in the turn"),
    ("audit16-A10-carried-figure", "audit run 16 A10", "open", "unbuilt",
     "a percentage carried from the bot's earlier answer where its own two numbers give another"),
    ("audit16-A11-no-news-cause", "audit run 16 A11", "open", "model", "an invented cause beside a true no-news line"),
    ("audit16-A12-price-levels", "audit run 16 A12", "open", "model", "support levels with no source"),
    ("audit16-A13-own-sql", "audit run 16 A13", "open", "unbuilt",
     "a member's current positions built from the model's own SQL: the room domain of the plan"),
    ("audit16-A15-picked-contracts", "audit run 16 A15", "open", "owner", "whether the bot names option contracts"),
    ("audit16-A16-wrong-trader", "audit run 16 A16", "open", "model", "a jab about a trade that was another member's"),
    ("audit16-A17-rundown-on-a-narrow-reply", "audit run 16 A17", "open", "unbuilt",
     "the asked fact first on stock questions"),
    ("audit16-A18-acronym-as-ticker", "audit run 16 A18", "open", "unbuilt",
     "a bracketed acronym the sentence explains is read as a dead ticker"),
    ("audit16-A19-market-line-on-a-split", "audit run 16 A19", "open", "unbuilt",
     "the index line posted above an answer about one company's split"),
    ("audit16-A20-literal-asterisks", "audit run 16 A20", "open", "unbuilt", "a rendering slip"),
    ("audit16-A21-zero-revenue-consensus", "audit run 16 A21", "open", "unbuilt",
     "a zero estimate from a feed posted as the consensus: facts checked on entry"),
    ("audit16-A23-small-model-errors", "audit run 16 A23", "open", "model", "five small errors of the model's own"),
    ("audit16-A24-target-with-no-new-value", "audit run 16 A24", "open", "unbuilt",
     "a stored target cut 'from' a price posted as cut 'to' it: facts checked on entry"),
    ("audit16-A25-estimated-date-as-set", "audit run 16 A25", "open", "unbuilt",
     "a projected report date posted as announced: facts checked on entry"),
    ("audit16-F2-game-clock", "audit run 16 F2", "open", "owner",
     "a team's live estimate has no game clock; a feed that carries one is the owner's call"),
    ("audit16-F4-two-lineups-as-one", "audit run 16 F4", "open", "model", "two teams' players written as one lineup"),
    ("audit16-F6-player-name", "audit run 16 F6", "open", "model", "a player's first name wrong"),
    ("audit16-M1-one-line-rejects-a-draft", "audit run 16 M1", "open", "owner",
     "dropping only the offending line of a profile draft"),
    ("audit16-M2-chart-commands-as-voice", "audit run 16 M2", "open", "unbuilt", "chart commands quoted as Voice lines"),
    ("audit16-M3-sweep-log", "audit run 16 M3", "open", "unbuilt", "the sweep logs code-written lines as dropped"),
    ("audit16-M4-rank-paragraphs", "audit run 16 M4", "open", "owner", "rank paragraphs still written by a model"),
    ("audit16-R1-payroll-wording", "audit run 16 R1", "open", "owner", "the alert's wording for a negative print"),
    ("audit16-C1-econ-unavailable", "audit run 16 C1", "open", "process", "the econ feed was down for one sheet"),
    ("audit16-C2-unpriced-moves", "audit run 16 C2", "open", "process", "two names with no priced straddle at 3 PM"),
    ("audit16-P1-dropbox-a-week-late", "audit run 16 P1", "open", "process", "the uploader delivered nothing for a week"),
    ("audit16-P2-feeds-failed-in-answers", "audit run 16 P2", "open", "process", "three feed failures inside answers"),
]


# ------------------------------------------------------------ the registry

def _all_ids() -> list[str]:
    return [r["id"] for r in REGISTRY] + [c[0] for c in COVERED] + [n[0] for n in NO_CHECK]


def test_every_finding_is_listed_once():
    ids = _all_ids()
    assert len(ids) == len(set(ids)), sorted(i for i in ids if ids.count(i) > 1)


def test_a_covering_test_exists():
    for fid, _, _, where in COVERED:
        module, name = where.split("::")
        assert callable(getattr(importlib.import_module(module), name, None)), (fid, where)


def test_no_check_entries_say_why():
    for fid, source, status, kind, why in NO_CHECK:
        assert status in ("open", "fixed") and kind in ("model", "process", "owner", "unbuilt"), fid
        assert source and len(why) > 10, fid


def counts() -> dict:
    out = {"fixed, replayed here": sum(r["status"] == "fixed" for r in REGISTRY),
           "fixed, pinned elsewhere": len(COVERED),
           "open, failing test written": sum(r["status"] == "open" for r in REGISTRY)}
    for kind in ("unbuilt", "model", "owner", "process"):
        out[f"open, no check: {kind}"] = sum(n[3] == kind and n[2] == "open" for n in NO_CHECK)
    return out


if __name__ == "__main__":
    for k, v in counts().items():
        print(f"{v:3}  {k}")
    print(f"{len(_all_ids()):3}  findings")
