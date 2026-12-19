"""The stock plan chosen by the structured reading (2026-12-09).

A question that names a stock and matches no pattern fell back to the whole
rundown. Of 73 logged stock requests answered that way the reading finds a
view asked for in 14. On the fallback view the reading's first asked fact
now picks the plan (ask_router.apply_stock_reading).
"""
import inspect

from discord_bot import ask_router as R


def _reading(*asked, tickers=("CBRS",), request=True, domain="stock"):
    return {"v": 3, "request": request, "domain": domain, "tickers": list(tickers), "members": [],
            "asked": list(asked)}


def _fallback(q):
    r = R.classify(q)
    assert R.stock_reading_wanted(r), (q, r.shape, r.reason)
    return r


def _tools(r):
    return [t for t, _ in r.prefetch]


def test_a_narrow_fact_gets_the_stocks_data_and_no_rundown():
    q = "when does cbrs lockup end"
    r = _fallback(q)
    new = R.apply_stock_reading(r, q, _reading("corporate_event"))
    assert new is not r and new.shape == R.FOLLOW_UP
    assert new.reason == "reading: corporate_event, the stock's data and no rundown"
    assert _tools(new) == _tools(r) and new.tickers == ["CBRS"]
    assert new.asked == ["corporate_event"]
    # the room measure keeps counting it as a stock view question
    assert new.pattern_shape == R.TICKER_OPINION and r.pattern_shape == ""
    # the follow-up shape is a factual shape with the web allowed
    assert R.FOLLOW_UP in R.FACTUAL_SHAPES


def test_a_view_keeps_the_rundown():
    q = "when does cbrs lockup end"
    r = _fallback(q)
    assert R.apply_stock_reading(r, q, _reading("view")) is r
    assert R.apply_stock_reading(r, q, _reading("view", "corporate_event")) is r


def test_the_news_and_the_cause_get_the_news_route():
    for q, fact, sym in (("sls news", "news", "SLS"), ("why unh dumped ?", "move_cause", "UNH")):
        r = _fallback(q)
        new = R.apply_stock_reading(r, q, _reading(fact, tickers=(sym,)))
        assert new.shape == R.NEWS_EVENT and new.reason.startswith(f"reading: {fact}, "), q
        assert R.T_NEWS in _tools(new) and R.T_PRICE in _tools(new)


def test_a_report_question_gets_the_report_and_a_result_gets_the_news_too():
    q = "did amat earnings droo"
    r = R.classify(q)
    if R.stock_reading_wanted(r):
        new = R.apply_stock_reading(r, q, _reading("earnings_result", tickers=("AMAT",)))
        assert new.shape == R.EARNINGS_DATE and R.T_NEWS in _tools(new) and R.T_EDATE in _tools(new)
    # built directly: a result is the report with the news, whatever the wording
    out = R._route_for_kind(R.EARNINGS_DATE, ["AMAT"], "amat", result=True)
    assert R.T_NEWS in _tools(out)
    assert R.T_NEWS not in _tools(R._route_for_kind(R.EARNINGS_DATE, ["AMAT"], "amat"))


def test_a_company_left_off_a_slate_keeps_the_rundown():
    q = "you forgot panw"
    r = _fallback(q)
    assert R.apply_stock_reading(r, q, _reading("earnings_slate", tickers=("PANW",))) is r


def test_option_questions_get_the_chain_but_not_a_move_that_already_happened():
    q = "how much call premium on FRMI today"
    r = _fallback(q)
    # volume and premium: the chain with the stock's data, and no rundown
    new = R.apply_stock_reading(r, q, _reading("options_flow", tickers=("FRMI",)))
    assert new.shape == R.FOLLOW_UP and _tools(new) == [R.T_CHAIN] + _tools(r)
    assert R.T_CHAIN in R.TOOL_POLICY[R.FOLLOW_UP]
    # the implied move and a contract question get the options route
    for fact in ("implied_move", "options_contract"):
        new = R.apply_stock_reading(r, q, _reading(fact, tickers=("FRMI",)))
        assert new.shape == R.OPTIONS_CHAIN and _tools(new)[0] == R.T_CHAIN
    # the router's own rule: after the print the chain prices the next expiry
    q = "what was the implied move for LULU earnings?"
    r = R.classify(q)
    if R.stock_reading_wanted(r):
        new = R.apply_stock_reading(r, q, _reading("implied_move", tickers=("LULU",)))
        assert new.shape == R.FOLLOW_UP and R.T_CHAIN not in _tools(new)


def test_a_bare_mention_keeps_the_view_whatever_fact_the_reading_guessed():
    for q, sym, fact in (("What about vst", "VST", "price"), ("What about nutex", "NUTX", "news"),
                         ("How about NBIS", "NBIS", "corporate_event")):
        r = R.classify(q)
        if not R.stock_reading_wanted(r):
            continue
        assert R.apply_stock_reading(r, q, _reading(fact, tickers=(sym,))) is r, q
    assert R._BARE_MENTION_RE.match("what about aaoi and iren")
    assert not R._BARE_MENTION_RE.match("what about the cbrs lockup")
    # a price asked for in words that name no price is still no price route
    q = "is frmi cheap here or what"
    r = R.classify(q)
    if R.stock_reading_wanted(r):
        assert R.apply_stock_reading(r, q, _reading("price", tickers=("FRMI",))) is r


def test_a_reading_that_is_not_a_request_about_this_stock_changes_nothing():
    q = "when does cbrs lockup end"
    r = _fallback(q)
    for reading in (None, {}, _reading("corporate_event", request=False),
                    _reading("corporate_event", domain="league"),
                    _reading("corporate_event", tickers=("NVDA",)),
                    _reading(), _reading("member_talk"), _reading("none"),
                    {"request": True, "domain": "stock", "tickers": ["CBRS"], "asked": [None]}):
        assert R.apply_stock_reading(r, q, reading) is r, reading


def test_a_route_a_pattern_chose_is_never_changed():
    for q in ("what do you think of MU into earnings", "NVDA price", "when does MU report"):
        r = R.classify(q)
        assert not R.stock_reading_wanted(r), q
        assert R.apply_stock_reading(r, q, _reading("corporate_event", tickers=(r.tickers or ["MU"])[:1])) is r


def test_the_options_route_is_built_once():
    # the pattern's route and the reading's route share one builder
    a = R.classify("MU options chain")
    b = R._route_for_kind(R.OPTIONS_CHAIN, ["MU"], "mu options chain")
    assert a.shape == b.shape == R.OPTIONS_CHAIN and a.prefetch == b.prefetch


def test_phase_0_applies_the_stock_plan_before_the_reader():
    from discord_bot import bot
    src = inspect.getsource(bot)
    i = src.index("_ask_router.apply_stock_reading(")
    j = src.index("_ask_router.apply_reading(")
    assert i < j and "settings.ask_stock_plan_enabled" in src
    # stock facts are not stored as league facts on the turn
    assert '_ask_meta["league_asked"] = [a for a in (_ask_route.asked or []) if a in _ask_router.LEAGUE_TOPIC]' in src
    from config import Settings
    assert Settings.model_fields["ask_stock_plan_enabled"].default is True


def test_the_room_measure_counts_a_replanned_answer_under_the_patterns_shape():
    from discord_bot import follow_up, room_outcome
    turn = follow_up.record("when does cbrs lockup end",
                            {"route_shape": "follow_up", "pattern_shape": "ticker_opinion"}, [])
    assert turn["shape"] == "follow_up" and turn["pattern_shape"] == "ticker_opinion"
    assert "pattern_shape" not in follow_up.record("x", {"route_shape": "price", "pattern_shape": ""}, [])
    src = inspect.getsource(room_outcome.answers)
    assert '(turn or {}).get("pattern_shape") or (turn or {}).get("shape")' in src


def test_phase_0_applies_the_ticker_veto_before_the_stock_plan():
    from discord_bot import bot
    from scripts import ask_replay
    src = inspect.getsource(bot)
    assert src.index("_ask_router.apply_ticker_veto(") < src.index("_ask_router.apply_stock_reading(")
    assert "settings.ask_ticker_veto_enabled" in src
    # the replay mirrors phase 0
    rsrc = inspect.getsource(ask_replay.plan)
    assert rsrc.index("apply_ticker_veto") < rsrc.index("apply_stock_reading")
    from config import Settings
    assert Settings.model_fields["ask_ticker_veto_enabled"].default is True
