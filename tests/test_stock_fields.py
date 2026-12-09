"""A figure asked about stocks is posted for every stock named, and a price
target is a figure of its own (2026-12-09, the stock rows of audit run 16
that had a failing test in tests/test_findings_replay.py).

- "what is the forward p/E of SPCX vs TSLA" got SPCX's lines alone, twice.
- "what is its price target" got the quote: "price target" matched the price
  shape, and the posted lines discarded the figure the model had searched.
- "What does MU and NBIS and SNDK even do?" got one stock's rundown.
"""
from datetime import date

from discord_bot import answer_block
from discord_bot import ask_router as R
from discord_bot import price_block as pb
from report import ticker_snapshot as TS


def _quote(sym, price, chg=0.5):
    return {"symbol": sym, "price": price, "change_pct": chg, "data_freshness": "live_regular_session"}


def _snap(sym, name, price, **more):
    return {"status": "ok", "symbol": sym, "name": name, "price": price, "market_cap": 100e9,
            "offering_filings_12m": [], "as_of": "x", **more}


SPCX = _snap("SPCX", "Space Exploration Technologies", 138.03,
             valuation={"pe_next_fiscal_year": 211.4, "price_to_sales_this_fiscal_year": 31.9})
TSLA = _snap("TSLA", "Tesla, Inc.", 412.5, valuation={"pe_next_fiscal_year": 128.6})
TWO = {"status": "ok", "session": "REGULAR", "quotes": [_quote("SPCX", 138.03, 0.1), _quote("TSLA", 412.5, -1.2)]}


# ---- a field asked of several stocks

def test_the_route_fetches_every_stock_named():
    r = R.classify("what is the forward p/E of SPCX vs TSLA")
    assert r.shape == R.PRICE and r.reason == "one snapshot field, several stocks"
    assert [a["symbol"] for t, a in r.prefetch if t == R.T_SNAPSHOT] == ["SPCX", "TSLA"]
    assert [a["symbols"] for t, a in r.prefetch if t == R.T_PRICE] == [["SPCX", "TSLA"]]
    # one stock is fetched as before
    one = R.classify("what is the forward p/e of TSLA")
    assert one.reason == "one snapshot field" and [a["symbol"] for t, a in one.prefetch if t == R.T_SNAPSHOT] == ["TSLA"]


def test_each_stock_gets_its_quote_and_its_own_field_line():
    lines = pb.block_lines(TWO, SPCX, "what is the forward p/E of SPCX vs TSLA",
                           snapshots={"SPCX": SPCX, "TSLA": TSLA})
    assert lines[0] == "→ **SPCX** at **$138.03**, +0.1% today."
    assert lines[1] == "→ **SPCX forward P/E:** forward P/E on next fiscal year's consensus EPS 211.4x."
    assert lines[2] == "→ **TSLA** at **$412.50**, -1.2% today."
    assert lines[3] == "→ **TSLA forward P/E:** forward P/E on next fiscal year's consensus EPS 128.6x."
    assert len(lines) == 4


def test_no_stock_is_silently_left_out():
    # one snapshot missing: nothing is posted, the model answers with what it has
    assert pb.block_lines(TWO, SPCX, "forward p/e of SPCX vs TSLA", snapshots={"SPCX": SPCX}) == []
    # no snapshots handed over at all: the old rule
    assert pb.block_lines(TWO, SPCX, "forward p/e of SPCX vs TSLA") == []
    # a field Yahoo lacks for one of them is said for that one
    bare = _snap("TSLA", "Tesla, Inc.", 412.5)
    lines = pb.block_lines(TWO, SPCX, "forward p/e of SPCX vs TSLA", snapshots={"SPCX": SPCX, "TSLA": bare})
    assert lines[3] == "→ **TSLA valuation:** Yahoo lists no valuation figures for TSLA."


def test_the_answer_block_gets_every_snapshot():
    blk = answer_block.build("lookup_market_price", TWO, date(2026, 12, 1),
                             question="what is the forward p/E of SPCX vs TSLA",
                             context={"shape": "price", "snapshot": SPCX, "snapshots": {"SPCX": SPCX, "TSLA": TSLA}})
    assert blk and any(l.startswith("→ **TSLA forward P/E:**") for l in blk["lines"])


# ---- a reply that names another company

def test_a_reply_naming_another_company_is_about_that_company():
    turn = {"shape": "price", "tickers": ["SPCX"], "asked": "what is the forward p/E of SPCX vs TSLA", "factual": True}
    r = R.classify("now what is teslas forward p/e", turn=turn)
    assert r.tickers == ["TSLA"] and [a["symbol"] for t, a in r.prefetch if t == R.T_SNAPSHOT] == ["TSLA"]
    # the name is read only in front of the figure asked for
    assert R._named_in_reply("now what is teslas forward p/e") == ["TSLA"]
    assert R._named_in_reply("what about micron market cap") == ["MU"]
    for own in ("Go deeper on what was said in chat, why should I invest here", "should price target be higher",
                "whats the float", "apples market cap"):
        assert R._named_in_reply(own) == [], own
    # a reply that names nothing keeps the answer's stock
    assert R.classify("whats the float", turn=turn).tickers == ["SPCX"]


# ---- a price target is a figure of its own

LAES = _snap("LAES", "SEALSQ Corp", 3.01, analyst_target_mean=6.0, analyst_target_low=4.0,
             analyst_target_high=8.0, analyst_count=3)


def test_the_snapshot_carries_yahoos_analyst_targets():
    info = {"quoteType": "EQUITY", "longName": "SEALSQ Corp", "currentPrice": 3.0, "targetMeanPrice": 6.0,
            "targetLowPrice": 4.0, "targetHighPrice": 8.0, "numberOfAnalystOpinions": 3}
    snap = TS.build("LAES", info, [], [])
    assert (snap["analyst_target_mean"], snap["analyst_target_low"], snap["analyst_target_high"],
            snap["analyst_count"]) == (6.0, 4.0, 8.0, 3)
    assert TS.render_targets(snap) == ("analyst price targets: mean $6.00, low $4.00, high $8.00 "
                                       "(3 analysts, per Yahoo), the mean is +100.0% from the price")
    assert "analyst price targets: mean $6.00" in TS.render(snap)
    # none listed: no field and no line
    none = TS.build("XYZ", {"quoteType": "EQUITY", "longName": "X", "currentPrice": 3.0}, [], [])
    assert "analyst_target_mean" not in none and TS.render_targets(none) is None


def test_a_price_target_question_is_answered_with_the_target():
    turn = {"shape": "price", "tickers": ["LAES"], "asked": "laes", "factual": True}
    r = R.classify("what is its price target", turn=turn)
    assert r.tickers == ["LAES"] and r.reason == R.TARGET_FIELD
    # not the price shape's own words: with no snapshot field it would post the quote alone
    assert not R._PRICE_RE.search("what is its price target")
    assert R._PRICE_RE.search("what is its price") and R._PRICE_RE.search("what's the NVDA price")
    price = {"status": "ok", "session": "CLOSED", "quotes": [
        {"symbol": "LAES", "price": 3.01, "change_pct": 35.6, "data_freshness": "last_close"}]}
    lines = pb.block_lines(price, LAES, "what is its price target")
    assert lines[-1] == ("→ **Analyst price targets:** mean $6.00, low $4.00, high $8.00 (3 analysts, per Yahoo), "
                         "the mean is +99.3% from the price.")
    # Yahoo lists none: the line says so, and nothing is invented
    bare = _snap("LAES", "SEALSQ Corp", 3.01)
    assert pb.block_lines(price, bare, "laes price target")[-1] == (
        "→ **Analyst price targets:** Yahoo lists no analyst price target for LAES.")


# ---- what several companies do

def test_what_several_companies_do_is_each_ones_own_description():
    q = "explain memory and quantum and all of that to me like I'm 5. What does MU and NBIS and SNDK even do?"
    r = R.classify(q)
    assert r.shape == R.COMPANY_PROFILE and r.reason == R.SEVERAL_PROFILES and r.tickers == ["MU", "NBIS", "SNDK"]
    assert [a["symbol"] for t, a in r.prefetch if t == R.T_SNAPSHOT] == ["MU", "NBIS", "SNDK"]
    price = {"status": "ok", "session": "REGULAR", "quotes": [_quote("MU", 761.1), _quote("NBIS", 90.0)]}
    snaps = {"MU": _snap("MU", "Micron Technology, Inc.", 761.1, sector="Technology", industry="Semiconductors",
                         business="Micron makes memory and storage chips."),
             "NBIS": _snap("NBIS", "Nebius Group N.V.", 90.0, business="Nebius rents out computing power for AI.")}
    blk = answer_block.build("lookup_market_price", price, date(2026, 12, 3), question=q,
                             context={"shape": "company_profile", "snapshots": snaps, "several_profiles": True})
    assert blk["lines"] == [
        "→ **MU** · Micron Technology, Inc. (Technology / Semiconductors): Micron makes memory and storage chips.",
        "→ **NBIS** · Nebius Group N.V.: Nebius rents out computing power for AI."]
    # a company with no description: nothing posted, so none is left out
    del snaps["NBIS"]["business"]
    assert pb.profile_lines(price, snaps) == []
    # one company keeps the single-stock profile, and a member question is not a profile
    assert R.classify("what does MU do").reason != R.SEVERAL_PROFILES
    assert R.classify("what do MU and NBIS do", names_member=True).reason != R.SEVERAL_PROFILES


def test_the_desks_own_targets_are_posted_beside_yahoos():
    from tests.test_desk_line import GS, JPM, JPM_LINE
    r = R.classify("what is NVDA's price target")
    assert r.shape == R.PRICE and r.reason == R.TARGET_FIELD
    assert R.T_RESEARCH in [t for t, _ in r.prefetch] and R.T_NEWS not in [t for t, _ in r.prefetch]
    price = {"status": "ok", "session": "REGULAR", "quotes": [_quote("NVDA", 181.2, -2.1)]}
    snap = _snap("NVDA", "NVIDIA Corporation", 181.2, analyst_target_mean=240.0, analyst_target_low=150.0,
                 analyst_target_high=320.0, analyst_count=58)
    # Goldman's note states no target: it gets no line. JPMorgan twice is one line.
    lines = pb.block_lines(price, snap, "what is NVDA's price target", notes=[JPM, GS, JPM])
    assert lines[1].startswith("→ **Analyst price targets:** mean $240.00, low $150.00, high $320.00 (58 analysts")
    assert lines[2:] == [JPM_LINE]
    assert pb.desk_target_lines([GS]) == [] and pb.desk_target_lines(None) == []
    # the block is built although research was fetched, and only for a target question
    ctx = {"shape": "price", "snapshot": snap, "research": True, "target_question": True,
           "research_notes": [JPM]}
    blk = answer_block.build("lookup_market_price", price, date(2026, 11, 16),
                             question="what is NVDA's price target", context=ctx)
    assert blk and blk["lines"][-1] == JPM_LINE
    assert answer_block.build("lookup_market_price", price, date(2026, 11, 16), question="nvda price",
                              context={**ctx, "target_question": False}) is None


def test_the_description_is_one_sentence_without_the_list_of_regions():
    long = ("Acme Corp engages in the provision of memory products in the United States, Taiwan, Japan, Europe, "
            "and internationally. It offers Acme builds full-stack")
    assert pb._what_it_does(long) == "Acme Corp engages in the provision of memory products."
    assert pb._what_it_does("Acme Inc. designs phones.") == "Acme Inc. designs phones."


def test_all_five_multiples_only_when_valuation_is_what_was_asked():
    snap = _snap("TSLA", "Tesla, Inc.", 412.5, valuation={"pe_trailing": 394.8, "pe_next_fiscal_year": 164.1})
    assert pb.field_lines(snap, ["valuation"], "tsla forward pe") == [
        "→ **Forward P/E:** forward P/E on next fiscal year's consensus EPS 164.1x."]
    assert "last 12 months" in pb.field_lines(snap, ["valuation"], "tsla valuation")[0]


def test_a_banks_target_on_a_stock_is_one_stock_not_two():
    r = R.classify("JPM price target on NVDA")
    assert r.tickers == ["NVDA"] and r.reason == R.TARGET_FIELD
    assert [a["symbol"] for t, a in r.prefetch if t == R.T_SNAPSHOT] == ["NVDA"]
    # two stocks compared on their targets are still two
    two = R.classify("price target NVDA vs AMD")
    assert two.reason == "one snapshot field, several stocks"
