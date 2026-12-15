"""The asked thing first (discord_bot/deliverable.py, 2026-12-15): a line is
posted because it was asked for, and the model is told what counts as the
answer. Stated over every fact the reading knows, not over examples."""
import itertools

import pytest

from discord_bot import ask_request as Q
from discord_bot import deliverable as D
from discord_bot import stock_body as B
from discord_bot import stock_outline as O

SNAP = {"status": "ok", "symbol": "PLTR", "price": 178.97, "growth": {
    "next_report": {"date": "2027-02-01", "session": "after close", "eps_estimate": 0.52},
    "last_report": {"date": "2026-11-02", "actual": 0.4, "estimate": 0.38}}}
RESULTS = {
    "lookup_market_price": {"status": "ok", "session": "OPEN", "quotes": [
        {"symbol": "PLTR", "price": 178.97, "change_percent_24h": 6.3, "previous_close": 168.3}]},
    "lookup_ticker_snapshot": SNAP,
    "ticker_news": {"status": "ok", "digest": "- Nov 30: Palantir signed a five-year deal (Reuters)."},
    "ticker_primer": {"status": "ok", "symbol": "PLTR", "primer": "SELLS: software\nDRIVERS: commercial\nWATCHED: deals"},
    "lookup_options_chain": {"status": "ok", "summary": {"implied_move_pct": 8.0, "implied_move_dollars": 14.0,
                                                         "expiration_iso": "2026-12-18", "live_quotes": True}},
    "lookup_research": {"status": "ok", "notes": [
        {"source": "Cantor Fitzgerald", "date": "2026-11-20", "title": "PLTR", "report_type": "equity_research",
         "rating": "Neutral", "price_target": "$207", "insights": ["PLTR was retained for Piketon."],
         "calls": [{"ticker": "PLTR", "rating": "Neutral", "price_target": "$207", "conviction": "high"}]}]},
}
SHAPES = sorted(B.SHAPES - {"earnings_date"})


def _reading(*asked, request=True, domain="stock", note="Value of the stake now", tickers=("PLTR",)):
    return {"v": 3, "request": request, "domain": domain, "tickers": list(tickers), "members": [],
            "asked": list(asked), "note": note}


def _build(shape, facts):
    from datetime import date
    return B.build(shape, "PLTR", RESULTS, asked="x", today=date(2026, 12, 1), facts=facts)


def test_nothing_unasked_is_posted_whatever_is_asked_under_every_shape():
    """Every fact the reading can name, alone and in pairs."""
    stock_facts = [f for f in Q.ASKED if f not in ("view", "none", "member_talk")]
    for shape, asked in itertools.product(SHAPES, [[f] for f in stock_facts]
                                          + [list(p) for p in itertools.combinations(stock_facts[:20], 2)]):
        body = _build(shape, asked)
        for kind in (body or {}).get("kinds") or []:
            assert kind in D._ALWAYS or D.WANTED_BY[kind] & set(asked), (shape, asked, kind)
        if body:
            assert "**PLTR" in body["lines"][0], (shape, asked, body["lines"][0])


def test_a_view_keeps_the_whole_rundown_and_no_reading_changes_nothing():
    for shape in SHAPES:
        plain = _build(shape, None)
        assert _build(shape, []) == plain and _build(shape, ["view"]) == plain
        assert _build(shape, ["earnings_result", "view"]) == plain
    kinds = set(_build("ticker_opinion", ["view"])["kinds"])
    assert {"price", "upcoming"} <= kinds


def test_a_date_question_keeps_its_own_lines():
    from datetime import date
    kw = dict(asked="when does PLTR report", today=date(2026, 12, 1))
    assert B.build("earnings_date", "PLTR", RESULTS, facts=["earnings_date"], **kw) == \
        B.build("earnings_date", "PLTR", RESULTS, **kw)


def test_the_outline_asks_the_model_for_no_paragraph_nobody_asked_for():
    def slots(facts):
        return O.build_outline(RESULTS, "ticker_opinion", "PLTR", asked="x", facts=facts,
                               posted=B.build("ticker_opinion", "PLTR", RESULTS, facts=facts))
    assert "DRIVER" in slots(["view"]) and "DRIVER" in slots(None)
    for asked in (["stake"], ["price"], ["options_flow"], ["scenario"]):
        assert "DRIVER" not in slots(asked), asked


@pytest.mark.parametrize("reading", [
    None, _reading("stake", request=False), _reading("none"), _reading("member_talk"),
    _reading("view", domain="banter"), _reading(), _reading("price", note=""),
])
def test_where_nothing_is_asked_nothing_is_added(reading):
    assert D.note(reading) == ""
    if reading is None or not reading["asked"] or reading["note"]:
        assert D.facts(reading) == []


def test_the_note_says_what_and_never_how_many_or_which_tool():
    text = D.note(_reading("valuation", "view", tickers=("WING", "MCD", "CAVA"),
                           note="Compare business type of Wingstop to McDonald's and Cava"))
    assert "Compare business type of Wingstop" in text and "WING, MCD, CAVA" in text
    assert "say so in the first line" in text and "in passing" in text
    for word in ("arrow", "Google", "lookup_", "must use", "one line per"):
        assert word not in text


def test_every_kind_the_code_posts_is_known_to_the_rule():
    """A new kind of line has to say which question calls for it."""
    import inspect
    import re
    kinds = set(re.findall(r'add\("(\w+)"', inspect.getsource(B.build)))
    assert kinds <= set(D.WANTED_BY) | D._ALWAYS, kinds
    assert all(f in Q.ASKED for wants in D.WANTED_BY.values() for f in wants)
