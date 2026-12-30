"""Which messages ask for a chart (discord_bot/chart_request.py, 2026-12-30).
Wording from Gabriel's review and from the ask logs; member text is reworded."""
import pytest

from discord_bot import ask_router as R, bot as B, chart_request as C

ASKED = [
    "Give me a chart", "Show me a chart", "Make this same chart", "Chart MU", "Put that on a graph",
    "show me chart to show correlation", "give me the chart", "Chart it linear", "graph the leaderboard",
    "show me a visual", "make an interesting graph on companies that reported earnings this week",
    "how much is rent these days?  show me a chart over the past ten years", "MU chart", "$nvda 1 year chart?",
    "plot SPY vs QQQ ytd", "can you graph it", "someone chart this", "where's the chart",
    "turn that into a chart", "can u make a bar graph of who talks the most", "graph of messages by month",
    "I need a chart showing CPI", "chart please", "let me see a chart of that",
]
NOT_ASKED = [
    "tell me how this chart looks", "based on this chart where you think it's going", "nice chart",
    "how does the chart moon comment work?", "can you technically analyze this 30 second chart",
    "what was the plot in this movie?", "explain it simpler, why did the charts move so much for Google",
    "off the charts", "he topped the charts", "I like that chart", "the charts look bad", "fc amd",
    "technical analysis on the NVDA chart", "ngl that chart is ass", "I plotted my revenge", "",
]


@pytest.mark.parametrize("q", ASKED)
def test_a_chart_is_asked_for(q):
    assert C.wanted(q)


@pytest.mark.parametrize("q,yes", [
    ("I got wrecked with candles", False), ("I don't have a chart for that", False), ("have you seen the chart", False),
    ("get off the charts bro", False), ("your stupidity is off the charts", False), ("can I have a chart of MU", True),
    ("NVDA this year with candles", True), ("can we get a chart of NVDA this year", True), ("don't see a chart, chart MU", True),
    ("compare NVDA and AMD with a chart", True), ("back that up with a chart", True), ("i'd like to have a chart of MU", True),
    ("lets have a graph of slurs", True)])
def test_a_remark_about_a_chart_is_no_order(q, yes):
    assert C.wanted(q) is yes


@pytest.mark.parametrize("q", NOT_ASKED)
def test_no_chart_is_asked_for(q):
    assert not C.wanted(q)


@pytest.mark.parametrize("q,yes", [
    ("Do it from January to December", True), ("for all of 2026", True),
    ("now correlate that with the S&P 500", True), ("can you do this for the word lunch", True),
    ("what about bigger", False), ("make it log", True), ("Add NVDA", True), ("last year only", True),
    ("Wow we're getting less racist in here?", False), ("lol", False), ("this is wrong", False),
    ("why did it spike in october", False), ("nice chart", False),
    ("what about 2025", True), ("now do BK's", True), ("as a pie", True), ("without the bots", True),
    ("same thing but last year", True), ("extend it to 2024", True), ("zoom in on October", True),
    ("lol only BK would do that", False), ("how about you shut up", False), ("add me on discord", False),
    ("since last month I've been up 40%", False), ("without a doubt", False), ("nice bars bro", False),
    ("what about AMD earnings", False), ("for the love of god", False), ("make me a sandwich", False),
    ("the last one was better", False), ("go LFG", False),
    ("vs nvda", True), ("vs the S&P 500", True), ("what about the word lunch", True), ("I want it by week", True),
    ("can I get it weekly", True), ("against the Nasdaq", True), ("with Bitcoin", True),
    ("put 500 on NVDA in january", False), ("make sure you sell in january", False), ("start buying in march", False),
    ("give it to BK", False), ("show it to HR", False), ("last year was better", False), ("how about now?", False),
    ("nice bars", False), ("lol bars", False), ("I do it for the money", False), ("do it for the culture bro", False),
    ("now do a backflip", False), ("how about never", False), ("do it for the word lunch", True), ("in candles", True),
    ("how about since 2020", True), ("log scale", True)])
def test_a_reply_that_changes_the_chart(q, yes):
    assert C.changes(q) is yes


def test_a_chart_turn_can_fetch_everything_and_posts_no_rundown():
    """2026-12-30 00:17: a chart asked under a room count had no price tool."""
    r = R.chart_route(R.classify("Chart MU"))
    assert r.shape == R.CHART and r.tickers == ["MU"] and not r.prefetch
    assert {R.T_DRAW, R.T_QUERY, R.T_HISTORY, R.T_CHAT} <= r.allowed_tools() and r.google_allowed()
    for q in ("what do you think of MU", "how are you", "price of MU"):
        assert R.T_DRAW not in R.classify(q).allowed_tools()


def test_an_analysis_may_draw_and_keeps_its_shape():
    r = R.classify("what do you think of MU")
    r.chart = "analysis"
    assert R.T_DRAW in r.allowed_tools() and r.shape != R.CHART


def test_a_quoted_message_does_not_ask_for_analysis():
    """110 of 218 logged analysis turns came from a word in the quoted text."""
    quoted = "[MESSAGE BEING REPLIED TO — from newsbot]\nRevenue up 12% compared to a year ago\n\n[dana's message to you]\n"
    assert not B._is_analysis_request(quoted + "lol")
    assert B._is_analysis_request(quoted + "compare that with NVDA")


@pytest.mark.parametrize("q,yes", [
    ("how many times has abe said show me the chart this week", False),
    ("how many messages with charts has BK sent today", False),
    ("how many times has abe said moon, chart it", True), ("how often do we say moon as a bar chart", True),
    ("chart how many times abe said moon", True), ("graph BK's win rate", True)])
def test_a_count_of_chart_talk_stays_a_count(q, yes):
    assert C.over_text(q) is yes
