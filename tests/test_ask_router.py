"""Deterministic /ask router (2026-09-02): shapes, prefetch, tool policy.

The labelled questions are the room's own, from the 08-31 to 09-02 ask
logs and the QC queue, plus the shapes the prompt used to route by
text. A wrong shape here is a wrong tool in production, so every case
names the one it must get.
"""
import sys
from types import SimpleNamespace

from discord_bot import ask_router as R

CASES = [
    # slate
    ("who reports earnings today", R.EARNINGS_SLATE, [R.T_SLATE]),
    ("who is reporting earnings after close", R.EARNINGS_SLATE, [R.T_SLATE]),
    ("what earnings are today", R.EARNINGS_SLATE, [R.T_SLATE]),
    ("any big earnings tomorrow", R.EARNINGS_SLATE, [R.T_SLATE]),
    # A week question prefetches the whole week in one slate call
    # (2026-10-18 audit A1: per-day calls took 549 s).
    ("what on the economic calendar for this week ? Who's reporting earnings", R.EARNINGS_SLATE, [R.T_SLATE]),
    ("which big companies has earnings next week?", R.EARNINGS_SLATE, [R.T_SLATE]),
    # single-ticker earnings
    ("when does NVDA report", R.EARNINGS_DATE, [R.T_EDATE, R.T_PRICE, R.T_SNAPSHOT, R.T_PRIMER]),
    ("did PLTR beat last quarter", R.EARNINGS_DATE, [R.T_EDATE, R.T_PRICE, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER]),
    ("what's expected for AVGO earnings", R.EARNINGS_DATE, [R.T_EDATE, R.T_PRICE, R.T_SNAPSHOT, R.T_PRIMER]),
    # news / odds
    ("odds HPE beats earnings", R.NEWS_EVENT, [R.T_PRICE, R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_EDATE]),
    ("why is mrvl down off avgo earnings", R.NEWS_EVENT, [R.T_PRICE, R.T_NEWS, R.T_NEWS]),
    ("explain pltr death", R.NEWS_EVENT, [R.T_PRICE, R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER]),
    # price
    ("what's TSLA at", R.PRICE, [R.T_PRICE, R.T_SNAPSHOT, R.T_PRIMER]),
    ("how's BTC doing", R.PRICE, [R.T_PRICE]),
    ("is SPY green today", R.PRICE, [R.T_PRICE]),
    # options
    ("SPY 0dte put/call ratio", R.OPTIONS_CHAIN, [R.T_CHAIN]),
    ("what's the OI on NVDA 200c", R.OPTIONS_CHAIN, [R.T_CHAIN, R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER]),
    # macro
    ("when is CPI", R.ECON_CALENDAR, [R.T_ECON]),
    ("what did NFP come in at", R.ECON_CALENDAR, [R.T_ECON]),
    ("is the fed cutting this meeting", R.ECON_CALENDAR, [R.T_ECON]),
    # history
    ("how has NVDA traded", R.PRICE_HISTORY, [R.T_HISTORY, R.T_SNAPSHOT, R.T_PRIMER]),
    # a statistic over a window is computed in code (2026-11-21)
    ("how has NVDA done since january", R.PRICE_HISTORY, [R.T_STATS]),
    ("PLTR ytd", R.PRICE_HISTORY, [R.T_STATS]),
    ("200 day moving on btc is what", R.PRICE_HISTORY, [R.T_STATS]),
    ("what is the average qqq return on Thursdays for 2026", R.PRICE_HISTORY, [R.T_STATS]),
    ("What is the average return for the Nasdaq on Thursdays in 2026", R.PRICE_HISTORY, [R.T_STATS]),
    ("in the last 21 days how much % has NVDA dropped", R.PRICE_HISTORY, [R.T_STATS]),
    ("5 year return on amazon", R.PRICE_HISTORY, [R.T_STATS]),
    # company profile
    ("what does CLS do", R.COMPANY_PROFILE, [R.T_PRICE, R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER]),
    ("what does SPSC do?", R.COMPANY_PROFILE, [R.T_PRICE, R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER]),
    ("tell me about GOLD , gold.com", R.COMPANY_PROFILE, [R.T_PRICE, R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER]),
    # ledger
    ("show all of Abe's current holdings", R.MEMBER_LEDGER, []),
    ("what is Abe's % win rate on semi calls ?", R.MEMBER_LEDGER, []),
    ("what is Abe's win rate on positions that he lost on", R.MEMBER_LEDGER, []),
    ("if I started 2026 with $1MM and only full ported into Kyle's winning plays", R.MEMBER_LEDGER, []),
    # chat history
    ("what did BK say about MU yesterday", R.CHAT_HISTORY, []),
    ("what's the room saying about IBIT", R.CHAT_HISTORY, []),
    # historical statistic
    ("how has the market performed history on September 11th", R.HISTORICAL_STAT, []),
    ("when's the last time both software and semis went up a lot together", R.HISTORICAL_STAT, []),
    ("how does the market do in september on average", R.HISTORICAL_STAT, []),
    # banter / unknown -> classifier
    ("Thinking to take the other side of this trade.", R.UNKNOWN, []),
    ("you good?", R.UNKNOWN, []),
    ("is the dave chappelle show the best show ever?", R.UNKNOWN, []),
    # a view on one stock: the bank research is the prefetched primary
    # source (2026-09-30, the MU question had been answered from the room)
    ("thoughts on NVDA here", R.TICKER_OPINION, [R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_PRICE]),
    ("what do you think of MU upcoming earnings", R.TICKER_OPINION, [R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_PRICE, R.T_EDATE]),
    ("how does AMD look into the print", R.TICKER_OPINION, [R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_PRICE, R.T_EDATE]),
    ("bullish on $CRWV?", R.TICKER_OPINION, [R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_PRICE]),
    ("should i buy PLTR here", R.TICKER_OPINION, [R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_PRICE]),
    ("what do you think of mu", R.TICKER_OPINION, [R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_PRICE]),
    ("what your thoughts on MU", R.TICKER_OPINION, [R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_PRICE]),
    ("MU thoughts?", R.TICKER_OPINION, [R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_PRICE]),
    ("MU thoughts??", R.TICKER_OPINION, [R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_PRICE]),
    ("mu thoughts", R.TICKER_OPINION, [R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_PRICE]),
    ("$MU bull or bear?", R.TICKER_OPINION, [R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_PRICE]),
    # a trailing "thoughts?" is tied to the ticker before it
    ("market thoughts?", R.UNKNOWN, []),
    ("quick thoughts?", R.UNKNOWN, []),
    ("bear thoughts", R.UNKNOWN, []),
    ("whats MU at, thoughts?", R.PRICE, [R.T_PRICE, R.T_SNAPSHOT, R.T_PRIMER]),
    ("what do you think of gold", R.UNKNOWN, []),      # a word, not Barrick
    # 2026-09-30: an options question on a stock is a view with a chain attached
    ("should i slam calls on ACN earnings", R.OPTIONS_CHAIN,
     [R.T_CHAIN, R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_EDATE]),
    # 2026-11-13 harness: "calls into earnings" was read as a view, with no chain
    ("nvda calls into earnings?", R.OPTIONS_CHAIN,
     [R.T_CHAIN, R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_EDATE]),
    ("what's the OI on SPY 600c", R.OPTIONS_CHAIN, [R.T_CHAIN]),     # a fund: no snapshot
    # a bare ticker is a view question; a word or a member is not
    ("MU?", R.TICKER_OPINION, [R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_PRICE]),
    ("$aeva", R.TICKER_OPINION, [R.T_RESEARCH, R.T_NEWS, R.T_SNAPSHOT, R.T_PRIMER, R.T_PRICE]),
    ("BK?", R.UNKNOWN, []),
    ("huh?", R.UNKNOWN, []),
    ("SPY?", R.UNKNOWN, []),
    # not opinions: a price read, a profile, a room read
    ("how is MU looking", R.PRICE, [R.T_PRICE, R.T_SNAPSHOT, R.T_PRIMER]),
    ("what do you think of the market today", R.UNKNOWN, []),
]


def test_every_labelled_question_gets_its_shape():
    bad = []
    for q, shape, tools in CASES:
        r = R.classify(q)
        got_tools = [t for t, _ in r.prefetch]
        if r.shape != shape or got_tools != tools:
            bad.append((q, r.shape, got_tools, "expected", shape, tools))
    assert not bad, "\n".join(str(b) for b in bad)


def test_reply_context_is_stripped_before_shaping():
    q = ("[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n\"→ **MDB** drops AMC\"\n\n"
         "[SV's message to you]\nyou missed dell")
    r = R.classify(q)
    assert r.shape in (R.UNKNOWN, R.BANTER) or "DELL" in r.tickers
    q2 = "[VERBATIM RECENT MESSAGES — BK (bankerkyle) — for accurate quoting]\n  2026-09-02 x\n\nif this was 10k what is teh return"
    assert R.classify(q2).shape == R.UNKNOWN


def test_tickers_prefer_cashtags_and_skip_stopwords():
    assert R.extract_tickers("$AAPL and $nvda") == ["AAPL", "NVDA"]
    assert R.extract_tickers("is AI capex peaking, CPI tomorrow") == []
    assert R.extract_tickers("what's HPE at") == ["HPE"]
    assert R.extract_tickers("BTC and ETH ripping") == ["BTC", "ETH"]


def test_fantasy_only_when_a_league_is_configured():
    assert R.classify("who's top of the standings this week").shape != R.FANTASY
    assert R.classify("who's top of the standings this week", fantasy_enabled=True).shape == R.FANTASY


def test_tool_policy_hides_chat_search_from_data_shapes():
    price = R.classify("what's TSLA at")
    assert R.T_CHAT not in price.allowed_tools() and R.T_PRICE in price.allowed_tools()
    ledger = R.classify("show all of Abe's current holdings")
    assert R.T_TRADES in ledger.allowed_tools() and not ledger.google_allowed()
    slate = R.classify("who reports today")
    assert not slate.google_allowed(), "a slate question never goes to Google"
    # 2026-09-30: the room's chat is a room tool, never a research source
    view = R.classify("what do you think of MU upcoming earnings")
    assert R.T_CHAT not in view.allowed_tools() and R.T_RESEARCH in view.allowed_tools()
    assert view.google_allowed() and view.needs_web and not view.is_factual
    unknown = R.classify("you good?")
    assert R.T_CHAT not in unknown.allowed_tools(), "the catch-all no longer offers chat search"
    assert R.T_CHAT in R.classify("what did BK say about MU yesterday").allowed_tools()
    assert R.T_CHAT in R.classify("show all of Abe's current holdings").allowed_tools()


def _tool(names=None, google=False, code=False):
    t = SimpleNamespace(function_declarations=None, google_search=None, code_execution=None)
    if names:
        t.function_declarations = [SimpleNamespace(name=n) for n in names]
    if google:
        t.google_search = object()
    if code:
        t.code_execution = object()
    return t


def test_filter_tools_keeps_code_execution_and_applies_policy():
    tools = [_tool(google=True), _tool(code=True), _tool([R.T_CHAT]), _tool([R.T_PRICE]),
             _tool([R.T_SLATE]), _tool(["some_new_tool"])]
    kept = R.filter_tools(R.classify("what's TSLA at"), tools)
    kinds = [(t.google_search is not None, t.code_execution is not None,
              [d.name for d in (t.function_declarations or [])]) for t in kept]
    assert (True, False, []) in kinds, "PRICE allows Google for the why"
    assert (False, True, []) in kinds, "code execution always survives"
    assert (False, False, [R.T_PRICE]) in kinds
    assert (False, False, [R.T_CHAT]) not in kinds
    assert (False, False, ["some_new_tool"]) in kinds, "unknown declarations are kept"
    kept2 = R.filter_tools(R.classify("who reports today"), tools)
    assert not any(t.google_search is not None for t in kept2)


def test_factual_and_web_flags_follow_the_shape():
    assert R.classify("what's TSLA at").is_factual and not R.classify("what's TSLA at").needs_web
    assert R.classify("why is mrvl down off avgo earnings").needs_web
    assert R.classify("show all of Abe's current holdings").is_factual
    assert not R.classify("you good?").deterministic


def test_inject_text_says_so_on_error():
    txt = R.inject_text(R.T_SLATE, {"status": "error", "error": "feed down"})
    assert "do not fill the gap from memory" in txt and "feed down" in txt



# 2026-09-02 review: shapes that stripped the right tool, and lead-in
# words that became tickers.
def test_quote_and_public_figure_questions_are_not_room_history():
    r = R.classify("quote TSLA")
    assert r.shape == R.PRICE and r.prefetch == [(R.T_PRICE, {"symbols": ["TSLA"]}),
                                                  (R.T_SNAPSHOT, {"symbol": "TSLA"}),
                                                  (R.T_PRIMER, {"symbol": "TSLA", "wait": False})], r
    r = R.classify("what did powell say today")
    assert r.shape != R.CHAT_HISTORY and r.google_allowed(), r
    assert R.classify("what did abe say about semis").shape == R.CHAT_HISTORY
    assert R.classify("quote abe's take on nvda").shape == R.CHAT_HISTORY


def test_lead_in_words_are_not_tickers():
    assert R.extract_tickers("what's the price of gold") == []
    r = R.classify("when is the next fed meeting")
    assert r.shape == R.ECON_CALENDAR and r.prefetch, r
    assert R.classify("what is CPI in march").shape == R.ECON_CALENDAR


def test_index_and_crypto_price_questions_route_to_the_price_tool():
    r = R.classify("what's the VIX at right now")
    assert r.shape == R.PRICE and r.prefetch == [(R.T_PRICE, {"symbols": ["^VIX"]})], r
    r = R.classify("what's spx at")
    assert r.prefetch == [(R.T_PRICE, {"symbols": ["^GSPC"]})], r
    r = R.classify("btc price?")
    assert r.shape == R.PRICE and r.prefetch == [(R.T_PRICE, {"symbols": ["BTC"]})], r


def test_ledger_and_chat_shapes_are_factual():
    assert R.classify("show all of Abe's current holdings").is_factual
    assert R.classify("what did abe say about semis").is_factual


def test_every_prefetch_tool_has_an_executor_in_phase_2():
    from discord_bot import bot as B
    src = B._ask_pipeline_source()
    used = set()
    for q in ("who reports today", "when does NVDA report", "what's TSLA at",
              "NVDA options chain", "when is CPI", "how has NVDA done ytd",
              "how has NVDA traded", "why is nvda down, odds it beats"):
        used |= {t for t, _ in R.classify(q).prefetch}
    used |= {t for t, _ in R.classify("league standings", fantasy_enabled=True).prefetch}
    used |= {t for t, _ in R.classify("what is the room piled into").prefetch}
    assert used >= {R.T_SLATE, R.T_EDATE, R.T_PRICE, R.T_CHAIN, R.T_ECON, R.T_HISTORY, R.T_FANTASY, R.T_ROOM,
                    R.T_STATS}
    for t in used:
        const = [k for k, v in vars(R).items() if k.startswith("T_") and v == t][0]
        assert f"_ask_router.{const}: _execute_" in src, t


# 2026-09-03: the fantasy shape used to require "draft grade"/"draft
# pick" and prefetched standings for every question, so a draft ask got
# pre-season zeros injected as the authoritative block.
def test_fantasy_gate_catches_the_room_phrasings():
    for q in ("who won the draft", "grade my draft", "draft recap",
              "best waiver pickup", "who should i start this week",
              "start or sit gibbs", "my matchup this week", "faab left",
              "trending adds", "who is in the league", "whats on my roster",
              # 2026-09-13: went UNKNOWN in the gambling channel and the
              # model called lookup_market_price with message words as tickers
              "MHJ or Sutton in non PPR", "who do i want in half-ppr"):
        assert R.classify(q, fantasy_enabled=True).shape == R.FANTASY, q


def test_fantasy_gate_does_not_steal_trading_questions():
    # The shape strips Google and every market tool, so a false positive
    # is expensive. "my team" and "first place" are deliberately not gate
    # words.
    for q in ("my team is bleeding on this trade", "first place in the s&p sectors",
              "whats DKNG at", "draftkings earnings date", "who reports today",
              "whats the lineup for tomorrow earnings", "trade idea on nvda",
              "how many times did bk say bench"):
        assert R.classify(q, fantasy_enabled=True).shape != R.FANTASY, q


def test_fantasy_prefetch_topic_follows_the_question():
    cases = {
        "who won the draft": "draft",
        "grade my draft": "draft",
        "best waiver pickup": "transactions",
        "faab left": "transactions",
        "trending adds": "trending",
        "who should i start this week": "projections",
        "my matchup this week": "matchups",
        "who is in the league": "league",
        "league standings": "table",
        "hows the league doing": "table",
        "week 6 standings": "table",
        "fantasy league thoughts": "standings",   # fallback
    }
    for q, topic in cases.items():
        r = R.classify(q, fantasy_enabled=True)
        want = {"topic": topic, "week": 6} if q == "week 6 standings" else {"topic": topic}
        assert r.prefetch == [(R.T_FANTASY, want)], (q, r.prefetch)


def test_roster_questions_are_not_prefetched():
    # topic=roster needs a manager the router cannot resolve; prefetching
    # would inject "could not match a manager" as authoritative.
    r = R.classify("whats on my roster", fantasy_enabled=True)
    assert r.shape == R.FANTASY and r.prefetch == [], r


def test_fantasy_topics_are_all_real_sleeper_topics():
    from report.sleeper_data import TOPICS
    for _topic, _rx in R._TOPIC_RES:
        assert _topic in TOPICS, _topic
    assert R.fantasy_topic("something with no topic words") in TOPICS


def test_code_execution_survives_the_fantasy_tool_filter():
    class _FD:
        def __init__(s, n): s.name = n

    class _T:
        def __init__(s, names=None, google=None, code=None):
            s.function_declarations = [_FD(n) for n in names] if names else None
            s.google_search = google
            s.code_execution = code
    tools = [_T(google="g"), _T(code="c")] + [_T([n]) for n in sorted(R.ALL_TOOLS - {R.T_GOOGLE})]
    route = R.classify("who won the draft", fantasy_enabled=True)
    kept = R.filter_tools(route, tools)
    assert any(t.code_execution for t in kept), "sandbox must stay: it is how the answer is computed"
    # Google stays for player news and injuries, which the league tool
    # cannot answer; league STATE still comes from the injected payload.
    assert any(t.google_search for t in kept)
    decls = {d.name for t in kept if t.function_declarations for d in t.function_declarations}
    assert decls == {R.T_FANTASY, R.T_CHAT}, decls


# 2026-09-03, owner: "if the asker is asking in the football channel,
# it's gonna be about the sleeper fantasy".
_FC = "🏈-fantasy-football-yapping-🏈"
_SC = "💬-stonks-yapping-💬"


def test_football_channel_makes_loose_questions_league_questions():
    for q in ("hows my team looking", "whos winning this week", "whats declans record",
              "should i bench my te", "stream a defense this week", "is bijan a good start"):
        assert R.classify(q, fantasy_enabled=True, channel_name=_FC).shape == R.FANTASY, q
        # Outside that channel the same words stay generic.
        assert R.classify(q, fantasy_enabled=True, channel_name=_SC).shape != R.FANTASY, q
    # An unambiguous phrase is a league question in any channel.
    assert R.classify("thoughts on my flex spot", fantasy_enabled=True,
                      channel_name=_SC).shape == R.FANTASY


def test_football_channel_does_not_swallow_stronger_shapes_or_banter():
    strong = {"whats nvda at": R.PRICE, "when is CPI": R.ECON_CALENDAR,
              "who reports today": R.EARNINGS_SLATE, "abes trade log": R.MEMBER_LEDGER}
    for q, shape in strong.items():
        assert R.classify(q, fantasy_enabled=True, channel_name=_FC).shape == shape, q
    for q in ("you good?", "lol what", "yo"):
        assert R.classify(q, fantasy_enabled=True, channel_name=_FC).shape == R.UNKNOWN, q


def test_channel_fallback_does_not_prefetch_a_guessed_topic():
    # A player-news ask has no league topic; injecting standings would
    # label an irrelevant payload authoritative.
    for q in ("any injury news on cmc", "stream a defense this week"):
        r = R.classify(q, fantasy_enabled=True, channel_name=_FC)
        assert r.shape == R.FANTASY and r.prefetch == [], (q, r.prefetch)
    # A start/sit question fetches the named player's projection, which is
    # his data, not a guessed topic (2026-10-11).
    r = R.classify("is bijan a good start", fantasy_enabled=True, channel_name=_FC)
    assert r.prefetch == [(R.T_FANTASY, {"topic": "projections",
                                         "players": "is bijan a good start"})], r.prefetch
    # One that does name a topic still prefetches it.
    r = R.classify("whos winning this week", fantasy_enabled=True, channel_name=_FC)
    assert r.prefetch == [(R.T_FANTASY, {"topic": "matchups"})], r.prefetch


def test_fantasy_shape_keeps_google_and_chat_search():
    r = R.classify("who won the draft", fantasy_enabled=True)
    assert r.google_allowed(), "player news and injuries need the web"
    assert R.T_CHAT in r.allowed_tools(), "'what did BK say about the draft' needs chat"
    assert R.T_PRICE not in r.allowed_tools()


# 2026-09-03, owner named the six shapes the room will actually ask.
def test_the_six_common_league_questions():
    from report.sleeper_data import manager_for_discord_id
    bk = manager_for_discord_id(423994649317736448)
    assert bk == "BK", bk

    def route(q):
        return R.classify(q, fantasy_enabled=True, channel_name=_FC, asker_manager=bk)

    # A manager gets their whole week first (roster with projections
    # and slots, opponent's lineup, record, standings); topics the
    # situation payload lacks ride alongside.
    sit = (R.T_FANTASY, {"topic": "situation", "member": "BK"})
    expected = {
        "who's gonna win the matchup": [sit],
        # a league-table question gets the table beside it (2026-11-19)
        # with the asker, whose row the posted lines lead with (2026-12-08)
        "whos gonna win the league": [sit, (R.T_FANTASY, {"topic": "table", "member": "BK"})],
        "who has the toughest remaining schedule over the next 5 weeks": [
            sit, (R.T_FANTASY, {"topic": "table", "member": "BK"})],
        "top 6 at the end of week 6": [sit, (R.T_FANTASY, {"topic": "table", "week": 6, "member": "BK"})],
        "hows my matchup": [sit],
        "hows my outlook": [sit],
        # two rosters against each other (report/roster_strength.py, 2026-11-26)
        "compare bk and declan teams": [(R.T_FANTASY, {"topic": "strength", "member": "BK"})],
        "is puka better than nabers": [sit],
        "rank the qbs": [sit],
        "who should i drop for puka": [sit],
        "should i pick up puka": [sit, (R.T_FANTASY, {"topic": "trending"})],
        "who won the draft": [sit, (R.T_FANTASY, {"topic": "draft"})],
        "who dropped puka": [sit, (R.T_FANTASY, {"topic": "transactions"})],
    }
    for q, pf in expected.items():
        r = route(q)
        assert r.shape == R.FANTASY, q
        assert r.prefetch == pf, (q, r.prefetch)
    # Not a manager: the narrow topic only, as before.
    r = R.classify("who should i start this week", fantasy_enabled=True, channel_name=_FC)
    assert r.prefetch == [(R.T_FANTASY, {"topic": "projections"})], r.prefetch


_SUNDAY_DEFERRAL = (
    "[MESSAGE BEING REPLIED TO — from 2pale — user_id 264777559026171905]\n"
    "\"Any chance my fantasy team is gomna pull out a win?\"\n\n"
    "[BK's message to you]\n"
    "[VERBATIM RECENT MESSAGES — 2Pale (2pale) — for accurate\n"
    "quoting when the question references them; quote LINE FOR LINE]\n"
    "  2026-10-05T01:14 #🏈-fantasy-football-yapping-🏈 — Im cracked\n\n"
    "Weigh in on this.")


def test_last_line_skips_a_quoted_block_after_the_reply_marker():
    assert R._last_line(_SUNDAY_DEFERRAL) == "Weigh in on this."


def test_a_handed_over_question_is_routed_as_its_author_asked_it():
    d = R.deferred_question(_SUNDAY_DEFERRAL, bot_user_id=1422761344322502807)
    assert d == {"question": "Any chance my fantasy team is gomna pull out a win?",
                 "author": "2pale", "user_id": 264777559026171905}
    r = R.classify(d["question"], fantasy_enabled=True, channel_name=_FC,
                   asker_manager="2Pale")
    assert r.shape == R.FANTASY
    assert r.prefetch[0] == (R.T_FANTASY, {"topic": "situation", "member": "2Pale"})
    assert "2pale" in R.deferred_note("2pale")


def test_a_real_question_in_a_reply_is_not_a_hand_over():
    for own in ("how many points did puka score", "thoughts on puka?",
                "weigh in on nvda calls"):
        assert R.deferred_question(_SUNDAY_DEFERRAL.replace("Weigh in on this.", own)) is None, own
    for own in ("thoughts?", "weigh in", "answer him bot", "wdyt"):
        assert R.deferred_question(_SUNDAY_DEFERRAL.replace("Weigh in on this.", own)), own
    q = _SUNDAY_DEFERRAL.replace("Weigh in on this.", "how many points did puka score")
    to_bot = _SUNDAY_DEFERRAL.replace("user_id 264777559026171905", "user_id 1")
    assert R.deferred_question(to_bot, bot_user_id=1) is None


def test_win_chance_questions_in_the_football_channel_get_league_data():
    for q in ("what % chance of winning did Jamal have before this Panthers?",
              "whats my win probability", "odds of winning this week?"):
        r = R.classify(q, fantasy_enabled=True, channel_name=_FC, asker_manager="BK")
        assert r.shape == R.FANTASY, q
        assert (R.T_FANTASY, {"topic": "matchups"}) in r.prefetch, q
    # outside the football channel the same words stay a market question
    r = R.classify("what are the odds of a fed cut in december", fantasy_enabled=True,
                   channel_name="stonks-yapping", asker_manager="BK")
    assert r.shape == R.NEWS_EVENT


def test_first_person_lookups_need_a_known_manager():
    # A non-manager asking "my roster" gets no prefetch rather than a
    # "could not match a manager" payload labelled authoritative.
    r = R.classify("whats on my roster", fantasy_enabled=True, channel_name=_FC, asker_manager="")
    assert r.shape == R.FANTASY and r.prefetch == []
    r = R.classify("whats on my roster", fantasy_enabled=True, channel_name=_FC, asker_manager="BK")
    assert r.prefetch == [(R.T_FANTASY, {"topic": "situation", "member": "BK"})]
    # Someone else's roster: the asker's situation is still the base
    # payload (it carries the standings and the week); the model calls
    # roster for the named manager itself.
    r = R.classify("whats on declans roster", fantasy_enabled=True, channel_name=_FC, asker_manager="BK")
    assert r.prefetch == [(R.T_FANTASY, {"topic": "situation", "member": "BK"})], r.prefetch


def test_every_manager_maps_to_a_room_name():
    from report.sleeper_data import DISCORD_TO_MANAGER, SLEEPER_TO_DISCORD, manager_for_discord_id
    assert len(DISCORD_TO_MANAGER) >= len(SLEEPER_TO_DISCORD)
    for aid, _u, room in SLEEPER_TO_DISCORD.values():
        assert manager_for_discord_id(aid) == room, aid
    assert manager_for_discord_id(None) == "" and manager_for_discord_id("nope") == ""


# 2026-09-03 incident: phase 2 built its "missing executor" list with
# set(route.prefetch), and a prefetch entry is (tool, dict), so every
# routed question raised TypeError and answered "Something broke on my
# end" for a day. This runs the real splitter over every shape.
def test_prefetch_plan_never_hashes_the_args_dict():
    from discord_bot.bot import _ask_prefetch_plan
    execs = {R.T_SLATE: 1, R.T_EDATE: 1, R.T_PRICE: 1, R.T_CHAIN: 1,
             R.T_ECON: 1, R.T_HISTORY: 1, R.T_FANTASY: 1, R.T_RESEARCH: 1, R.T_SNAPSHOT: 1,
             R.T_NEWS: 1, R.T_PRIMER: 1, R.T_STATS: 1}
    questions = [
        "who reports today", "when does NVDA report", "what's TSLA at",
        "NVDA options chain", "when is CPI", "how has NVDA done since january",
        "why is nvda down, odds it beats", "what does CLS do", "who won the draft",
        "who should i start this week", "whats on my roster", "you good?",
    ]
    for q in questions:
        route = R.classify(q, fantasy_enabled=True, channel_name=_FC, asker_manager="BK")
        plan, missing = _ask_prefetch_plan(route, execs)
        assert missing == [], (q, missing)
        assert plan == list(route.prefetch), (q, plan)
        for _tool, args in plan:
            assert isinstance(args, dict), (q, args)


def test_prefetch_plan_reports_a_tool_with_no_executor():
    from discord_bot.bot import _ask_prefetch_plan
    route = R.classify("what's TSLA at")
    assert route.prefetch, "fixture needs a prefetch"
    plan, missing = _ask_prefetch_plan(route, {})
    assert plan == [] and missing == [R.T_PRICE, R.T_SNAPSHOT, R.T_PRIMER], (plan, missing)


def test_every_router_tool_has_a_production_prefetch_executor():
    """A tool the router prefetches but bot.py cannot run is dropped
    silently at runtime; pin that every T_* the router emits is mapped."""
    import inspect
    from discord_bot import bot
    src = inspect.getsource(bot._ask_02_call_model_with_tools)
    for name in ("T_SLATE", "T_EDATE", "T_PRICE", "T_CHAIN", "T_ECON", "T_HISTORY",
                 "T_FANTASY", "T_ROOM", "T_RESEARCH", "T_SNAPSHOT", "T_NEWS", "T_PRIMER"):
        assert f"_ask_router.{name}:" in src, name


# 2026-09-03 ask-log review: figures answered from memory with no tool
# and no search. These shapes now route to the web with FACT register.
def test_sourced_figure_questions_route_to_the_web():
    for q in ("whats the probability according to kalshi or polymarket on fed raising rates",
              "why didnt you tell us there was a cybercab event today"):
        r = R.classify(q)
        assert r.shape == R.NEWS_EVENT and r.google_allowed() and r.is_factual, (q, r)
    # One field of a named company's numbers is a data lookup since
    # 2026-10-18 (audit A20): price and snapshot, still web-allowed.
    for q in ("what's NVDA shares outstanding",
              "how much total market cap does 1$ of NVDA stock price moving represent"):
        r = R.classify(q)
        assert r.shape == R.PRICE and r.google_allowed() and r.is_factual, (q, r)
        assert (R.T_SNAPSHOT, {"symbol": "NVDA"}) in r.prefetch
    # "float" alone is a verb in this room.
    assert R.classify("float the idea to abe").shape == R.UNKNOWN


def test_implied_move_routes_to_the_chain_unless_past_tense():
    r = R.classify("implied move on lulu earnings")
    assert r.shape == R.OPTIONS_CHAIN and r.prefetch == [
        (R.T_CHAIN, {"symbol": "LULU", "through_earnings": True}), (R.T_RESEARCH, {"symbol": "LULU", "days": 14}),
        (R.T_NEWS, {"symbol": "LULU"}), (R.T_SNAPSHOT, {"symbol": "LULU"}),
        (R.T_PRIMER, {"symbol": "LULU", "wait": True}),
        (R.T_EDATE, {"symbol": "LULU"})], r
    assert R.classify("expected move on nvda").shape == R.OPTIONS_CHAIN
    # After the print the chain prices the next expiry; the answer lives
    # on the web, so the shape must keep Google. Chat search left the
    # catch-all on 2026-09-30 (the room is not a research source); a
    # room-history question still reaches it through the CHAT shape.
    r = R.classify("what was the implied move for LULU earnings?")
    # not the options chain; since 2026-10-08 a ticker with no other shape
    # gets the stock data, which keeps Google
    assert r.shape in (R.UNKNOWN, R.TICKER_OPINION) and r.shape != R.OPTIONS_CHAIN
    assert r.google_allowed() and R.T_CHAT not in r.allowed_tools(), r


# 2026-09-04, owner: "is the bot able to tell when most of the room are
# piled into the same plays?" The ledger could; nothing pointed at it,
# and "what's the room piled into" matched the CHAT shape's "what's the
# room" and searched chat text for ticker mentions instead.
def test_crowding_questions_route_to_the_room_positions_tool():
    for q in ("what is the room piled into", "what are most people in right now",
              "are we all in the same trade", "whats the most crowded position in the room",
              "what is everyone holding", "whos in PLTR", "who is all in nvda"):
        r = R.classify(q, fantasy_enabled=True)
        assert r.shape == R.ROOM_CROWDING, (q, r.shape)
        assert r.prefetch and r.prefetch[0][0] == R.T_ROOM, (q, r.prefetch)
        assert not r.google_allowed(), "the room's book is not on the web"
        assert R.T_ROOM in r.allowed_tools() and R.T_CHAT not in r.allowed_tools()
    # "right now" narrows the window
    assert R.classify("what are most people in right now").prefetch == [(R.T_ROOM, {"days": 3})]
    assert R.classify("what is the room piled into").prefetch == [(R.T_ROOM, {"days": 14})]


def test_crowding_shape_does_not_steal_neighbouring_shapes():
    assert R.classify("whats the room saying about IBIT").shape == R.CHAT_HISTORY
    assert R.classify("what did BK say about MU yesterday").shape == R.CHAT_HISTORY
    assert R.classify("show all of Abe's current holdings").shape == R.MEMBER_LEDGER
    assert R.classify("who is in the league", fantasy_enabled=True).shape == R.FANTASY
    assert R.classify("whats nvda at").shape == R.PRICE
    assert R.classify("are we in a recession").shape != R.ROOM_CROWDING


def test_room_positions_lead_carries_the_entry_bias_caveat():
    txt = R.inject_text(R.T_ROOM, {"status": "ok", "positions": [{"ticker": "PLTR", "members": 9}]})
    assert "entry-biased" in txt and "upper bound" in txt and "PLTR" in txt


def test_bot_reexports_every_tool_builder_and_executor():
    """bot.py imports the tool layer by an explicit name list and then
    CALLS those names in _tools_all and _tool_executors. A builder or
    executor missing from the list is a NameError on the first /ask
    after deploy, which no import-time check catches (2026-09-04: the
    room-positions tool was declared, registered and undocumented in
    the re-export list all at once)."""
    import re
    from discord_bot import ask_tools as T, bot as B
    names = [n for n in dir(T) if re.match(r"_(build_\w+_tool|execute_\w+)$", n)]
    assert names, "no tool-layer names found"
    missing = [n for n in names if not hasattr(B, n)]
    assert missing == [], f"bot.py does not re-export: {missing}"
    src = B._ask_pipeline_source()
    for n in names:
        if n.startswith("_build_") and f"{n}()" in src:
            assert hasattr(B, n), n

def test_an_attached_image_is_the_subject_for_every_prefetch():
    """Owner 2026-09-09: "not all screenshots are lineups, just consider
    screenshots in the context in general." A bet slip, a chart, a fill
    or an article is as much the question as a roster is, and every
    prefetch is injected as authoritative without having seen any of
    them."""
    for tool in (R.T_PRICE, R.T_SLATE, R.T_ROOM, R.T_ECON, R.T_CHAIN,
                 R.T_FANTASY):
        txt = R.inject_text(tool, {"status": "ok"}, has_images=True)
        assert "AN IMAGE IS ATTACHED" in txt, tool
        assert "the image is the subject" in txt, tool
        assert "AN IMAGE IS ATTACHED" not in R.inject_text(tool, {"status": "ok"}), tool


def test_a_fantasy_answer_is_told_where_to_get_numbers():
    """The other half of the same complaint: the football answers were
    adjectives. topic=projections carries pts_ppr for every NFL player,
    so an outside-league screenshot can be rated on real figures."""
    txt = R.inject_text(R.T_FANTASY, {"status": "ok"})
    assert "NUMBERS OR IT IS NOT AN ANSWER" in txt
    assert "topic=projections" in txt
    assert "EVERY NFL player" in txt


def test_an_attached_image_outranks_the_prefetched_sleeper_roster():
    """2026-09-09: three "rate my team" asks with a screenshot of a
    DIFFERENT league. Two came back naming the same three players from
    the asker's Omnibeta Sleeper roster, for two different screenshots,
    and the asker re-asked with "using the screenshot attached" and got
    the same answer. The payload is authoritative for Omnibeta and must
    not be authoritative for the picture."""
    payload = {"status": "ok", "topic": "roster", "starters": ["Mahomes"]}
    with_img = R.inject_text(R.T_FANTASY, payload, has_images=True)
    assert "AN IMAGE IS ATTACHED" in with_img
    assert "different team" in with_img
    no_img = R.inject_text(R.T_FANTASY, payload)
    assert "AN IMAGE IS ATTACHED" not in no_img
    # the league-state framing survives in both
    assert "LEAGUE STATE" in with_img and "LEAGUE STATE" in no_img


def test_only_fantasy_gets_the_omnibeta_clarification():
    """The generic note goes on every tool; only fantasy has a league of
    its own to be confused with."""
    for tool in (R.T_PRICE, R.T_SLATE, R.T_ROOM, R.T_ECON):
        assert "OMNIBETA" not in R.inject_text(
            tool, {"status": "ok"}, has_images=True), tool
    assert "OMNIBETA" in R.inject_text(
        R.T_FANTASY, {"status": "ok"}, has_images=True)


def test_the_caller_passes_the_image_flag_through():
    from discord_bot import bot as B
    src = B._ask_pipeline_source()
    i = src.index("inject_text(")
    assert "has_images=_has_attached_image" in src[i:i + 200], src[i:i + 200]
    # and the flag is derived from the parts the images were put into
    assert "_has_attached_image = any(" in src
    assert "inline_data" in src


if __name__ == "__main__":
    sys.exit("run via: py -3.12 tests/run_tests.py")


def test_audit_2026_10_08_fantasy_routing():
    # a sex joke ending "gimme a second chance" got BK's Week 5 matchup
    q = "I’ll clap Brenda’s cheeks in the school bathroom then tell her to gimme a second chance"
    assert R.classify(q, fantasy_enabled=True, channel_name=_FC).shape != R.FANTASY
    # "how am I doing" in the football channel is the asker's team, with a
    # phone's curly apostrophe
    for q in ("how do I know if I’m doing well", "how am I doing", "hows my team doing"):
        r = R.classify(q, fantasy_enabled=True, channel_name=_FC, asker_manager="DeeP FRieD")
        assert r.shape == R.FANTASY, q
        assert (R.T_FANTASY, {"topic": "situation", "member": "DeeP FRieD"}) in r.prefetch, q
    # a real win-chance question still gets league data
    assert R.classify("what % chance of winning did Jamal have", fantasy_enabled=True,
                      channel_name=_FC).shape == R.FANTASY


def test_curly_apostrophes_route_like_straight_ones():
    q = "Abe’s record on slams the last 90 days"
    assert R.classify(q).shape == R.classify(q.replace("’", "'")).shape == R.MEMBER_LEDGER


def _reply(parent, own):
    return (f'[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n"{parent}"\n\n'
            f"[Monsoon's message to you]\n{own}")


def test_audit_2026_10_08_stock_questions_get_stock_data():
    # a ticker and a market word, no other shape
    for q, sym in (("why is WDC hammered today", "WDC"), ("is NVDA a buy", "NVDA")):
        r = R.classify(q)
        assert r.shape == R.TICKER_OPINION and r.tickers[0] == sym, q
        assert (R.T_SNAPSHOT, {"symbol": sym}) in r.prefetch
    assert R.classify("what happened to twst").tickers == ["TWST"]
    # a follow-up takes the ticker of the message it replies to
    r = R.classify(_reply("$APLD reports today after the close", "give me the earnings numbers"))
    assert r.tickers == ["APLD"] and (R.T_EDATE, {"symbol": "APLD"}) in r.prefetch
    assert R.classify(_reply("CoreWeave ($CRWV) carries $35B of debt", "how much the cap worths")
                      ).tickers == ["CRWV"]
    # banter stays banter
    for q in ("WTF?", "LMAO", _reply("CoreWeave ($CRWV) carries $35B of debt", "lol")):
        assert R.classify(q).shape == R.UNKNOWN, q


def test_a_sector_question_prices_its_bellwethers():
    r = R.classify("why is memory down today")
    assert r.shape == R.NEWS_EVENT and r.tickers[0] == "MU"
    assert (R.T_PRICE, {"symbols": ["MU", "SNDK", "WDC", "STX"]}) in r.prefetch
    assert (R.T_NEWS, {"symbol": "MU", "basket": True}) in r.prefetch
    assert R.classify("what is the room positioned in heading into tomorrow").prefetch == [
        (R.T_ROOM, {"days": 3})]


def test_a_chat_count_question_searches_before_the_first_call():
    r = R.classify('how many times has Abe said "slam" in the last 90 days')
    assert r.shape == R.CHAT_HISTORY
    assert r.prefetch == [(R.T_CHAT, {"keyword": "slam", "days": 90})]
    assert R.classify("what did kloh say about gamma").prefetch == []


def test_an_apostrophe_is_not_a_quote():
    assert R._quoted_term("how many times did Abe's crew say 'slam'") == "slam"
    assert R._quoted_term('did he type "send it" today') == "send it"


def test_election_and_correction_questions_are_news_2026_10_10():
    """"How many votes did Hitler Mussolini win by today in Peru" went to
    banter with no search and was answered "zero"; he had won. The asker's
    "Wrong. Hitler Mussolini won." then got a second joke."""
    assert R.classify("How many votes did Hitler Mussolini win by today in Peru").shape == R.NEWS_EVENT
    assert R.classify("who won the election in argentina").shape == R.NEWS_EVENT
    q = ('[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n"zero, unless"\n\n'
         "[Sam's message to you]\nWrong. Hitler Mussolini won. You’re a fool.")
    assert R.classify(q).shape == R.NEWS_EVENT
    # a correction about the asker is banter, not news
    assert R.classify("nope you lost").shape != R.NEWS_EVENT


def test_math_with_how_many_times_is_not_chat_history_2026_10_10():
    assert R.classify("How many times do I need to 10x $100 to get to $1b").shape != R.CHAT_HISTORY
    assert R.classify("how many times has kyle said gay this week").shape == R.CHAT_HISTORY


def test_is_x_a_good_short_is_a_stock_view_2026_10_10():
    """"is hood a good short here" ran no research or outline and invented
    support levels."""
    for q in ("is hood a good short here", "is nvda a buy", "is mu a good long here"):
        assert R.classify(q).shape == R.TICKER_OPINION, q


def test_a_reply_to_a_logged_trade_prices_its_symbol_2026_10_10():
    """Replies to the bot's trade-log posts quoted prices from search
    snippets (RDDT "around $150" while it traded 153-156)."""
    head = ('[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1422761344322502807]\n'
            '"📝 Logged: [**#kyle-alerts**](https://discord.com/channels/1/2/3) ')
    q = head + ('TRIM **RDDT 160C 10-16** @4.05 (+97.6%) — "Out half""\n\n'
                "[Sam's message to you]\nHoly fuck Reddit about to go on a generational run")
    r = R.classify(q)
    assert r.shape == R.UNKNOWN          # still banter, the classifier decides
    assert r.prefetch == [(R.T_PRICE, {"symbols": ["RDDT"]})]
    q2 = head + ('OPEN **TSLA 400C 10-16** @1.98 — "4x TSLA""\n\n'
                 "[Sam's message to you]\nNice I’m already in")
    assert R.classify(q2).prefetch == [(R.T_PRICE, {"symbols": ["TSLA"]})]


def test_outline_labels_and_chip_acronyms_are_not_tickers_2026_10_10():
    """The price backstop priced PRICE, NEWS and GPU on an NBIS answer."""
    got = R.extract_tickers("PRICE: NBIS at $221, GPU demand, NEWS and DRAM", lowercase=False,
                            all_tiers=True)
    assert "NBIS" in got and "DRAM" in got
    assert not {"PRICE", "NEWS", "GPU"} & set(got)


def test_tech_share_of_the_index_gets_both_figures_owner_2026_10_10():
    """Owner: "what % of the S&P is tech" counts Alphabet, Meta and Amazon,
    not only the Information Technology sector."""
    for q in ("what percentage of s&p500 is tech", "how much of the S&P is tech",
              "what % of spx is tech stocks", "tech weight in the s&p"):
        assert R.classify(q).shape == R.HISTORICAL_STAT, q
        note = R.tech_share_note(q)
        assert "Alphabet" in note and "Information Technology" in note, q
    assert R.tech_share_note("what percent of my portfolio is tech") == ""
    assert R.classify("how much is spy up today").shape == R.PRICE


def test_tech_share_ignores_technically_and_own_positions():
    assert R.tech_share_note("how much of the s&p is technically overbought") == ""
    assert R.tech_share_note("how much of my spy calls are tech") == ""


def test_start_sit_prefetches_named_players_2026_10_11():
    q = "Michael Wilson is the better pick for DeepFried instead of Odunze, right?"
    r = R.classify(q, fantasy_enabled=True, channel_name="🏈-fantasy-football-yapping-🏈",
                   asker_manager="bankerkyle")
    assert (R.T_FANTASY, {"topic": "projections", "players": q}) in r.prefetch


# 2026-10-18 audit: questions that reached the catch-all with no data.
def test_lowercase_ticker_beside_a_company_word():
    for q, sym in (("How big is this lawsuit for arm", "ARM"),
                   ("what was the investor day mentions for amat", "AMAT"),
                   ("any news on elmt", "ELMT")):
        r = R.classify(q)
        assert r.tickers == [sym] and (R.T_NEWS, {"symbol": sym}) in r.prefetch, (q, r)
    assert R.lower_context_tickers("this lawsuit is wild") == []


def test_own_and_room_history_questions_get_chat():
    for q in ("What was the day that I called those soxl 150 sellers pussies",
              "in the last 13 days, what has been the clearest top signal in this discord",
              "when did I call the top"):
        assert R.classify(q).shape == R.CHAT_HISTORY, q


def test_a_stated_report_date_checks_that_company():
    r = R.classify("spcx is reporting after close on 10/20")
    assert r.shape == R.EARNINGS_DATE and r.prefetch[0] == (R.T_EDATE, {"symbol": "SPCX"})
    assert R.classify("who reports after close today").shape == R.EARNINGS_SLATE


def test_crypto_move_prices_the_coins():
    r = R.classify("why is crypto dropping")
    assert r.shape == R.NEWS_EVENT and (R.T_PRICE, {"symbols": ["BTC", "ETH", "SOL"]}) in r.prefetch


def test_market_volume_prices_the_index_etfs_with_volume():
    r = R.classify("how is today's volume for stocks so far?")
    assert r.shape == R.PRICE
    assert r.prefetch == [(R.T_PRICE, {"symbols": ["SPY", "QQQ"], "with_volume": True})]


def test_a_funds_holdings_go_to_search_not_a_ticker():
    q = ("[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n"
         '"→ **Private fund status**: **VARA** is a private fund"\n\n'
         "[Arxfic's message to you]\nWhat are VARAs positions and sizes of positions?")
    r = R.classify(q)
    assert r.shape == R.NEWS_EVENT and r.tickers == [] and r.prefetch == [] and r.google_allowed()
    # a member's positions stay the ledger
    assert R.classify("what are abe's positions").shape == R.MEMBER_LEDGER


def test_a_bare_tag_under_a_message_is_passed_on():
    q = ('[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n"→ ASML reports Wednesday"\n\n'
         "[bulch's message to you]\n@abe (abullish_xyz)")
    assert R.mention_only(q) == "abe"
    assert R.mention_only(q.replace("@abe (abullish_xyz)", "@abe what do you think")) == ""


def test_a_bot_answers_capitals_are_not_its_subject():
    """2026-10-18 audit A13: "a $36 million DLA contract" made DLA the stock."""
    q = ("[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n"
         '"→ **Lock-up expiration** near for **ELMT**, backed by a $36 million DLA contract"\n\n'
         "[Sam's message to you]\nHow many shares unlocked?")
    assert R.reply_parent_tickers(q) == ["ELMT"]
    member = q.replace("from omniwiz", "from Sam").replace("**ELMT**", "ELMT")
    # a member's capitals count, but only ones something is listed under
    # (2026-10-30 audit, design note 1): DLA is the Defense Logistics Agency
    assert R.reply_parent_tickers(member) == ["ELMT"]


def test_a_reply_under_a_league_answer_stays_fantasy_2026_10_18():
    """Audit F3: "Weigh in on this." under a league answer got no league data."""
    q = ("[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n"
         '"might take more than a geopolitical crisis \n\nData: Sleeper league"\n\n'
         "[Vincenzo's message to you]\nWeigh in on this.")
    r = R.classify(q, fantasy_enabled=True, channel_name="🏈-fantasy-football-yapping-🏈")
    assert r.shape == R.FANTASY and r.prefetch, r
    assert R.classify(q, fantasy_enabled=True, channel_name="stonks").shape != R.FANTASY


def test_review_2026_10_18_router_precision():
    """Code review of the audit fixes: adjectives are not tickers, a named
    stock survives the fund route, a stock's volume is not the market's."""
    for q in ("that's fake news", "meme stock season is back", "great earnings from them"):
        assert R.lower_context_tickers(q) == [], q
    r = R.classify("which hedge funds added positions in NVDA")
    assert r.shape != R.NEWS_EVENT or r.tickers == ["NVDA"]
    assert "NVDA" in r.tickers
    r = R.classify("how's nvda volume today")
    assert r.prefetch != [(R.T_PRICE, {"symbols": ["SPY", "QQQ"], "with_volume": True})]


def test_audit_2026_10_26_router_cases():
    """Run-6 audit: SPCX follow-ups (A3) and reactions under a stock message (A9)."""
    nl = chr(10)
    earn = ("[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]" + nl
            + '"→ **After the bell:** NFLX, ISRG  Data: earnings calendar (Finnhub, Nasdaq)"' + nl + nl
            + "[SV's message to you]" + nl)
    for q in ("WHAT ABOUT SPACEX BRO", "Your forgot spcx", "ARE YOU RETARDED. SPACEX IS PUBLIC UNDER THE TICKER SPCX"):
        r = R.classify(earn + q)
        assert r.shape == R.EARNINGS_DATE and r.tickers == ["SPCX"], q
    assert R.extract_tickers("WHAT ABOUT SPACEX BRO") == ["SPCX"]
    logged = ("[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]" + nl
              + '"📝 Logged: OPEN **AVGO 340C 10-23** @3.10"' + nl + nl + "[Monsoon's message to you]" + nl)
    for q in ("Plz no ! Again ?", "Do I close ?", "ASTS PUTS PRINTED RETARD"):
        r = R.classify(logged + q)
        assert r.shape == R.UNKNOWN and r.prefetch == [(R.T_PRICE, {"symbols": ["AVGO"]})], q
    assert R.classify(logged + "should i buy the dip on it?").shape == R.TICKER_OPINION
    # A18: a member's trades in a name are the ledger, not a stock view
    assert R.classify("when was the last time Abe bought GLW calls and sold them "
                      "profitably").shape == R.MEMBER_LEDGER
    # the caller sets names_member when a room member is named
    assert R.classify("did kloh sell his NVDA calls", names_member=True).shape == R.MEMBER_LEDGER
    for q in ("should i buy NVDA", "is NVDA a buy"):
        assert R.classify(q).shape == R.TICKER_OPINION, q


def test_audit_2026_10_26_news_and_opinion_phrasings():
    """Run-6 A20: these fetched nothing."""
    for q, shape, t in (("why did googl dump", R.NEWS_EVENT, "GOOGL"),
                        ("why is MRNA going down", R.NEWS_EVENT, "MRNA"),
                        ("news driving nuai", R.NEWS_EVENT, "NUAI"),
                        ("how do we feel about hood", R.TICKER_OPINION, "HOOD")):
        r = R.classify(q)
        assert r.shape == shape and r.tickers == [t], q
    assert R.classify("how do you feel about me").shape == R.UNKNOWN


def test_audit_2026_10_26_room_open_positions():
    """Run-6 A23: every open position in the room, members included."""
    r = R.classify("and what open positions does the chat have rn")
    assert r.shape == R.ROOM_CROWDING and r.prefetch == [(R.T_ROOM, {"days": 3, "min_members": 1})]
    assert R.classify("what are my open positions").shape == R.MEMBER_LEDGER
    assert R.classify("what is the room piled into").prefetch == [(R.T_ROOM, {"days": 14})]


def test_audit_2026_10_26_deferred_company_news():
    """Run-6 A24: the parent "What was Tesla news" must fetch the news."""
    r = R.classify("What was Tesla news")
    assert r.tickers == ["TSLA"] and R.T_NEWS in [p[0] for p in r.prefetch]


def test_returns_after_events_get_history_and_google_2026_10_27():
    """Harness run: the SpaceX unlock question went to the view route, which
    never offers lookup_price_history."""
    r = R.classify("Give me 1 week and 1 month returns after the last few SpaceX unlocks")
    assert r.shape == R.HISTORICAL_STAT and R.T_HISTORY in r.allowed_tools() and r.google_allowed()
    assert R.classify("NVDA reports after the close").shape != R.HISTORICAL_STAT


def test_scoreboard_2026_10_28_catch_all_misses():
    """Factual questions the 2026-10-28 scoreboard found in the catch-all,
    each with the existing shape it belonged to, and the room's league-channel
    asides that must stay off the league."""
    ff, st = "🏈-fantasy-football-yapping-🏈", "💬-stonks-yapping-💬"
    cases = [
        ("what are the major earning releases this week", st, R.EARNINGS_SLATE),
        ("what earnings we have after 4pm", st, R.EARNINGS_SLATE),
        ("earnings after hours ? List them to me", st, R.EARNINGS_SLATE),
        ("was this morning earnings decent ?", st, R.EARNINGS_SLATE),
        ("what time are earnings today", st, R.EARNINGS_SLATE),
        ("when's ibm report", st, R.EARNINGS_DATE),
        ("what time apld report earnings", st, R.EARNINGS_DATE),
        ("what data comes out tomorrow", st, R.ECON_CALENDAR),
        ("any big data releases rest of week", st, R.ECON_CALENDAR),
        ("what are the upcoming market events in the next 10 trading days", st, R.ECON_CALENDAR),
        ("give me key calendar events for this week  that can affect the market", st, R.ECON_CALENDAR),
        ("odds fed dont raise rates", st, R.ECON_CALENDAR),
        ("why has TOST been trading down", st, R.NEWS_EVENT),
        ("what just happened with shop", st, R.NEWS_EVENT),
        ("what are all the good headlines that came out re: SMCI this week", st, R.NEWS_EVENT),
        ("what are the fundamentals for CRWD", st, R.PRICE),
        ("remind me if I have any open calls in members alert from past 7 days.", st, R.MEMBER_LEDGER),
        ("What calls do I have open that I haven't closed in members", st, R.MEMBER_LEDGER),
        ("has abe won a goog trade ever", st, R.MEMBER_LEDGER),
        ("what's abe glw play", st, R.MEMBER_LEDGER),
        ("what are abes and kyles current positions?", st, R.MEMBER_LEDGER),
        ("how many total messages have I sent in this channel", st, R.CHAT_HISTORY),
        ("can you give me a summary of this chat for the last 3 hours?", st, R.CHAT_HISTORY),
        ("what are all the matchups that are still close?", ff, R.FANTASY),
        ("who's currently projected to have the lowest score this week", ff, R.FANTASY),
        ("do i have any zero players", ff, R.FANTASY),
        ("whats the score of my game", ff, R.FANTASY),
        ("how likely am I to win my line up this week", ff, R.FANTASY),
        ("am i winning", ff, R.FANTASY),
        ("how am I looking this week", ff, R.FANTASY),
        # not league questions, though asked in the league channel
        ("what would a 3 leg parlay today of georgia alavama and texas all losing have paid?", ff, R.UNKNOWN),
        ("So a 100$ parlay wouldve paid 17.5k?", ff, R.UNKNOWN),
        ("What's the legal punishment, if any, for getting caught cheating on an ACT", ff, R.UNKNOWN),
        # a ranking question is not a price question
        ("Have I moved up or down in slurs ranking in the last month", st, R.UNKNOWN),
    ]
    for q, ch, shape in cases:
        assert R.classify(q, fantasy_enabled=True, channel_name=ch).shape == shape, q
    assert R.classify("when's ibm report").tickers == ["IBM"]
    # "kyle accepted the trade" in the league channel is the league
    assert R.classify("did kyle accept the trade", fantasy_enabled=True,
                      channel_name=ff).shape == R.FANTASY


def test_all_time_high_prefetches_each_name_2026_10_28():
    r = R.classify("tell me how far off % wise all time highs for WDC, SNDK, MU and SKHY")
    assert r.shape == R.PRICE_HISTORY
    assert r.prefetch == [(R.T_HISTORY, {"symbol": s, "all_time_high": True})
                          for s in ("WDC", "SNDK", "MU", "SKHY")]


def test_scoreboard_2026_10_28_review_precision():
    """Code review: session words do not take a named stock's print, and a
    member name beside a verb is banter."""
    for q in ("TSLA earnings after hours move", "NVDA earnings premarket reaction",
              "how did MU trade in the earnings run after 3 days"):
        assert R.classify(q).shape != R.EARNINGS_SLATE, q
    for q in ("Damn I guess I have to follow Abe plays instead",
              "It's nice that Abe makes the call after market closes", "kyle calls me lol"):
        assert R.classify(q).shape != R.MEMBER_LEDGER or "member ledger words" in R.classify(q).reason, q


def test_one_company_beside_a_session_word_is_that_company_2026_10_31():
    """"MSTR earnings after the bell." got the day's whole slate (2026-10-30
    audit). One listed company beside a session word is its own print; a
    request for the list, or two companies, is still the slate."""
    for q in ("MSTR earnings after the bell.", "mstr earnings tonight", "$mstr earnings tonight",
              "tesla earnings tonight", "MSTR earnings this week", "AAPL earnings tomorrow?"):
        r = R.classify(q)
        assert r.shape == R.EARNINGS_DATE, q
        assert r.prefetch[0][0] == R.T_EDATE and R.T_RESEARCH in [p[0] for p in r.prefetch], q
    r = R.classify("is AAPL reporting today")
    assert r.shape == R.EARNINGS_DATE and R.T_RESEARCH not in [p[0] for p in r.prefetch]
    for q in ("who reports tonight besides NVDA", "what else reports after the bell besides MSTR",
              "AMZN and AAPL earnings tonight", "earnings after the bell today", "WHO REPORTS TONIGHT"):
        assert R.classify(q).shape == R.EARNINGS_SLATE, q


def test_audit_run_13_a_word_is_not_a_ticker_and_one_stock_gets_its_data():
    """2026-11-17 to 11-19 (audit run 13). "what is the least valuable company
    by market cap" priced the ticker LEAST. "is NVDA gonna save us", "did nbis
    report" and "what time are nvda earninfs released" went to the catch-all
    with no stock data."""
    # an English word nothing is listed under is a word, plural or not
    for q in ("what is the least valuable company by market cap on the NYSE or nasdaq",
              "what is the most valuable company", "is water wet", "after hours earnings pls",
              "do a calculation of the win rate of the member channel is the past month"):
        assert R.classify(q).tickers == [], q
    assert R.classify("what’s ants opening mcap").shape == R.UNKNOWN
    assert R.classify("after hours earnings pls").shape == R.EARNINGS_SLATE
    # one listed stock in capitals, in a question: its data
    for q, sym in (("is NVDA gonna save us", "NVDA"), ("can NVDA save the market", "NVDA"),
                   ("what is ACH net income", "ACH")):
        r = R.classify(q)
        assert r.shape == R.TICKER_OPINION and r.tickers == [sym], q
        assert R.T_SNAPSHOT in [p[0] for p in r.prefetch], q
    # a lowercase symbol beside a word that says stock
    for q, sym in (("will tsla hold 400", "TSLA"), ("How much mcap has nvda lost these last week", "NVDA")):
        r = R.classify(q)
        assert r.shape == R.TICKER_OPINION and r.tickers == [sym], q
    # since 2026-11-21 these two are read as questions about the report
    for q, sym in (("did nbis report", "NBIS"), ("what time are nvda earninfs released", "NVDA")):
        r = R.classify(q)
        assert r.shape == R.EARNINGS_DATE and r.tickers == [sym], q
        assert R.T_SNAPSHOT in [p[0] for p in r.prefetch], q
    assert R.T_EDATE in [p[0] for p in R.classify("what time are nvda earninfs released").prefetch]
    # "mcap" is the market cap: one field of the snapshot
    r = R.classify("whats the mcap of crwv")
    assert r.shape == R.PRICE and r.reason == "one snapshot field" and r.tickers == ["CRWV"]
    # a symbol written in capitals keeps that route when nothing is listed under it
    assert R.classify("at 2 cents a share what is the market cap of ACCH").shape == R.PRICE
    # not a question, a member, a word, or a question after another ticker: as before
    for q in ("lmao nvda", "NVDA lol", "is AI a bubble", "IS THIS BOT BROKEN",
              "whats israel etf ticker? Like BRZU equivalent", "report him to the mods",
              "who has the better run game, bama or Georgia"):
        assert R.classify(q).shape == R.UNKNOWN, q
    assert R.classify("is NVDA gonna save us", names_member=True).shape == R.UNKNOWN


def test_a_bold_index_name_in_the_replied_to_answer_is_not_a_stock():
    """A reply under a market recap ("**S&P 500** slipped") carried the
    ticker S and was handed SentinelOne's price."""
    q = ('[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n"→ **S&P 500** slipped **-0.2%** '
         'to **7,801.77** and the **Dow** dropped."\n\n[Sam\'s message to you]\nHow about now ?')
    assert R.reply_parent_tickers(q) == []
    assert R.classify(q).prefetch in ([], None)
    q2 = q.replace("**S&P 500** slipped", "**NVDA** slipped")
    assert R.reply_parent_tickers(q2) == ["NVDA"]


def test_a_word_the_room_never_types_as_a_ticker_is_not_one_beside_earnings():
    """2026-11-21, the room's own usage (assets/room_tickers.txt). "has" is
    typed 1,570 times and never as a ticker: "name everyone that has earnings
    this evening" was answered about Hasbro (2026-11-05). "main" likewise
    ("what other main earnings we have" was read as Main Street Capital)."""
    assert R.word_in_slot("has") and R.word_in_slot("main") and R.word_in_slot("all")
    assert not R.word_in_slot("amd") and not R.word_in_slot("mu") and not R.word_in_slot("plug")
    r = R.classify("name everyone that has earnings this evening, dont forget any")
    assert r.shape == R.EARNINGS_SLATE and r.tickers == []
    for q in ("which big companies has earnings next week?", "who has earnings tonight",
              "what are the main earnings this week"):
        r = R.classify(q)
        assert r.shape == R.EARNINGS_SLATE and r.tickers == [], q
    assert "MAIN" not in R.classify("what time is and earnings and what other main earnings we have").tickers
    # a ticker the room does type keeps its slot
    for q, sym in (("when is amd earnings", "AMD"), ("mu earnings date", "MU"), ("arm earnings", "ARM")):
        assert R.classify(q).tickers == [sym], q
    # and stray words no longer ride along as tickers on other shapes
    assert R.classify("whos the most racist in the chat").tickers == []
    assert R.classify("what economic data is out this week").tickers == []


def test_a_ticker_the_room_types_as_one_needs_no_lead_in():
    """"how much has amd dropped since october 15" named no stock: "amd" is
    in the English word list. The room charts it more often than it types
    it as a word, so in a stock question it is the ticker."""
    assert R.free_ticker("amd") and R.free_ticker("mu") and R.free_ticker("spy") and R.free_ticker("meta")
    assert not R.free_ticker("now") and not R.free_ticker("be") and not R.free_ticker("app")
    assert not R.free_ticker("es")                    # two letters need far more evidence
    for q, sym in (("how much has amd dropped since october 15", "AMD"), ("how much is mu up this year", "MU")):
        r = R.classify(q)
        assert r.tickers == [sym] and [t for t, _ in r.prefetch] == [R.T_STATS], q
    for q in ("is it time to buy now", "the app is down, how is the stock", "what will be the move after earnings"):
        assert R.classify(q).tickers == [], q


def test_names_listed_before_a_ticker_are_asked_about_too():
    """2026-11-03: "give me amd,qcom,arm earnings expectations" was read as
    ARM alone, and the answer left AMD out."""
    for q in ("give me amd,qcom,arm earnings expectations", "amd, qcom and arm earnings expectations",
              "give me AMD, QCOM, ARM earnings expectations"):
        r = R.classify(q)
        assert r.shape == R.EARNINGS_DATE and r.tickers == ["AMD", "QCOM", "ARM"], q
        assert r.prefetch == [(R.T_EDATE, {"symbol": s, "several": True}) for s in ("AMD", "QCOM", "ARM")], q
    r = R.classify("when do amd and nvda report")
    assert r.tickers == ["AMD", "NVDA"] and [t for t, _ in r.prefetch] == [R.T_EDATE, R.T_EDATE]
    # a word in the list is not a symbol
    assert R.classify("play, hold or amd earnings").tickers == ["AMD"]
    # a result question keeps the one-stock path, which has the result lines
    r = R.classify("did amd beat, and nvda earnings date")
    assert R.T_SNAPSHOT in [t for t, _ in r.prefetch]


def test_an_earnings_question_is_read_as_one_whatever_its_wording():
    """Each of these took the view shape or none until 2026-11-21."""
    for q, sym in (("when are MU earnings", "MU"), ("when MP earnings", "MP"),
                   ("tell me date/time of MU earnings", "MU"), ("clanker nvda earnings time", "NVDA"),
                   ("what time are nvda earninfs released", "NVDA"), ("did nbis report", "NBIS"),
                   ("what was alabs earnings", "ALABS"),
                   # a company named in words or with one capital
                   ("when does Avgo report", "AVGO"), ("when's applovin earnings", "APP"),
                   ("what specific time does lennar report today", "LEN")):
        r = R.classify(q)
        assert r.shape == R.EARNINGS_DATE and r.tickers == [sym], q
    # not every "earn..." is a typo of earnings
    assert R._EARN_TYPO_RE.sub("earnings", "earninfs earnigns earned earnest earners") == \
        "earnings earnings earned earnest earners"
    # a long word that only starts a company's name is no ticker outside the when-slot
    assert R.classify("this morning earnings were decent").tickers == []
    assert R.classify("when does everyone report").tickers == []
    assert R.classify("when is morning earnings").tickers == []          # not Morningstar


def test_who_is_in_the_top_5_is_a_league_question_not_room_positions():
    # 2026-11-30, fantasy channel: "who is in the top 5" read "the" as a
    # ticker and got the room's open positions; the asker re-asked.
    ch = "🏈-fantasy-football-yapping-🏈"
    r = R.classify("who is in the top 5", fantasy_enabled=True, channel_name=ch)
    assert r.shape == R.FANTASY and r.prefetch == [("lookup_fantasy_league", {"topic": "table"})]
    assert R.classify("who is in the top 5").shape != R.ROOM_CROWDING
    assert R.classify("whos in nvda").shape == R.ROOM_CROWDING
    assert R.classify("who is in NVDA rn").shape == R.ROOM_CROWDING


def test_a_member_mention_is_never_a_ticker():
    # 2026-12-08: "@BK (bankerkyle)" was read as Bank of New York Mellon.
    assert R.extract_tickers("what are the odds of @BK (bankerkyle) missing the playoffs?") == []
    assert R.extract_tickers("lol @Sam (theorb_18574) what is NVDA doing") == ["NVDA"]
    assert R.extract_tickers("ask @Wizard of Alt (wizard_of_alt) about MU") == ["MU"]
    # the username in the mention is not one either (abullish_xyz gave XYZ)
    assert R.extract_tickers("how many of @abe (abullish_xyz) gambles opened in profit") == []


def test_the_league_outranks_a_stock_shape_in_the_football_channel():
    # 2026-12-07 and 12-08: PPG Industries for "what's my avg PPG", and the
    # bank's stock for a manager's playoff odds.
    for q in ("what’s my avg PPG", "what are the odds of BK missing the playoffs?",
              "what are the odds of @BK (bankerkyle) missing the playoffs?"):
        r = R.classify(q, fantasy_enabled=True, channel_name=_FC, asker_manager="Arxfic")
        assert r.shape == R.FANTASY, (q, r.shape, r.reason)
        assert not any(t in (R.T_PRICE, R.T_SNAPSHOT) for t, _ in r.prefetch), (q, r.prefetch)
    r = R.classify("what are the odds of BK missing the playoffs?", fantasy_enabled=True,
                   channel_name=_FC, asker_manager="Arxfic")
    assert (R.T_FANTASY, {"topic": "table", "member": "Arxfic"}) in r.prefetch, r.prefetch
    # A cashtag or a market word keeps the stock question a stock question,
    # and so does a price question with no league word.
    for q, shape in (("what's the price of $PPG", R.PRICE), ("whats nvda at", R.PRICE),
                     ("any news on PPG stock", R.TICKER_OPINION)):
        got = R.classify(q, fantasy_enabled=True, channel_name=_FC).shape
        assert got != R.FANTASY, (q, got)
    # Outside the football channel nothing changes.
    assert R.classify("what’s my avg PPG", fantasy_enabled=True, channel_name=_SC).shape != R.FANTASY


def test_a_members_gambles_are_the_trade_log_without_a_ticker():
    r = R.classify("statistically how many of @abe (abullish_xyz) earnings gambles has opened "
                   "up in profit within the past 6 months", names_member=True)
    assert r.shape == R.MEMBER_LEDGER, (r.shape, r.reason)


def test_a_mention_does_not_swallow_the_ticker_after_it():
    assert R.extract_tickers("@BK is long NVDA (calls)") == ["NVDA"]
    assert R.extract_tickers("@abe what about MU (earnings)?") == ["MU"]


def test_a_league_trade_in_the_football_channel_is_not_the_trade_log():
    q = "did kyle win the trade when he traded bowers"
    assert R.classify(q, fantasy_enabled=True, channel_name=_FC).shape != R.MEMBER_LEDGER
