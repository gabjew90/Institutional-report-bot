"""Which way the market is moving, checked against the turn's index quotes
(2026-12-01, audit run 15 A4)."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from discord_bot import ask_router as R  # noqa: E402
from discord_bot import market_direction as M  # noqa: E402

UP = {"spx": 0.79, "ndx": 1.41}
DOWN = {"spx": -1.2, "ndx": -1.6}

FARTCOIN = ("btc's down over three percent on the middle east headlines and risk assets are bleeding "
            "across the board. a meme coin like fartcoin trades entirely on high-beta liquidity and risk-on "
            "sentiment, so it's going to catch a severe drawdown if the broader market stays risk-off and "
            "capital rotates out of speculative tokens.")


def _quotes(*rows):
    return {"status": "ok", "quotes": [dict(zip(("symbol", "change_pct", "data_freshness"), r)) for r in rows]}


def test_the_fartcoin_sentence_goes_when_both_indices_are_up():
    out, cut = M.strip(FARTCOIN, UP)
    assert len(cut) == 1 and "bleeding" in cut[0]
    assert out.startswith("a meme coin like fartcoin")
    # a conditional is no claim about now
    assert "if the broader market stays risk-off" in out


def test_nothing_goes_when_the_quotes_agree_or_are_mixed():
    assert M.strip(FARTCOIN, DOWN) == (FARTCOIN, [])
    assert M.strip(FARTCOIN, {"spx": 0.1, "ndx": 0.9}) == (FARTCOIN, [])
    assert M.strip(FARTCOIN, {"spx": 0.8}) == (FARTCOIN, [])
    assert M.strip(FARTCOIN, {}) == (FARTCOIN, [])


def test_a_sector_or_another_market_is_not_the_broad_market():
    for s in ("chip stocks are getting hammered on the export news.",
              "the crypto market is bleeding into the weekend.",
              "tech stocks are down hard.",
              "BTC is down 3% while bond markets are selling off."):
        assert M.strip(s, UP) == (s, []), s


def test_an_up_claim_goes_on_a_down_day_and_an_arrow_keeps_its_marker():
    text = ("→ **SOL** at **$182.40**, -4.1% over 24 hours. The market is ripping on the jobs data.\n\n"
            "→ Watch the 180 level.")
    out, cut = M.strip(text, DOWN)
    assert cut == ["The market is ripping on the jobs data."]
    assert out == "→ **SOL** at **$182.40**, -4.1% over 24 hours.\n\n→ Watch the 180 level."
    line_only = "→ Stocks are rallying across the board.\n\n→ **ETH** at **$3,100**."
    out, cut = M.strip(line_only, DOWN)
    assert out == "→ **ETH** at **$3,100**." and len(cut) == 1


def test_the_other_ways_a_direction_is_stated():
    # the harness answer of 2026-12-02, a day the S&P closed +0.8%, Nasdaq-100 +1.7%
    harness = ("→ Middle East escalation headlines and US airstrikes in Iran drag risk assets down, crushing "
               "high-beta liquidity across crypto.\n\n→ As a high-beta Solana meme coin, **fartcoin** gets "
               "treated as pure risk-on collateral to dump first when macro flight-to-safety kicks in.")
    out, cut = M.strip(harness, UP)
    assert len(cut) == 1 and out.startswith("→ As a high-beta Solana meme coin")
    assert M._claims("Stocks fall as yields jump.") == -1
    assert M._claims("The CPI print lifts equities.") == 1
    assert M._claims("Strong data pushes the S&P 500 higher.") == 1
    # no direction, a launch, a habit, a sector
    for s in ("The jobs report drives the market this week.", "Apple's new phone hits the market Friday.",
              "Stocks fall when yields spike.", "Rate cuts could lift stocks.", "It drags chip stocks down.",
              # three false alarms in the logged answers since 09-01
              "wock treats a red day like a personal hate crime.",
              "go blame robinhood for stopping you out right before the market rips.",
              "BTC pushed back above $80,000, driving a sharp crypto-linked market rally."):
        assert M._claims(s) == 0, s


def test_the_mood_stated_as_a_happening():
    s = ("→ US airstrikes in southern Iran trigger immediate risk-off flight across global markets, driving "
         "speculative high-beta tokens down")
    assert M._claims(s) == -1
    assert M._claims("fartcoin trades on high-beta liquidity and risk-on sentiment.") == 0


def test_the_posted_market_line():
    res = {"status": "ok", "session": "AFTER-HOURS", "quotes": [
        {"symbol": "^GSPC", "price": 7404.2, "change_pct": 0.8097, "data_freshness": "regular_session_close"},
        {"symbol": "^NDX", "price": 27523.77, "change_pct": 1.6934, "data_freshness": "regular_session_close"},
        {"symbol": "^VIX", "price": 19.26, "change_pct": -12.295, "data_freshness": "regular_session_close"}]}
    assert M.market_line(res) == ("→ US stocks at today's close: **S&P 500** +0.8%, **Nasdaq-100** +1.7%, "
                                  "**VIX** 19.26 (-12.3%).")
    assert M.market_line({**res, "session": "OPEN"}).startswith("→ US stocks today:")
    assert M.market_line({**res, "session": "PRE-MARKET"}).startswith("→ US stocks in the last session:")
    assert M.market_line({**res, "quotes": res["quotes"][1:]}) == ""
    assert M.market_line({"status": "error"}) == ""


def test_a_cut_leaves_figures_and_bold_whole():
    # the sentence goes whole, its figure with it, never split at the decimal
    text = "**SPX** at 7,404.20 and stocks are bleeding into the close. **BTC** at $91,250.50 now."
    out, cut = M.strip(text, UP)
    assert out == "**BTC** at $91,250.50 now."
    assert cut == ["**SPX** at 7,404.20 and stocks are bleeding into the close."]
    text = "→ Stocks are bleeding into the close. **BTC** at $91,250.50 now."
    out, cut = M.strip(text, UP)
    assert out == "→ **BTC** at $91,250.50 now." and len(cut) == 1


def test_record_reads_index_quotes_and_skips_stale_ones():
    moves = {}
    M.record(moves, _quotes(("FARTCOIN", 2.0, "live_24_7"), ("^GSPC", 0.79, "live_regular_session"),
                            ("^NDX", 1.41, "live_regular_session"), ("^VIX", -5.0, "live_regular_session")))
    assert moves == {"spx": 0.79, "ndx": 1.41}
    stale = {}
    M.record(stale, _quotes(("SPY", -1.0, "last_trade")))
    assert stale == {}
    M.record(stale, {"status": "error"})
    assert stale == {}


QUESTION = ('[MESSAGE BEING REPLIED TO — from Monsoon — user_id 1]\n"https://x.com/hormuzreport/status/1 '
            'BREAKING: The U.S. has just launched a new wave of airstrikes against Iranian air defense sites"\n\n'
            "how does this affect fartcoin")


def test_a_news_question_about_a_coin_fetches_the_index_quotes():
    r = R.Route(shape=R.NEWS_EVENT, tickers=[], reason="reader: why or what happened")
    out = R.with_market_quotes(r, QUESTION)
    assert (R.T_PRICE, {"symbols": ["^GSPC", "^NDX", "^VIX"], "market_context": True}) in out.prefetch
    btc = R.with_market_quotes(R.Route(shape=R.NEWS_EVENT, tickers=["BTC"],
                                       prefetch=[(R.T_PRICE, {"symbols": ["BTC"]})]), "why is btc dumping")
    assert btc.prefetch[0] == (R.T_PRICE, {"symbols": ["BTC"]}) and len(btc.prefetch) == 2


def test_no_index_quotes_for_a_stock_an_election_or_a_turn_already_priced():
    stock = R.Route(shape=R.NEWS_EVENT, tickers=["NVDA"], prefetch=[(R.T_PRICE, {"symbols": ["NVDA"]})])
    assert len(R.with_market_quotes(stock, "why is nvda down").prefetch) == 1
    vote = R.Route(shape=R.NEWS_EVENT, tickers=[])
    assert R.with_market_quotes(vote, "who won the mayor race in Peru today").prefetch == []
    market = R.Route(shape=R.NEWS_EVENT, tickers=[], prefetch=R.market_prefetch())
    assert len(R.with_market_quotes(market, "why is the market down today").prefetch) == 2
    other = R.Route(shape=R.PRICE, tickers=["BTC"])
    assert R.with_market_quotes(other, "btc price").prefetch == []
