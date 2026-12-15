"""The fantasy league's table as posted lines (2026-11-19, audit run 12
design 3).

`report/league_table.py` computes the table from Sleeper's weekly scores.
This module renders the view a question asks for, and the lines are posted
as written (discord_bot/answer_block.py): the model writes only the
opening. Before it, every league-table question was assembled by the model
from raw payloads, and in one evening it invented the week-6 standings,
answered "top 6 at the end of week 6" with that week's game winners,
answered "toughest schedule over the next 5 weeks" with points against
over the past nine, and told a manager he had the fewest points when he
had the second fewest.

Views, from the asker's words:

- standings (the default): seed, record, points for with its rank, points
  against. "top 6" keeps six rows. A past week ("through week 6") is the
  table as it stood then, with no odds and no schedule.
- schedule: each team's remaining regular-season opponents and what those
  opponents average a week, hardest first. "next 5 weeks" narrows it.
- playoffs: each team's chance of a playoff spot and its expected final
  wins. The odds are the bot's own estimate and the header says so.

A question with none of these words gets no lines: the payload is still
shown to the model, and nothing is posted for it.

Since 2026-12-08 the view comes from the fact the structured reading says
is asked (`asked`, discord_bot/ask_router.py :: apply_league_reading) when
that reading chose the turn's data plan, and from the wording only when the
patterns placed the question. Two views exist only by fact:

- points: a team's season total with its rank, its average a game, its
  highest and lowest week. With no team picked out, every team by points.
  "what's my avg PPG" had been answered about PPG Industries, and "leads
  the league in total points" was said of a team that did not.
- result: the last game counted for the team asked about, both scores and
  the margin. Posted when no week is in progress or the words say "last
  week". A week in progress is the model's to word from the live payload.

Standings, and both views above, lead with the row of the team the
question is about: the asker's own (the reading's ASKER, or "my" in the
words) and any team the words name.

- path (2026-12-13, audit run 17 F1 and F2): one team's way to first place
  and to a playoff spot. "How can I make sure I win this league" was
  answered "you hold fragile margins of 67.84 points over [one manager] and
  1.16 over [another]", which were another team's margins: the model had
  worked them from the table. "Will I get to first place" got all twelve
  teams ranked by this week's opponent, and the room read rank 12 as last
  place. When the asker's words name the playoffs, first place or the
  title and pick out one team, code posts that team's row, whether first
  place can still be reached on record, whether a playoff spot is
  clinched, lost or open (with the bot's own estimate), the teams whose
  final record can match or cross its own with each one's points-for gap,
  and the games it has left. The schedule view, asked about one team,
  posts that team's row and not the league's.

A fourth view has its own payload (`strength`, report/roster_strength.py,
2026-11-26): how good each roster is. "Who has the best team if everyone is
healthy" was answered with the three highest season point totals, because
no payload measured a roster. `strength_lines` posts the answer first (who,
by how much), then the teams with what makes each one strong or thin.
"""
from __future__ import annotations

import re

_SCHEDULE_RE = re.compile(
    r"\b(?:schedules?|strength\s+of\s+schedule|sos|remaining\s+(?:games|opponents|matchups)"
    r"|(?:hardest|toughest|easiest|softest|roughest)\s+(?:road|path|slate|run|stretch|remaining))\b", re.I)
# "odds" and "chances" alone are not here: "what are the odds I win this
# week" is about one game.
_PLAYOFF_RE = re.compile(
    r"\b(?:playoffs?|post\s?season|clinch\w*|eliminat\w*|in\s+the\s+hunt|bubble"
    r"|win\s+(?:(?:the|this|our|my)\s+)?(?:league|championship|title|it\s+all|chip|ship))\b", re.I)
# The asker's words name the playoffs, first place or the title: with one
# team picked out, the question is that team's path (`_path`).
_REACH_RE = re.compile(
    r"\b(?:playoffs?|post\s?season|clinch\w*|eliminat\w*|in\s+the\s+hunt|bubble"
    r"|(?:first|1st|top)\s+(?:place|seed|spot)|(?:number\s+one|no\.?\s*1|#\s?1)\s+seed"
    r"|win\s+(?:(?:the|this|our|my)\s+)?(?:league|championship|title|it\s+all|chip|ship|whole\s+thing))\b",
    re.I)
_SELF_RE = re.compile(r"\b(?:i|i'?m|me|my|mine|we|us|our|ours)\b", re.I)
_EVERY_RE = re.compile(
    r"\b(?:every(?:one|body)?(?:'s)?|all\s+(?:the\s+|12\s+|twelve\s+)?teams|each\s+team|whole\s+league"
    r"|league[\s-]*wide|who(?:'s|s\b|\s+(?:is|has|are|will|wins?|makes?|gets?|clinch\w*)))\b", re.I)
# a lineup or roster move asked about: the players are the answer, not the table
_MOVE_RE = re.compile(
    r"\b(?:start|sit|bench|flex|lineup|swap|pick\s*up|add|drop|trade|waivers?|stream)\b", re.I)
RACE_ROWS = 6
# "top 5 rbs" is about players: a count needs a word that says teams.
_STANDINGS_RE = re.compile(
    r"\b(?:standings?|records?|seeds?|seeding|first\s+place|last\s+place"
    r"|(?:top|bottom)\s+\d{1,2}\s+(?:teams?|seeds?|spots?|managers?|at|after|through|thru|as\s+of"
    r"|in\s+(?:the\s+)?(?:league|standings))"
    r"|who(?:'s|s|\s+is)\s+(?:winning|leading|in\s+first|in\s+last)\s+(?:the\s+)?league"
    r"|how(?:'s|s|\s+is)\s+(?:the|our)\s+league(?:\s+looking)?)\b", re.I)
# Season totals, unless the question is about one week's scoring.
_POINTS_RE = re.compile(r"\b(?:points?\s+(?:for|against)|(?:most|fewest|least)\s+points)\b", re.I)
_ONE_WEEK_RE = re.compile(r"\b(?:this|last)\s+week\b|\btonight\b|\btoday\b|\byesterday\b", re.I)
# The NFL's own standings, schedule and playoffs are not this league's.
_NOT_LEAGUE_RE = re.compile(r"\bnfl\b|\bsuper\s*bowl\b|\bafc\b|\bnfc\b|\bwild\s*card\b", re.I)
_TOP_RE = re.compile(r"\btop\s+(\d{1,2})\b", re.I)
_NEXT_RE = re.compile(r"\bnext\s+(\d{1,2}|two|three|four|five|six)\s+(?:weeks?|games?|matchups?)\b", re.I)
_WORD_N = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


def view(question: str) -> str | None:
    """'schedule' | 'playoffs' | 'standings' | None for the asker's words."""
    q = question or ""
    if _NOT_LEAGUE_RE.search(q):
        return None
    if _SCHEDULE_RE.search(q):
        return "schedule"
    if _PLAYOFF_RE.search(q):
        return "playoffs"
    if _STANDINGS_RE.search(q) or (_POINTS_RE.search(q) and not _ONE_WEEK_RE.search(q)):
        return "standings"
    return None


def _record(t: dict) -> str:
    return f"{t['wins']}-{t['losses']}" + (f"-{t['ties']}" if t.get("ties") else "")


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _standings(table: dict, question: str) -> list[str]:
    teams = table["teams"]
    top = _TOP_RE.search(question or "")
    keep = min(len(teams), int(top.group(1))) if top else len(teams)
    spots = int(table.get("playoff_spots") or 0)
    head = (f"→ Standings through week {table['through_week']} of {table['regular_season_weeks']}"
            + (f". Top {spots} make the playoffs." if spots else "."))
    lines = [head]
    for t in teams[:keep]:
        lines.append(f"→ {t['seed']}. **{t['manager']}** {_record(t)}, **{t['points_for']:,.1f}** points for "
                     f"({_ordinal(t['points_for_rank'])}), {t['points_against']:,.1f} against")
    return lines


def _schedule(table: dict, question: str, focus: list[dict] | None = None) -> list[str]:
    if not table.get("is_current"):
        return []
    m = _NEXT_RE.search(question or "")
    n = None
    if m:
        n = _WORD_N.get(m.group(1).lower()) or int(m.group(1))
    ppg = {t["manager"]: float(t.get("points_per_game") or 0.0) for t in table["teams"]}
    rows = []
    for t in table["teams"]:
        games = (t.get("remaining") or [])[:n] if n else (t.get("remaining") or [])
        if not games:
            continue
        avg = sum(ppg.get(g["opponent"], 0.0) for g in games) / len(games)
        rows.append((avg, t, games))
    if not rows:
        return []
    rows.sort(key=lambda r: -r[0])
    weeks = sorted({g["week"] for _, _, games in rows for g in games})
    span = f"week {weeks[0]}" if len(weeks) == 1 else f"weeks {weeks[0]} to {weeks[-1]}"
    picked = {t["manager"] for t in focus or []}
    if picked and not _EVERY_RE.search(question or ""):
        # asked about one team: that team's row, and where it ranks
        lines = []
        for i, (avg, t, games) in enumerate(rows, 1):
            if t["manager"] in picked:
                opp = ", ".join(g["opponent"] for g in games)
                rank = ("the hardest" if i == 1 else "the easiest" if i == len(rows)
                        else f"the {_ordinal(i)} hardest")
                lines.append(f"→ **{t['manager']}** ({_record(t)}) has {span} left: {opp}. Those opponents "
                             f"have averaged **{avg:,.1f}** a week through week {table['through_week']}, "
                             f"{rank} of {len(rows)} remaining schedules.")
        if lines:
            return lines
    lines = [f"→ Remaining schedule, {span}, hardest first. This ranks each team's opponents, not the "
             f"standings. The figure is what the opponents have averaged a week through week "
             f"{table['through_week']}."]
    for i, (avg, t, games) in enumerate(rows, 1):
        opp = ", ".join(g["opponent"] for g in games)
        lines.append(f"→ {i}. **{t['manager']}** ({_record(t)}): opponents average **{avg:,.1f}** ({opp})")
    return lines


def _playoffs(table: dict, question: str) -> list[str]:
    teams = [t for t in table["teams"] if t.get("playoff_odds") is not None]
    if not table.get("is_current") or not teams:
        return []
    left = int(table.get("weeks_left") or 0)
    spots = int(table.get("playoff_spots") or 0)
    if not left:
        lines = [f"→ The regular season is over. Top {spots} by record, then points for:"]
        for t in table["teams"][:spots]:
            lines.append(f"→ {t['seed']}. **{t['manager']}** {_record(t)}, {t['points_for']:,.1f} points for")
        return lines
    lines = [f"→ Playoff odds through week {table['through_week']}, {left} "
             f"{'week' if left == 1 else 'weeks'} left, top {spots} make it. This is my own estimate: "
             "10,000 simulated finishes, each team scoring around its average so far."]
    for t in sorted(teams, key=lambda t: (-t["playoff_odds"], t["seed"])):
        # 100% and 0% only where the records alone decide it, as in the
        # one-team view: "BK 100%" and "Tulch 0%" were posted with a week
        # to play and nothing settled (2026-12-14, audit run 18 F1)
        shown = _odds(t["playoff_odds"], settled=_settled(t, table["teams"], spots, left))
        lines.append(f"→ **{t['manager']}** ({_record(t)}, seed {t['seed']}): **{shown}**, "
                     f"about {t['expected_wins']:.1f} wins expected")
    if table.get("week_in_progress"):
        lines.append(f"→ Week {table['week_in_progress']} is in progress and is not counted.")
    return lines


def _settled(t: dict, teams: list[dict], spots: int, left: int) -> bool:
    """Whether the records alone decide a team's playoff spot, by the rule
    `_path` states: clinched when too few teams can match its record if it
    loses out, lost when enough are already past the most it can reach."""
    can_match, past = _rivals(t, teams, left)
    return len(can_match) <= spots - 1 or len(past) >= spots


def _rivals(t: dict, teams: list[dict], left: int) -> tuple[list[dict], list[dict]]:
    """The other teams that can still match a team's record if it loses
    out, and those already past the most it can reach. One count for the
    one-team view and the league's odds."""
    others = [u for u in teams if u is not t]
    low, high = _eff(t), _eff(t) + left
    return ([u for u in others if _eff(u) + left >= low], [u for u in others if _eff(u) > high])


def _eff(t: dict) -> float:
    """Wins as the table seeds them: a tie is half a win."""
    return t["wins"] + 0.5 * (t.get("ties") or 0)


def _best(t: dict, left: int) -> str:
    """The record a team finishes with if it wins every game it has left."""
    return f"{t['wins'] + left}-{t['losses']}" + (f"-{t['ties']}" if t.get("ties") else "")


def _odds(p: float, settled: bool = True) -> str:
    """`settled` False: the record alone does not decide it, so every
    simulated finish going one way is still not a certainty."""
    pct = p * 100
    if not settled:
        pct = min(max(pct, 0.5), 99.5)
    return "over 99%" if 99 < pct < 100 else "under 1%" if 0 < pct < 1 else f"{pct:.0f}%"


def _path(table: dict, focus: list[dict]) -> list[str]:
    """One team's way to first place and to a playoff spot, from the table.

    What is certain is said as certain and is conservative: a spot is
    clinched only when too few teams can even match the team's record if it
    loses out, and lost only when enough teams are already past the record
    it reaches by winning out. Everything between is open, with the
    simulation's estimate. A tie on record goes to points for, so each
    team in the race is listed with its gap."""
    if not table.get("is_current") or not focus:
        return []
    teams = table["teams"]
    n, spots = len(teams), int(table.get("playoff_spots") or 0)
    left, wk = int(table.get("weeks_left") or 0), table["through_week"]
    by = {u["manager"]: u for u in teams}
    lines: list[str] = []
    for t in focus[:2]:
        me = t["manager"]
        row = _team_row(t, table)
        if not left:
            lines.append(row + (f" The regular season is over and the top {spots} make the playoffs: "
                                f"**{me}** finished {'inside' if t['seed'] <= spots else 'outside'} them."
                                if spots else ""))
            continue
        lines.append(row + (f" Top {spots} make the playoffs and {left} {'week is' if left == 1 else 'weeks are'} left."
                            if spots else ""))
        others = [u for u in teams if u is not t]
        low, high = _eff(t), _eff(t) + left
        # first place
        gone = [u for u in others if _eff(u) > high]
        if t["seed"] == 1:
            nxt = others[0] if others else None
            if nxt is None or _eff(nxt) + left < low:
                lines.append(f"→ **{me}** has first place locked up"
                             + (f": **{nxt['manager']}** can finish at most {_best(nxt, left)}." if nxt else "."))
            else:
                gap = round(t["points_for"] - nxt["points_for"], 2)
                lines.append(f"→ **{me}** holds first place. **{nxt['manager']}** is {_record(nxt)} and "
                             f"{abs(gap):,.2f} points for {'behind' if gap >= 0 else 'ahead'}, the tiebreak.")
        elif gone:
            names = _and([f"**{u['manager']}** ({_record(u)})" for u in gone[:3]])
            lines.append(f"→ First place is out of reach: {names} cannot be caught, because **{me}** can "
                         f"finish at most {_best(t, left)}.")
        else:
            top = teams[0]
            gap = round(top["points_for"] - t["points_for"], 2)
            ahead = sum(1 for u in others if u["seed"] < t["seed"])
            lines.append(f"→ First place is still open on record: **{me}** can finish {_best(t, left)} and "
                         f"**{top['manager']}** is {_record(top)}"
                         + (f", with {ahead - 1} more {'team' if ahead == 2 else 'teams'} in between" if ahead > 1 else "")
                         + f". A tie on record goes to points for, where **{me}** "
                         f"{'trails' if gap > 0 else 'leads'} **{top['manager']}** by **{abs(gap):,.2f}**.")
        # a playoff spot
        if spots and spots < n:
            can_match, past = _rivals(t, teams, left)
            if len(can_match) <= spots - 1:
                lines.append(f"→ **{me}** has clinched a playoff spot: only {len(can_match)} other "
                             f"{'team' if len(can_match) == 1 else 'teams'} can match its record even if it loses out.")
            elif len(past) >= spots:
                lines.append(f"→ **{me}** is eliminated: {len(past)} teams are already past {_best(t, left)}, "
                             "the most it can finish with.")
            else:
                odds = t.get("playoff_odds")
                lines.append("→ A playoff spot is not settled"
                             + (f". My own estimate is **{_odds(odds, settled=False)}**: 10,000 simulated finishes, each team "
                                "scoring around its average so far." if odds is not None else "."))
                race = [u for u in others if _eff(u) <= high and _eff(u) + left >= low]
                if race:
                    parts = []
                    for u in race[:RACE_ROWS]:
                        d = round(u["points_for"] - t["points_for"], 2)
                        parts.append(f"**{u['manager']}** {_record(u)}, {abs(d):,.2f} "
                                     f"{'ahead' if d > 0 else 'behind'}")
                    more = f" · and {len(race) - RACE_ROWS} more" if len(race) > RACE_ROWS else ""
                    lines.append(f"→ Teams whose final record can match or cross **{me}**'s, and how far each "
                                 f"is ahead of or behind **{me}** on points for (the tiebreak): "
                                 + " · ".join(parts) + more + ".")
        games = (t.get("remaining") or [])[:3]
        if games:
            parts = []
            for g in games:
                o = by.get(g["opponent"])
                parts.append(f"week {g['week']} against **{g['opponent']}**"
                             + (f" ({_record(o)}, **{o['points_per_game']:,.1f}** a game)" if o else ""))
            lines.append("→ Left to play: " + ", then ".join(parts) + ".")
    if lines and left and table.get("week_in_progress"):
        lines.append(f"→ Week {table['week_in_progress']} is in progress and is not counted.")
    return lines


def reach(question: str) -> bool:
    """The words name the playoffs, first place or the title."""
    return bool(_REACH_RE.search(question or ""))


def _path_focus(table: dict, question: str, focus: list[dict], which: str | None) -> list[dict]:
    """The team or two whose path the question asks for, [] when it asks
    for the league's (every team's odds, the standings) or for a lineup."""
    q = question or ""
    if which not in ("playoffs", "standings", "schedule", None) or _EVERY_RE.search(q):
        return []
    if which != "playoffs" and not reach(q):
        return []
    if which is None and _MOVE_RE.search(q):
        return []
    if focus:
        return focus
    asker = table.get("asker") or ""
    return [t for t in table["teams"] if asker and t["manager"] == asker and _SELF_RE.search(q)]


# asked fact -> view, when the structured reading chose the plan
FACT_VIEW = {"league_standings": "standings", "league_points": "points",
             "league_playoffs": "playoffs", "league_schedule": "schedule",
             "league_matchup": "result"}
_LAST_RE = re.compile(r"\blast\s+(?:week|game|matchup|time)\b|\blast\s*[?.!]*$", re.I)
_THIS_WEEK_RE = re.compile(r"\b(?:this|next)\s+week\b|\btonight\b|\btoday\b|\btomorrow\b"
                           r"|\b(?:sunday|monday|thursday|saturday)\b", re.I)


def _focus(table: dict, question: str, about_asker: bool = False) -> list[dict]:
    """The teams the question is about, in table order: the asker's own
    when the reading or the words say so, and any team the words name."""
    asker = table.get("asker") or ""
    mine = bool(asker) and (about_asker or bool(_MINE_RE.search(question or "")))
    return [t for t in table["teams"]
            if (mine and t["manager"] == asker) or _named(t, question)]


def _team_row(t: dict, table: dict) -> str:
    n = len(table["teams"])
    return (f"→ **{t['manager']}** is {_ordinal(t['seed'])} of {n} at {_record(t)} through week "
            f"{table['through_week']}, with **{t['points_for']:,.1f}** points for "
            f"({_ordinal(t['points_for_rank'])}).")


def _points(table: dict, question: str, focus: list[dict]) -> list[str]:
    n = len(table["teams"])
    wk = table["through_week"]
    lines: list[str] = []
    for t in focus:
        lines.append(f"→ **{t['manager']}** has **{t['points_for']:,.1f}** points through week {wk}, "
                     f"{_ordinal(t['points_for_rank'])} of {n}. That is **{t['points_per_game']:,.1f}** a game.")
        hi, lo = t.get("high_game"), t.get("low_game")
        if hi and lo and hi["week"] != lo["week"]:
            lines.append(f"→ High **{hi['points']:,.2f}** in week {hi['week']} against {hi['opponent']}, "
                         f"low **{lo['points']:,.2f}** in week {lo['week']} against {lo['opponent']}.")
    if not focus:
        top = _TOP_RE.search(question or "")
        keep = min(n, int(top.group(1))) if top else n
        lines.append(f"→ Points for through week {wk}:")
        for t in sorted(table["teams"], key=lambda t: t["points_for_rank"])[:keep]:
            lines.append(f"→ {t['points_for_rank']}. **{t['manager']}** **{t['points_for']:,.1f}** "
                         f"({t['points_per_game']:,.1f} a game)")
    if lines and table.get("week_in_progress"):
        lines.append(f"→ Week {table['week_in_progress']} is in progress and is not counted.")
    return lines


def _result(table: dict, question: str, focus: list[dict]) -> list[str]:
    q = question or ""
    said_last = bool(_LAST_RE.search(q)) or bool(table.get("asked_week"))
    if not focus or (not said_last and (table.get("week_in_progress") or _THIS_WEEK_RE.search(q))):
        return []
    # In the playoffs the table's last game is the last regular-season one,
    # which is not the last game played: only a week asked for by number.
    if (not table.get("asked_week") and table.get("current_week")
            and int(table["current_week"]) > int(table.get("regular_season_weeks") or 99)):
        return []
    lines, seen = [], set()
    for t in focus:
        g = t.get("last_game")
        if not g:
            continue
        key = (g["week"], frozenset((t["manager"], g["opponent"])))
        if key in seen:
            continue
        seen.add(key)
        gap = round(g["points"] - g["opponent_points"], 2)
        end = (f"{t['manager']} won by {gap:,.2f}." if gap > 0 else
               f"{t['manager']} lost by {-gap:,.2f}." if gap < 0 else "A tie.")
        label = (f"Week {g['week']}" if table.get("asked_week") == g["week"]
                 else f"Week {g['week']}, the last week scored")
        lines.append(f"→ {label}: **{t['manager']}** **{g['points']:,.2f}**, "
                     f"**{g['opponent']}** **{g['opponent_points']:,.2f}**. {end}")
    return lines


def block_lines(result: dict, question: str = "", asked: list | None = None,
                about_asker: bool = False) -> list[str]:
    """The posted lines for a `table` payload, [] when the question asks
    for none of the views or the table has no week played. `asked` is the
    structured reading's facts when it chose the plan: its first fact picks
    the view and the wording is not consulted."""
    table = (result or {}).get("table") or {}
    if table.get("status") != "ok" or not table.get("teams"):
        return []
    which = FACT_VIEW.get(asked[0]) if asked else view(question)
    focus = _focus(table, question, about_asker)
    one = _path_focus(table, question, focus, which)
    if one and (which != "schedule" or reach(question)):
        lines = _path(table, one)
        if lines:
            return lines
    if not which:
        return []
    if which == "points":
        return _points(table, question, focus)
    if which == "result":
        return _result(table, question, focus)
    asked = table.get("asked_week")
    note = []
    if asked and int(asked) > int(table.get("last_played_week") or 0):
        note = [f"→ Week {asked} is not final. The last week scored is week {table['last_played_week']}."]
    if which == "schedule":
        asker = table.get("asker") or ""
        lines = _schedule(table, question, focus or [
            t for t in table["teams"] if asker and t["manager"] == asker and _SELF_RE.search(question or "")])
    elif which == "playoffs":
        lines = _playoffs(table, question)
    else:
        lines = _standings(table, question)
    if not lines and which != "standings":
        # a past week has no schedule and no odds: its standings answer it
        which, lines = "standings", _standings(table, question)
    if lines and which == "standings":
        lines = [*[_team_row(t, table) for t in focus], *lines]
    return [*note, *lines] if lines else []


# ---- roster strength (report/roster_strength.py) ---------------------------

TOP_ROWS = 3
_ALL_RE = re.compile(
    r"\b(?:power\s+rank\w*|rank\s+(?:the|all|every|each|them|us|our)\b|every\s+team|all\s+(?:\d{1,2}|twelve|the)\s+teams?"
    r"|full\s+(?:list|rank\w*)|whole\s+league)", re.I)
_WORST_RE = re.compile(r"\b(?:worst|weakest|thinnest|shallowest)\b", re.I)
_BEST_RE = re.compile(r"\b(?:best|strongest|deepest)\b", re.I)
_SUFFIXES = {"jr.", "jr", "sr.", "sr", "ii", "iii", "iv", "v"}
_PARTICLES = {"st.", "st", "de", "van", "von"}
_GROUP_NAME = {"QB": "quarterback", "RB": "running back", "WR": "receiver", "TE": "tight end"}


def _short(name: str) -> str:
    """'Kenneth Walker III' -> 'Walker', 'Amon-Ra St. Brown' -> 'St. Brown'."""
    parts = (name or "").split()
    while len(parts) > 1 and parts[-1].lower() in _SUFFIXES:
        parts.pop()
    if len(parts) >= 3 and parts[-2].lower() in _PARTICLES:
        return " ".join(parts[-2:])
    return parts[-1] if parts else (name or "")


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


# "my team", "our roster": the asker's own team is one of the two compared.
# "I" alone is not: "who has the best team, I think it's DeepFried".
_MINE_RE = re.compile(r"\b(?:my|mine|our|ours)\b", re.I)


def _named(team: dict, question: str) -> bool:
    """The question names this team: the room's name as a whole word, or a
    word of four letters or more that is the manager's Discord or Sleeper
    username or the end of it ("kyle" is bankerkyle, "jamal" is f.jamal).
    The start of a username counts only when it is not an English word:
    "dizzy" is dizzydean6, "them" is not _themelvin."""
    q = (question or "").lower().replace("’", "'")
    m = (team.get("manager") or "").strip().lower()
    if m and re.search(rf"(?<![a-z0-9]){re.escape(m)}(?:'?s)?(?![a-z0-9])", q):
        return True
    words = {re.sub(r"[^a-z]", "", w[:-2] if w.endswith("'s") else w) for w in re.findall(r"[a-z0-9_.']{4,}", q)}
    words = {w for w in words if len(w) >= 4}
    if not words:
        return False
    from discord_bot.listed_symbols import english_words
    for alias in team.get("aliases") or []:
        a = re.sub(r"[^a-z]", "", (alias or "").lower())
        for w in words:
            if a and (a == w or a.endswith(w) or (a.startswith(w) and w not in english_words())):
                return True
    return False


def _group(t: dict, pos: str) -> str:
    g = (t.get("groups") or {}).get(pos) or {}
    who = ", ".join(f"{_short(p['player'])} {p['avg']:.1f}" for p in g.get("players") or [])
    return f"{_GROUP_NAME.get(pos, pos)} ({who})"


def _strength_row(t: dict) -> str:
    line = f"→ {t['rank']}. **{t['manager']}** ({t['record']}, seed {t['seed']}): **{t['full_health']:.1f}**"
    out = [p["player"] for p in t.get("out_now") or []]
    if out and t["available"] < t["full_health"]:
        line += f", {t['available']:.1f} without {_and(out)}"
    line = line.rstrip(".") + "."           # a name can end in "Jr."
    groups = t.get("groups") or {}
    best, thin = t.get("best_group"), t.get("thinnest_group")
    if not best or not thin or best == thin:
        return line
    # "best" and "thinnest" are against the league's average for the group
    up = (groups[best].get("vs_league_average") or 0) > 0
    down = (groups[thin].get("vs_league_average") or 0) < 0
    if up and down:
        return line + f" Best at {_group(t, best)}, thinnest at {_group(t, thin)}."
    if up:
        return line + f" Above the league's average at every position, most at {_group(t, best)}."
    return line + f" Below the league's average at every position, most at {_group(t, thin)}."


def strength_lines(result: dict, question: str = "") -> list[str]:
    """The posted lines for a `strength` payload: the answer, the teams
    asked about, then what the figures are. [] when it has no table.

    Two teams picked out by the question ("is my team better than Kyle's",
    "compare BK and Declan's teams") are compared with each other. Any
    other question is about the league: the best roster, or the weakest
    when the words say so, with the teams next to it."""
    s = (result or {}).get("strength") or {}
    teams = s.get("teams") or []
    if s.get("status") != "ok" or len(teams) < 2:
        return []
    q = question or ""
    asker = s.get("asker") or ""
    picked = [t for t in teams if _named(t, q) or (t["manager"] == asker and _MINE_RE.search(q))]
    foot = (f"→ Each figure is a team's best lineup from its current roster, every player at his average in "
            f"the games he played through week {s['through_week']}, in league scoring. Out means on IR or "
            "missed his team's last game.")
    if len(picked) == 2:
        a, b = picked                       # stronger first: teams are in rank order
        return [f"→ **{a['manager']}** has the better roster at full health: its best lineup averages "
                f"**{a['full_health']:.1f}** points a week against **{b['manager']}**'s **{b['full_health']:.1f}**.",
                _strength_row(a), _strength_row(b), foot]
    worst = bool(_WORST_RE.search(q)) and not _BEST_RE.search(q)
    top = _TOP_RE.search(q)
    keep = len(teams) if _ALL_RE.search(q) else min(len(teams), int(top.group(1)) if top else TOP_ROWS)
    shown = teams[-keep:][::-1] if worst else teams[:keep]
    shown += [t for t in teams if t not in shown and (t in picked or t["manager"] == asker)]
    if worst:
        last, above = teams[-1], teams[-2]
        lines = [f"→ **{last['manager']}** has the weakest roster at full health: its best lineup averages "
                 f"**{last['full_health']:.1f}** points a week, {above['full_health'] - last['full_health']:.1f} "
                 f"fewer than **{above['manager']}**'s."]
    else:
        lead, second = teams[0], teams[1]
        lines = [f"→ **{lead['manager']}** has the best roster at full health: its best lineup averages "
                 f"**{lead['full_health']:.1f}** points a week, {lead['full_health'] - second['full_health']:.1f} "
                 f"more than **{second['manager']}**'s."]
    lines += [_strength_row(t) for t in shown]
    if not worst:
        now = min(teams, key=lambda t: t.get("available_rank") or 99)
        if now is not teams[0]:
            lines.append(f"→ With the players who are out left off, the best lineup is **{now['manager']}**'s, "
                         f"**{now['available']:.1f}**.")
        one = next((t for t in teams if t.get("seed") == 1), None)
        if one and one["rank"] > 1 and one not in shown:
            lines.append(f"→ The 1 seed, **{one['manager']}** ({one['record']}), ranks {_ordinal(one['rank'])} "
                         f"at full health with **{one['full_health']:.1f}**.")
    return [*lines, foot]


# ---- a trade --------------------------------------------------------------------
# The `trade` topic (report/roster_strength.py :: trade, 2026-11-27): what the
# named players do to each side's best lineup. "should I trade bowers for both
# Derrick Henry and LaPorta" was answered "Take it immediately" from one
# week's projections, in a week one of the asker's backs was on a bye.

def _pts(x: float) -> str:
    return f"{abs(x):.1f}"


def _who(rows: list[dict]) -> str:
    return _and([f"{_short(r['player'])} ({r['avg']:.1f})" for r in rows])


def _value(p: dict, first: bool) -> str:
    """'Bowers **18.7** (TE1 of 23 rostered, 8 games)'."""
    if p.get("avg") is None:
        return f"{_short(p['player'])} no average (under 2 full games played, counted as zero)"
    rank = (f"{p['position']}{p['position_rank']} of {p['position_count']}{' rostered' if first else ''}, "
            if p.get("position_rank") else "")
    return f"{_short(p['player'])} **{p['avg']:.1f}** ({rank}{p['games']} games)"


def _side_row(sd: dict) -> str:
    deal = f"→ **{sd['manager']}** sends {_and([_short(n) for n in sd['gives']])} and gets " \
           f"{_and([_short(n) for n in sd['gets']])}: "
    if sd["after"] == sd["before"] and not sd["comes_in"] and not sd["comes_out"]:
        return deal + f"best lineup stays **{sd['before']:.1f}** points a week, with nobody new starting."
    line = deal + (f"best lineup **{sd['before']:.1f}** to **{sd['after']:.1f}** points a week "
                   f"({sd['change']:+.1f}).")
    if sd["comes_in"]:
        line += f" Into the lineup: {_who(sd['comes_in'])}."
    if sd["comes_out"]:
        line += f" Out of it: {_who(sd['comes_out'])}."
    return line


def _effect(sd: dict, first: bool) -> str:
    c = sd["change"]
    if c > 0:
        return f"helps **{sd['manager']}** by **{_pts(c)}** points a week" if first else \
            f"helps **{sd['manager']}** by {_pts(c)}"
    if c < 0:
        return f"costs **{sd['manager']}** **{_pts(c)}** points a week" if first else \
            f"costs **{sd['manager']}** {_pts(c)}"
    return f"leaves **{sd['manager']}**'s best lineup unchanged"


def trade_lines(result: dict, question: str = "") -> list[str]:
    """The posted lines for a `trade` payload: what the trade does to each
    side's best lineup, the lineup changes, each player's season average,
    then what the figures are. [] when nothing was measured.

    Who sends whom is read from the rosters: a named player moves from the
    team that has him."""
    t = (result or {}).get("trade") or {}
    players = t.get("players") or []
    if t.get("status") != "ok" or not players:
        return []
    sides = t.get("sides") or []
    foot = (f"→ Each figure is a team's best lineup from its roster, every player at his average in the games he "
            f"played through week {t['through_week']}, in league scoring. Injuries, byes and the schedule ahead "
            "are not in it.")
    order = [n for sd in sides for n in sd.get("gives") or []]
    players = sorted(players, key=lambda p: order.index(p["player"]) if p["player"] in order else len(order))
    values = "→ Season averages: " + ", ".join(_value(p, i == 0) for i, p in enumerate(players)) + "."
    if t.get("kind") == "swap" and len(sides) == 2:
        a, b = sides
        lines = [f"→ On season averages the trade {_effect(a, True)} and {_effect(b, False)}.",
                 _side_row(a), _side_row(b), values]
        for sd in sides:
            n = sd["extra_players"]
            if n == 1:
                lines.append(f"→ **{sd['manager']}** gets one more player than it sends, so a roster spot has "
                             "to be cleared.")
            elif n > 1:
                lines.append(f"→ **{sd['manager']}** gets {n} more players than it sends, so {n} roster spots "
                             "have to be cleared.")
        return [*lines, foot]
    if t.get("kind") == "value" and sides:
        own = sides[0]
        who = _and([_short(n) for n in own["gives"]])
        one = players[0]
        if len(players) == 1 and one.get("avg") is not None:
            rank = (f", {one['position']}{one['position_rank']} of the {one['position_count']} rostered"
                    if one.get("position_rank") else "")
            lines = [f"→ **{one['player']}** averages **{one['avg']:.1f}** points a game over {one['games']} "
                     f"games{rank}."]
        else:
            lines = [values]
        if own["change"] < 0:
            lines.append(f"→ Without {who}, **{own['manager']}**'s best lineup goes from **{own['before']:.1f}** to "
                         f"**{own['after']:.1f}** points a week ({own['change']:+.1f})"
                         + (f": {_who(own['comes_in'])} would start." if own["comes_in"]
                            else ": nobody on the roster would take the spot."))
            lines.append(f"→ A return is even for **{own['manager']}** when it puts about **{_pts(own['change'])}** "
                         "points a week back into that lineup.")
        else:
            lines.append(f"→ {who} {'is' if len(own['gives']) == 1 else 'are'} not in **{own['manager']}**'s best "
                         f"lineup, which stays **{own['before']:.1f}** points a week either way.")
        if len(sides) > 1:
            buy = sides[1]
            if buy["change"] > 0:
                lines.append(f"→ With {who}, **{buy['manager']}**'s best lineup goes from **{buy['before']:.1f}** to "
                             f"**{buy['after']:.1f}** ({buy['change']:+.1f})"
                             + (f", in place of {_who(buy['comes_out'])}." if buy["comes_out"] else "."))
            else:
                lines.append(f"→ {who} would not start for **{buy['manager']}**, whose best lineup stays "
                             f"**{buy['before']:.1f}**.")
        return [*lines, foot]
    return [values, foot]


# ---- every team's score this week, ranked (2026-12-09) ---------------------
#
# On 2026-12-08 "who's projected to have the lowest scoring week this week"
# was answered with one team at 90.4. The asker's own team stood at 90.25 on Sleeper,
# he said so, and the next answer did not look again. The ranking had been
# left to the model over whatever payload it had, and nothing compared all
# twelve teams. Here code ranks every team of the week's games and posts the
# lines, with the asker's row and any team the question or a pushback names.
#
# The figure for a team still playing is an estimate: points scored plus
# Sleeper's projection for what is left. A player mid-game counts at his
# unscored projection, because no feed here carries a game clock, so the
# app's live figure can sit lower. Two teams closer than what their mid-game
# players can still change are said to be unsettled, not ranked.

_RANK_WORD = r"(?:lowest|highest|least|fewest|most|worst|best|biggest|smallest|bottom|top)"
_WEEK_WORD = r"(?:this\s+week|tonight|today|so\s+far|right\s+now)"
_WEEK_RANK_RE = re.compile(
    rf"\b{_RANK_WORD}\b.{{0,40}}?\bproject\w*\b|\bproject\w*\b.{{0,40}}?\b{_RANK_WORD}\b"
    rf"|\b{_RANK_WORD}\s+(?:\w+\s+){{0,3}}?(?:scor\w*|points?|totals?)\b.{{0,40}}?\b{_WEEK_WORD}\b"
    rf"|\b{_WEEK_WORD}\b.{{0,40}}?\b{_RANK_WORD}\s+(?:\w+\s+){{0,3}}?(?:scor\w*|points?|totals?)\b", re.I)
# A ranking of players is another question: "best projected RB this week".
_PLAYER_WORD_RE = re.compile(
    r"\b(?:players?|qbs?|rbs?|wrs?|tes?|quarterbacks?|running\s+backs?|receivers?|tight\s+ends?|kickers?"
    r"|defen[cs]es?|dst|flex|waivers?|start|sit|bench)\b", re.I)
_LOW_RE = re.compile(r"\b(?:lowest|least|fewest|worst|smallest|bottom)\b", re.I)


def week_rank_wanted(question: str) -> bool:
    """The asker wants the league's teams ranked by this week's score."""
    q = question or ""
    if not _WEEK_RANK_RE.search(q) or _PLAYER_WORD_RE.search(q) or _NOT_LEAGUE_RE.search(q):
        return False
    # "standings and projections for the week, what will the top 5 look like"
    # asks for the table: the week's scores alone would not answer it
    return view(q) is None


def _week_rows(result: dict) -> list[dict] | None:
    """One row per team in the week's games, None when a team still playing
    has no projection (the unofficial endpoint was down)."""
    rows = []
    for game in result.get("matchups") or []:
        for t in game.get("teams") or []:
            live, yet = t.get("playing_now") or [], t.get("yet_to_play") or []
            points = float(t.get("points") or 0.0)
            est = t.get("projected_final")
            if est is None:
                if live or yet:
                    return None
                est = points
            pre = sum(float(p.get("projected") or 0.0) for p in yet)
            rows.append({"manager": t.get("name") or t.get("manager") or "?", "aliases": t.get("aliases") or [],
                         "est": float(est), "points": points, "live": len(live), "yet": len(yet),
                         # what the players mid-game add to the estimate
                         "swing": max(0.0, round(float(est) - points - pre, 1))})
    return rows


def _week_detail(r: dict) -> str:
    if not r["live"] and not r["yet"]:
        return "final"
    parts = [f"{r['points']:,.1f} scored"]
    if r["live"]:
        parts.append(f"{r['live']} playing now")
    if r["yet"]:
        parts.append(f"{r['yet']} still to play")
    return ", ".join(parts)


def week_rank_lines(result: dict, question: str = "", complaint: str = "") -> list[str]:
    """The posted lines for a `matchups` payload when the question asks
    which team has the lowest or the highest score this week. Every team
    of the week is ranked. [] when the payload has no games."""
    rows = _week_rows(result)
    wk = result.get("week")
    if rows is None:
        return [f"→ Sleeper's projections are not available right now, so week {wk}'s projected scores "
                "cannot be ranked."]
    if len(rows) < 2:
        return []
    low = bool(_LOW_RE.search(question or ""))
    rows.sort(key=lambda r: r["est"], reverse=not low)
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    n = len(rows)
    word = "Lowest" if low else "Highest"
    done = all(not r["live"] and not r["yet"] for r in rows)
    first = rows[0]
    if done:
        lines = [f"→ {word} score in week {wk}, of {n} teams: **{first['manager']}** with "
                 f"**{first['points']:,.2f}**."]
        rest = [f"**{r['manager']}** with {r['points']:,.2f}" for r in rows[1:3]]
    else:
        lines = [f"→ {word} projected score for week {wk}, of {n} teams: **{first['manager']}** at about "
                 f"**{first['est']:,.1f}** ({_week_detail(first)})."]
        rest = [f"**{r['manager']}** at about {r['est']:,.1f} ({_week_detail(r)})" for r in rows[1:3]]
    if rest:
        lines.append("→ Then " + " and ".join(rest) + ".")
    second = rows[1]
    gap = abs(second["est"] - first["est"])
    if not done and gap < max(first["swing"], second["swing"]):
        lines.append(f"→ **{first['manager']}** and **{second['manager']}** are {gap:,.1f} apart, less than "
                     "their players mid-game can still change, so the order between them is not settled.")
    asker = result.get("asker") or ""
    said = f"{question or ''} {complaint or ''}"
    for r in rows[3:]:
        if r["manager"] == asker or _named(r, said):
            figure = f"{r['points']:,.2f}" if done else f"about {r['est']:,.1f} ({_week_detail(r)})"
            lines.append(f"→ **{r['manager']}** is {_ordinal(r['rank'])} {word.lower()} at {figure}.")
    if not done:
        if any(r["live"] for r in rows):
            lines.append("→ These are the bot's estimates: points scored plus Sleeper's projection for what is "
                         "left. A player mid-game counts at his unscored projection, with no game clock, so "
                         "the Sleeper app's live figure for his team can be lower.")
        else:
            lines.append("→ These are the bot's estimates: points scored plus Sleeper's projection for the "
                         "players still to play.")
    return lines
