"""The league plan chosen by the structured reading (2026-12-08, the first
domain where the reading of a question decides its data plan).

In the football channel the patterns picked the league topic from the
asker's wording. Over the 146 logged questions asked there, "how many
points do i have", "what's my score" and "who has Parker Washington"
matched no topic, "where does my team rank" went to projections on the word
"rank", and "what's my avg PPG" was once answered about PPG Industries. The
reading names the fact asked for, code maps the fact to a plan
(ask_router.apply_league_reading) and to the lines it posts
(league_lines.block_lines)."""
import inspect

from discord_bot import answer_block
from discord_bot import ask_router as R
from discord_bot import league_lines as L
from tests.test_league_table import _build, _team

_FC = "fantasy-football"


def _reading(*asked, request=True, domain="league", members=("ASKER",)):
    return {"v": 3, "request": request, "domain": domain, "tickers": [],
            "members": list(members), "asked": list(asked), "note": ""}


def _plan(r):
    return [(a.get("topic"), bool(a.get("players"))) for t, a in r.prefetch if t == R.T_FANTASY]


def _route(q, reading, manager="BK"):
    old = R.classify(q, fantasy_enabled=True, channel_name=_FC, asker_manager=manager)
    return old, R.apply_league_reading(old, q, reading, asker_manager=manager)


def test_the_reading_is_waited_for_only_in_the_football_channel():
    unknown = R.Route(shape=R.UNKNOWN)
    assert R.league_reading_wanted(unknown, fantasy_enabled=True, channel_name=_FC)
    assert R.league_reading_wanted(R.Route(shape=R.FANTASY), fantasy_enabled=True, channel_name=_FC)
    assert not R.league_reading_wanted(unknown, fantasy_enabled=True, channel_name="general")
    assert not R.league_reading_wanted(unknown, fantasy_enabled=False, channel_name=_FC)
    # a shape the patterns recognised there keeps its route
    assert not R.league_reading_wanted(R.Route(shape=R.PRICE), fantasy_enabled=True, channel_name=_FC)
    assert not R.league_reading_wanted(R.Route(shape=R.UNKNOWN, reask="what was asked"),
                                       fantasy_enabled=True, channel_name=_FC)


def test_a_points_question_gets_the_table_with_the_asker():
    for q in ("how many points do i have", "what's my avg PPG"):
        old, new = _route(q, _reading("league_points"))
        assert new is not old and new.shape == R.FANTASY, q
        assert new.prefetch == [(R.T_FANTASY, {"topic": "situation", "member": "BK"}),
                                (R.T_FANTASY, {"topic": "table", "member": "BK"})], (q, new.prefetch)
        assert new.asked == ["league_points"] and new.about_asker
        assert new.reason.startswith("reading: league_points")


def test_a_rank_question_is_the_table_and_not_projections():
    old, new = _route("where does my team rank", _reading("league_standings", "room_rank"))
    assert ("table", False) in _plan(new) and ("projections", False) not in _plan(new)
    assert new.asked == ["league_standings"]


def test_who_has_a_player_fetches_the_named_players():
    old, new = _route("who has Parker Washington", _reading("league_roster", members=()))
    assert old.shape == R.UNKNOWN
    assert ("projections", True) in _plan(new)
    assert not new.about_asker


def test_another_managers_game_gets_every_game_of_the_week():
    _, new = _route("is this finally the week that Jamal will lose", _reading("league_matchup", members=("Jamal",)))
    assert ("matchups", False) in _plan(new)
    _, mine = _route("how's my matchup looking", _reading("league_matchup"))
    assert ("matchups", False) not in _plan(mine) and ("table", False) in _plan(mine)


def test_the_patterns_route_stands_when_the_reading_names_no_league_fact():
    q = "is AJ brown ok? Give me some probability scenarios on when he might return"
    for reading in (None, _reading("nfl", "league_playoffs"), _reading("league_points", request=False),
                    _reading("league_points", domain="stock"), _reading("sports"), _reading("none")):
        old, new = _route(q, reading)
        assert new is old, reading


def test_a_whole_reply_plan_needs_the_wording_too():
    """The roster ranking and the trade measure are posted as the whole
    reply. The reading called both of these roster strength."""
    for q in ("how knowledgeable are you at fantasy football?", "rate my team in a half PPR league"):
        _, new = _route(q, _reading("league_strength"))
        assert ("strength", False) not in _plan(new), q
        assert _plan(new) == [("situation", False)], (q, _plan(new))
    _, new = _route("who has the best roster in the league", _reading("league_strength", members=()))
    assert _plan(new) == [("strength", False)]
    _, new = _route("should I trade bowers for Derrick Henry", _reading("league_trade"))
    assert _plan(new) == [("trade", True)]
    _, new = _route("rate this parlay", _reading("league_trade"))
    assert ("trade", True) not in _plan(new)


def test_a_handed_over_turn_keeps_its_author_and_drops_the_inherited_stock():
    old = R.Route(shape=R.UNKNOWN, deferred_author="Abe", follow_up="reaction", follow_symbol="PPG",
                  flags=(False, True), prefetch=[(R.T_PRICE, {"symbols": ["PPG"]})])
    new = R.apply_league_reading(old, "what's my score", _reading("league_matchup"), asker_manager="BK")
    assert (new.deferred_author, new.flags) == ("Abe", (False, True))
    assert (new.follow_up, new.follow_symbol, new.tickers) == ("", "", [])
    assert all(t == R.T_FANTASY for t, _ in new.prefetch)


# ---- the table's new fields --------------------------------------------------

def test_the_table_carries_each_teams_last_high_and_low_game():
    t = _build()
    bk = _team(t, "BK")
    assert bk["last_game"] == {"week": 3, "opponent": "Tulch", "points": 140.25, "opponent_points": 99.0}
    assert bk["high_game"]["week"] == 3 and bk["low_game"] == {
        "week": 2, "opponent": "Ry", "points": 110.0, "opponent_points": 130.75}
    assert (bk["points_per_game"], bk["points_per_game_rank"]) == (123.6, 1)
    assert t["week_in_progress"] is None
    # week 4 has scores and Sleeper has not closed it: in progress, not counted
    from report import league_table as T
    from tests.test_league_table import NAMES, WEEKS, _week
    live = {**WEEKS, 4: _week((1, 55.0, 2, 0.0), (3, 0.0, 4, 12.5))}
    t2 = T.build(live, NAMES, playoff_start=6, spots=2, season="2026", final_week=3)
    assert (t2["through_week"], t2["week_in_progress"]) == (3, 4)
    assert _team(t2, "BK")["last_game"]["week"] == 3


# ---- the posted lines ---------------------------------------------------------

def _result(asker="Abe", **kw):
    table = _build(**kw)
    table["asker"] = asker
    for t in table["teams"]:
        t["aliases"] = []
    return {"status": "ok", "topic": "table", "table": table}


def test_a_teams_points_are_its_total_rank_average_high_and_low():
    assert L.block_lines(_result(), "what's my avg PPG", asked=["league_points"], about_asker=True) == [
        "→ **Abe** has **306.8** points through week 3, 3rd of 4. That is **102.2** a game.",
        "→ High **105.50** in week 2 against Tulch, low **100.25** in week 1 against BK."]
    # a team the words name, with nobody's "my"
    lines = L.block_lines(_result(), "What was Tulch highest total this year?", asked=["league_points"])
    assert lines[0].startswith("→ **Tulch** has **274.5** points") and "High **99.00** in week 3" in lines[1]


def test_points_with_no_team_picked_out_is_every_team_by_points():
    lines = L.block_lines(_result(asker=""), "who has the most points", asked=["league_points"])
    assert lines == ["→ Points for through week 3:",
                     "→ 1. **BK** **370.8** (123.6 a game)", "→ 2. **Ry** **321.8** (107.2 a game)",
                     "→ 3. **Abe** **306.8** (102.2 a game)", "→ 4. **Tulch** **274.5** (91.5 a game)"]


def test_a_rank_question_leads_with_the_askers_row():
    lines = L.block_lines(_result(), "where does my team rank", asked=["league_standings"], about_asker=True)
    assert lines[0] == "→ **Abe** is 3rd of 4 at 1-1-1 through week 3, with **306.8** points for (3rd)."
    assert lines[1].startswith("→ Standings through week 3") and len(lines) == 6
    # the wording path gets the same row when the words say "my"
    assert L.block_lines(_result(), "where am i in the standings, my team")[0] == lines[0]
    # and no extra row when the question is about nobody
    assert L.block_lines(_result(), "league standings")[0].startswith("→ Standings through week 3")


def test_the_last_result_is_posted_when_no_week_is_in_progress():
    want = ["→ Week 3, the last week scored: **Abe** **101.00**, **Ry** **101.00**. A tie."]
    for q in ("whats the score of my match", "How did my team do  last"):
        assert L.block_lines(_result(), q, asked=["league_matchup"], about_asker=True) == want, q
    lines = L.block_lines(_result(asker="BK"), "how did I do", asked=["league_matchup"], about_asker=True)
    assert lines == ["→ Week 3, the last week scored: **BK** **140.25**, **Tulch** **99.00**. BK won by 41.25."]
    # nobody picked out, or the words are about the week ahead: no line
    assert L.block_lines(_result(asker=""), "what are the scores", asked=["league_matchup"]) == []
    assert L.block_lines(_result(), "how am I looking this week", asked=["league_matchup"], about_asker=True) == []


def test_a_week_in_progress_is_left_to_the_live_payload():
    res = _result()
    res["table"]["week_in_progress"] = 4
    assert L.block_lines(res, "whats my score", asked=["league_matchup"], about_asker=True) == []
    # unless the words say last week
    assert L.block_lines(res, "how did my team do last week", asked=["league_matchup"], about_asker=True)
    pts = L.block_lines(res, "how many points do i have", asked=["league_points"], about_asker=True)
    assert pts[-1] == "→ Week 4 is in progress and is not counted."


def test_in_the_playoffs_the_last_regular_game_is_not_posted_as_the_last_game():
    res = _result()
    res["table"]["current_week"] = 6          # the regular season of this league ends with week 5
    assert L.block_lines(res, "whats my score", asked=["league_matchup"], about_asker=True) == []
    assert L.block_lines(res, "how did my team do last week", asked=["league_matchup"], about_asker=True) == []
    res["table"]["current_week"] = 4
    assert L.block_lines(res, "whats my score", asked=["league_matchup"], about_asker=True)


def test_a_fact_with_no_view_posts_nothing_and_the_wording_is_not_consulted():
    assert L.block_lines(_result(), "league standings", asked=["league_lineup"]) == []


def test_the_answer_block_passes_the_reading_to_the_lines():
    from datetime import date
    blk = answer_block.build("lookup_fantasy_league", _result(), date(2026, 12, 8),
                             question="what's my avg PPG",
                             context={"shape": R.FANTASY, "asked": ["league_points"], "about_asker": True})
    assert blk and blk["lines"][0].startswith("→ **Abe** has **306.8** points")
    # no reading: the wording decides, as before
    assert answer_block.build("lookup_fantasy_league", _result(), date(2026, 12, 8),
                              question="what's my avg PPG", context={"shape": R.FANTASY}) is None


def test_phase_0_waits_for_the_reading_and_the_route_reaches_the_lines():
    from discord_bot import bot
    src = inspect.getsource(bot)
    assert "_ask_router.league_reading_wanted(" in src
    assert "asyncio.wait_for(asyncio.shield(_rq_shadow), 2.5)" in src
    assert "_ask_router.apply_league_reading(" in src
    assert '"asked": _ask_route.asked, "about_asker": _ask_route.about_asker' in src
    # the league step runs before the older reader, which then sees a placed route
    assert src.index("_ask_router.apply_league_reading(") < src.index("_ask_router.apply_reading(")
