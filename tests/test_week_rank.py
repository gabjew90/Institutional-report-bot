"""Every team's score this week, ranked by code, and a pushback that makes
the bot look again (2026-12-09, the owner's order of that day).

On 2026-12-08 "who's projected to have the lowest scoring week this week"
was answered with one team at 90.4. The asker's own team stood at 90.25 on
Sleeper, he said so, and the next answer did not look again."""
from datetime import date

from discord_bot import answer_block
from discord_bot import ask_router as R
from discord_bot import follow_up as F
from discord_bot import league_lines as L

FC = "fantasy-football"
ASKED = "who's projected to have the lowest scoring week this week"


def _side(name, points, yet=(), live=(), aliases=()):
    """One team of a game in the `matchups` payload's shape. `yet`: the
    projections of players still to play; `live`: (points so far,
    projection) of players mid-game."""
    remaining = sum(yet) + sum(max(p - s, 0.25 * p) for s, p in live)
    return {"manager": f"{name} ({name.lower()}_sleeper)", "name": name, "aliases": list(aliases),
            "points": points,
            "yet_to_play": [{"player": f"Y{i}", "projected": p} for i, p in enumerate(yet)],
            "playing_now": [{"player": f"L{i}", "points_so_far": s, "projected": p} for i, (s, p) in enumerate(live)],
            "remaining_projected": round(remaining, 1), "projected_final": round(points + remaining, 1),
            "players_left": len(yet) + len(live)}


def _payload(*sides, asker="BK", week=14):
    games = [{"matchup": i // 2 + 1, "teams": list(sides[i:i + 2])} for i in range(0, len(sides), 2)]
    return {"status": "ok", "topic": "matchups", "week": week, "matchups": games, "asker": asker}


# Sunday night: Ry is done at 90.4, BK has 78.1 with one player mid-game
# (2.0 of a projected 14.0), so the estimate puts BK above Ry.
LIVE = _payload(_side("Ry", 90.4), _side("BK", 78.1, live=[(2.0, 14.0)], aliases=["bankerkyle"]),
                _side("Abe", 101.0, yet=[11.5]), _side("Tulch", 120.25),
                _side("Cy", 95.0, yet=[9.0, 8.0]), _side("Dee", 131.0))


def test_the_question_is_a_ranking_of_the_weeks_teams():
    for q in (ASKED, "who has the most points this week", "who is projected to score the most",
              "highest score so far tonight", "lowest scoring team this week"):
        assert L.week_rank_wanted(q), q
    # the season's points are the table's, a player ranking is another question,
    # and one's own projection is not a ranking
    for q in ("who has the most points", "best projected RB this week", "whats my projection",
              "who has the most points in the NFL this week"):
        assert not L.week_rank_wanted(q), q


def test_the_plan_fetches_every_game_of_the_week():
    r = R.classify(ASKED, fantasy_enabled=True, channel_name=FC, asker_manager="BK")
    assert r.shape == R.FANTASY
    assert {"topic": "matchups", "member": "BK"} in [a for t, a in r.prefetch if t == R.T_FANTASY]
    # and when the reading picks the plan, whoever the question is about
    reading = {"v": 3, "request": True, "domain": "league", "tickers": [], "members": ["ASKER"],
               "asked": ["league_projection"], "note": ""}
    new = R.apply_league_reading(r, ASKED, reading, asker_manager="BK")
    assert [a for t, a in new.prefetch if a.get("topic") == "matchups"] == [{"topic": "matchups", "member": "BK"}]
    # a question that asks for no ranking fetches what it did before
    other = R.classify("how's my matchup", fantasy_enabled=True, channel_name=FC, asker_manager="BK")
    assert not any(a.get("topic") == "matchups" for _, a in other.prefetch)


def test_every_team_is_ranked_and_a_close_pair_is_not_called():
    lines = L.week_rank_lines(LIVE, ASKED)
    # BK's estimate (90.1) is under Ry's final (90.4): BK leads, Ry is second
    assert lines[0].startswith("→ Lowest projected score for week 14, of 6 teams: **BK** at about **90.1** "
                               "(78.1 scored, 1 playing now).")
    assert lines[1].startswith("→ Then **Ry** at about 90.4 (final) and **Cy** at about 112.0")
    assert lines[2] == ("→ **BK** and **Ry** are 0.3 apart, less than their players mid-game can still change, "
                        "so the order between them is not settled.")
    # 78.1 scored plus the 12.0 his player mid-game has not scored yet: an
    # estimate, and the line says what it is
    assert lines[-1] == ("→ These are the bot's estimates: points scored plus Sleeper's projection for what is "
                         "left. A player mid-game counts at his unscored projection, with no game clock, so "
                         "the Sleeper app's live figure for his team can be lower.")
    assert len(lines) == 4, "the asker is already in the first line: no second row for him"


def test_the_askers_row_and_a_named_team_are_always_shown():
    high = L.week_rank_lines(LIVE, "who is projected to score the most this week")
    assert high[0].startswith("→ Highest projected score for week 14, of 6 teams: **Dee** at about **131.0** (final).")
    assert "→ **BK** is 6th highest at about 90.1 (78.1 scored, 1 playing now)." in high
    # a team the pushback names gets its row too
    named = L.week_rank_lines(LIVE, "who is projected to score the most this week", "what about Ry")
    assert "→ **Ry** is 5th highest at about 90.4 (final)." in named
    assert not any(l.startswith("→ **Ry** is") for l in high)
    # by the manager's username as well as the room's name
    assert any(l.startswith("→ **BK** is") for l in
               L.week_rank_lines({**LIVE, "asker": ""}, "who is projected to score the most", "bankerkyle is lower"))


def test_a_finished_week_is_ranked_on_the_scores():
    done = _payload(_side("Ry", 90.4), _side("BK", 75.5), _side("Abe", 101.0), _side("Tulch", 120.25))
    lines = L.week_rank_lines(done, ASKED)
    assert lines == ["→ Lowest score in week 14, of 4 teams: **BK** with **75.50**.",
                     "→ Then **Ry** with 90.40 and **Abe** with 101.00."]


def test_no_projection_means_no_ranking_is_claimed():
    broken = _payload(_side("Ry", 90.4), _side("BK", 78.1, live=[(2.0, 14.0)]))
    broken["matchups"][0]["teams"][1]["projected_final"] = None
    assert L.week_rank_lines(broken, ASKED) == [
        "→ Sleeper's projections are not available right now, so week 14's projected scores cannot be ranked."]
    assert L.week_rank_lines(_payload(), ASKED) == []


def test_the_answer_block_posts_the_ranking_as_the_whole_reply():
    blk = answer_block.build("lookup_fantasy_league", LIVE, date(2026, 12, 7), question=ASKED,
                             context={"shape": "fantasy"})
    assert blk and blk["lines"][0].startswith("→ Lowest projected score for week 14") and blk.get("whole")
    # the same payload under another question is the model's to tell
    assert answer_block.build("lookup_fantasy_league", LIVE, date(2026, 12, 7), question="how did the games go",
                              context={"shape": "fantasy"}) is None


# ---- told it missed a team, the bot looks again

def _reply(own: str) -> str:
    return (f"[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n\"→ Lowest projected: Ry at 90.4\"\n\n"
            f"[asker's message to you]\n{own}")


def _turn(asked=ASKED, **more):
    return {"shape": "fantasy", "tickers": [], "asked": asked, "factual": True, **more}


def test_a_pushback_under_a_league_answer_asks_the_question_again():
    for own in ("I'm projected 90.25 right now…", "what about Ry", "you left me out", "wrong", "check again"):
        r = R.classify(_reply(own), turn=_turn(), fantasy_enabled=True, channel_name=FC, asker_manager="BK")
        assert r.shape == R.FANTASY and r.reask == ASKED, own
        assert r.follow_up == F.COMPLAINT and r.force_fact
        assert any(a.get("topic") == "matchups" for _, a in r.prefetch), own


def test_a_reaction_or_a_new_question_is_not_a_recheck():
    for own in ("lol nice", "thanks", "who do I play next week", "what about next week"):
        r = R.classify(_reply(own), turn=_turn(), fantasy_enabled=True, channel_name=FC, asker_manager="BK")
        assert not r.reask, own


def test_the_recheck_uses_the_plan_the_reading_chose():
    turn = _turn("what's my avg PPG", league_asked=["league_points"], about_asker=True)
    r = R.classify(_reply("wrong"), turn=turn, fantasy_enabled=True, channel_name=FC, asker_manager="BK")
    assert r.reask == "what's my avg PPG" and r.asked == ["league_points"] and r.about_asker
    assert any(a.get("topic") == "table" for _, a in r.prefetch)


def test_a_handed_over_question_is_the_one_stored_and_asked_again():
    meta = {"route_shape": "fantasy", "kind": "FACT", "route_reask": "", "deferred_question": ASKED,
            "league_asked": ["league_projection"], "about_asker": False}
    turn = F.record("Weigh in on this.", meta, [])
    assert turn["asked"] == ASKED and turn["league_asked"] == ["league_projection"]
    r = R.classify(_reply("I'm projected 90.25 right now…"), turn=turn, fantasy_enabled=True, channel_name=FC,
                   asker_manager="BK")
    assert r.reask == ASKED
    # a turn with no league reading stores no league fields
    assert "league_asked" not in F.record("nvda?", {"route_shape": "ticker_opinion", "kind": "FACT"}, [])


def test_a_stock_answer_is_untouched_by_the_league_rule():
    turn = {"shape": "ticker_opinion", "tickers": ["AAPL"], "asked": "what does apple do", "factual": True}
    r = R.classify(_reply("what about Ry"), turn=turn)
    assert not r.reask
