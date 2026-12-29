"""Three fixes from the owner's review of the /ask answers of Dec 21 to 28
(2026-12-29). The questions are as asked, the payloads are built from what
the tools returned."""
import asyncio
import inspect
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from discord_bot import ask_router as R, ask_tools as T, bot, figure_provenance as F, world_clock as W
from report import market_data as md

UTC, NY = ZoneInfo("UTC"), ZoneInfo("America/New_York")


def _reply(parent: str, words: str) -> str:
    return (f"[MESSAGE BEING REPLIED TO — from omniwiz]\n{parent}\n"
            f"[a member's message to you]\n{words}")


# ---- 1. a bold abbreviation in the bot's own answer is not a ticker --------

@pytest.mark.parametrize("parent,want", [
    ("→ **U.S. strike** headlines on Cuba hit risk assets.", []),          # was Unity
    ("→ **U.K. gilts** and **J.P. Morgan** both moved.", []),
    ("→ **S&P 500** closed lower.", []),                                    # 2026-11-20, SentinelOne
    ("→ **MU** at **$812**, down 4% today.", ["MU"]),
    ("→ **U** at **$41.10**, up 2% today.", ["U"]),
    ("→ **Unity (U)** reports in February.", ["U"]),
])
def test_a_bold_abbreviation_is_not_a_ticker(parent, want):
    assert R.reply_parent_tickers(_reply(parent, "just memory dumped tho")) == want


# ---- 2. when the US market is open is the clock's answer -------------------

def _at(*a, tz=NY):
    return datetime(*a, tzinfo=tz)


def test_the_christmas_eve_close():
    n = W.us_clock_note("what time market close today", _at(2026, 12, 24, 16, 11, tz=UTC))
    assert "Now: 11:11 AM Thursday Dec 24 ET" in n and "OPEN. It closes at 1:00 PM ET today" in n
    assert "Friday Dec 25: closed all day (Christmas Day)" in n


def test_hours_left_are_in_the_block_so_the_draft_is_sourced():
    n = W.us_clock_note("how many hours till market close", _at(2026, 12, 24, 16, 31, 34, tz=UTC))
    assert "1 hour 28 minutes (about 1.5 hours)" in n
    draft = "→ **1.5 hours** — markets close early today at **1:00 PM ET**."
    assert not F.check(draft, n).unsourced and F.check(draft, "").unsourced


def test_tomorrow_a_holiday_and_the_early_close_after_it():
    n = W.us_clock_note("is market open tomorrow", _at(2026, 11, 25, 15, 33))
    assert "Thursday Nov 26: closed all day (Thanksgiving Day)" in n
    assert "Friday Nov 27: 9:30 AM to 1:00 PM ET (early close)" in n


def test_closed_now_names_the_next_session():
    q = "how long till the market opens"
    assert "CLOSED. The next session opens Wednesday Sep 23 at 9:30 AM ET, in 17 hours" in W.us_clock_note(
        q, _at(2026, 9, 22, 16, 19))
    # over a long weekend, and the minute of the bell
    assert "next session opens Monday Dec 28" in W.us_clock_note(q, _at(2026, 12, 24, 13, 0))
    assert "OPEN." in W.us_clock_note(q, _at(2026, 12, 28, 9, 30))


def test_no_block_past_the_holiday_list():
    assert W.us_clock_note("is the market open tomorrow", _at(2027, 12, 28, 12)) == ""


@pytest.mark.parametrize("q", [
    "does the market close normal time today", "is the stock market closed monday", "is the nasdaq open",
    "market open tomorrow?", "what time does market open tmrw", "<@123> is the market open right now", "does the market close early tomorrow"])
def test_market_hours_questions(q):
    assert W.asks_us_clock(q)


@pytest.mark.parametrize("q", [
    # asked in the room, about something else
    "how does the market close on the Friday before labor day",
    "How can I dump lottos if the market closed",
    "List one stock i should full port that would make me rich in minutes as soon as market opens tmmr",
    "what time is in Korea what time the market opens",
    "So that means the stock market over there is open right now",
    "Extended hours will still be available until 11:30am ET even though the market will be closed tomorrow?",
    "is krknf the only exposure to Anduril on open markets?",
    "What international stock market just opened?",
    # another place, product or time zone, or a day the block does not list
    "what time does the market close in europe", "what time does the market open in pst",
    "when does the market open for gold", "is the market closed on juneteenth",
    "does the market close early on black friday", "is the market open next friday", "are markets open on july 3rd",
    # a second question, or another one
    "is the market open and why is Samsung down", "will the market close above 6800",
    "when will trading start in SPCX", "how many hours until the market closes and what should i buy"])
def test_not_market_hours_questions(q):
    assert not W.asks_us_clock(q) and W.us_clock_note(q, _at(2026, 12, 24, 11)) == ""


def test_phase_2_injects_the_block_and_the_search_stands_down():
    src = inspect.getsource(bot._ask_02_call_model_with_tools)
    assert "_clock_note(_clock_q) or _us_clock_note(_clock_q)" in src and '_ask_meta["world_clock"] = True' in src
    assert '_ask_meta.get("world_clock") and (_ground_trigger_web' in inspect.getsource(bot._ask_07_validation_ladder)


# ---- 3. what an option's price is made of ----------------------------------

ASKED = "Why are these calls so expensive , 0dte qqq 675 is $600, usually 0dte is 100-200 on qqq"


def _raw(bid=0, ask=0, symbol="QQQ"):
    def c(strike, last):
        return {"strike": strike, "bid": bid, "ask": ask, "openInterest": 0, "impliedVolatility": 1e-05,
                "lastPrice": last, "volume": 900, "last_trade_day": "2026-12-24"}
    return {"underlying_symbol": symbol, "expiration_dates": ["2026-12-28"], "underlying_spot_price": 680.84,
            "chain": {"expiration_iso": "2026-12-28", "calls": [c(600.0, 81.0), c(675.0, 6.0), c(680.0, 2.4)],
                      "puts": [c(600.0, 0.01), c(675.0, 0.12), c(680.0, 1.6)]}}


def test_the_strike_the_asker_names_comes_back_with_its_in_the_money_value():
    assert T.asked_contracts(_raw(), ASKED) == [
        {"symbol": "QQQ", "strike": 675.0, "contract_type": "call", "expiration_iso": "2026-12-28",
         "live_quote": False, "last_trade_per_contract": 600, "last_trade_day": "2026-12-24",
         "underlying_price_used": 680.84, "in_the_money_per_contract": 584}]


def test_only_a_live_quote_is_split():
    got = T.asked_contracts(_raw(bid=6.4, ask=6.6), "qqq 675c")[0]
    assert got["live_quote"] and got["mid_quote_per_contract"] == 650
    assert got["mid_quote_above_in_the_money_value"] == 66
    low = T.asked_contracts(_raw(bid=5.0, ask=5.2), "qqq 675c")[0]
    assert "mid_quote_above_in_the_money_value" not in low
    assert T.asked_contracts(_raw(), "the 675 puts r extremely cheap")[0]["in_the_money_per_contract"] == 0


@pytest.mark.parametrize("words,want", [
    ("qqq 675c", [(675.0, "call")]), ("$675 calls on qqq", [(675.0, "call")]),
    ("whats the qqq 675 at", [(675.0, "call"), (675.0, "put")]),
    ("680p or 675c", [(680.0, "put"), (675.0, "call")]),
    ("675c and 675p on qqq", [(675.0, "call"), (675.0, "put")]),
    ("strike of $675 on calls", [(675.0, "call")]),
    ("qqq was 680 then 678, is my 675c dead", [(675.0, "call")]),
    ("qqq went 680 to 675 are calls cooked", []),   # two bare numbers: which one is not known
    ("my calls are worth $680 now", []),            # a dollar amount is a price
    ("why is the qqq 675c for jan 15 so expensive", []),   # another expiry
    ("qqq 675c next week", []), ("qqq 675c 1/15", []),
    ("why are the qqq 675 calls so expensive before market open, maybe decay", [(675.0, "call")]),
    ("qqq 675c march", []), ("qqq 675c may 15", []),
    ("nvda 180c or amd 675c", []), ("NVDA 675c", []),      # another stock's strike
    ("qqq options volume today", []), ("0dte qqq calls up 675%", []), ("", [])])
def test_which_contracts_the_asker_names(words, want):
    assert [(c["strike"], c["contract_type"]) for c in T.asked_contracts(_raw(), words)] == want


def test_an_expiry_the_model_passed_is_the_askers():
    assert T.asked_contracts(_raw(), "why is the qqq 675c for jan 15 so expensive", expiry_given=True)


def test_a_count_of_contracts_is_not_a_strike():
    low = {"underlying_symbol": "F", "underlying_spot_price": 11.5, "chain": {
        "expiration_iso": "2026-12-31", "puts": [],
        "calls": [{"strike": k, "bid": 0, "ask": 0, "lastPrice": 0.3} for k in (10.0, 12.0)]}}
    assert [c["strike"] for c in T.asked_contracts(low, "I bought 10 calls on F, 12 strike")] == [12.0]
    assert T.asked_contracts(low, "I bought 10 calls on F") == []


def test_the_tool_returns_it_when_the_model_named_no_strike(monkeypatch):
    monkeypatch.setattr(md, "_fetch_yahoo_options_chain", lambda s, expiration_iso=None: _raw())
    T._LAST_LIVE_CHAIN.clear()
    out = asyncio.run(T._execute_options_chain({"symbol": "QQQ", "_asked": ASKED}))
    assert out["summary"]["live_quotes"] is False and out["asked_contracts"][0]["in_the_money_per_contract"] == 584
    assert "its last trade from the last session, not a live price" in out["quotes_note"]
    assert "asked_contracts" not in asyncio.run(T._execute_options_chain({"symbol": "QQQ"}))
    one = asyncio.run(T._execute_options_chain({"symbol": "QQQ", "strike": 675}))["contract"]
    assert one["in_the_money_per_contract"] == 584 and one["live_quotes"] is False


def test_beside_the_last_live_summary_the_contract_is_still_a_last_trade(monkeypatch):
    T._LAST_LIVE_CHAIN.clear()
    monkeypatch.setattr(md, "_fetch_yahoo_options_chain", lambda s, expiration_iso=None: _raw(bid=6.4, ask=6.6))
    asyncio.run(T._execute_options_chain({"symbol": "QQQ"}))
    monkeypatch.setattr(md, "_fetch_yahoo_options_chain", lambda s, expiration_iso=None: _raw())
    out = asyncio.run(T._execute_options_chain({"symbol": "QQQ", "_asked": ASKED}))
    assert "The summary is the last live quotes" in out["quotes_note"]
    assert "its last trade from the last session" in out["quotes_note"]
    T._LAST_LIVE_CHAIN.clear()


def test_an_expiry_that_is_not_listed_is_not_answered_with_the_nearest(monkeypatch):
    monkeypatch.setattr(md, "_fetch_yahoo_options_chain", lambda s, expiration_iso=None: _raw())
    asked = {"symbol": "QQQ", "_asked": "qqq 675c jan 15"}
    assert "asked_contracts" not in asyncio.run(T._execute_options_chain({**asked, "expiration_iso": "2027-01-15"}))
    assert "asked_contracts" in asyncio.run(T._execute_options_chain({**asked, "expiration_iso": "2026-12-28"}))


def test_the_askers_words_reach_the_tool_and_stay_out_of_the_trace():
    src = inspect.getsource(bot._ask_02_call_model_with_tools)
    assert src.count('"_asked"') == 2
    # the trace and the ask log are written from the model's own arguments
    assert "executor(_exec_args)" in src and "for k, v in _pf_args.items()" in src
