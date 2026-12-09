"""Sleeper fantasy-football API client + payload builder for /ask.

Read-only, no auth, no key (https://docs.sleeper.com). All fetchers are
synchronous urllib like the other report/ data modules — the /ask
executor calls them via asyncio.to_thread.

The module is DB-free by design: player-ID -> name translation comes in
through a `player_name_resolver` callable so the payload builder can be
smoke-tested with a plain dict and the executor can pass the
db-backed cache resolver.

Undocumented endpoints (projections, weekly stats) are used with a
graceful degrade: they return {} on any failure and the payload says the
data was unavailable, so if Sleeper ever drops them the tool loses those
two topics and nothing else.
"""

import json
import logging
import re
import urllib.error
import urllib.request

log = logging.getLogger(__name__)

_BASE = "https://api.sleeper.app/v1"
_TIMEOUT = 12

# Sleeper user_id -> (discord_author_id, discord_username, room name).
# Derived 2026-08-20 from #fantasy-football-yapping chat forensics (BK's
# 8/17 draft-order post + the Ayatollah-beard exchange), NOT from name
# similarity — half the league uses unrelated handles on each platform.
# Room display names churn constantly; author_id is the identity.
SLEEPER_TO_DISCORD: dict[str, tuple[int, str, str]] = {
    "474360404319924224": (618962629548834816, "arcticaces", "Arxfic"),
    "1395568845166497792": (1192771108332650496, "abullish_xyz", "Abe"),
    "1000983853277814784": (423994649317736448, "bankerkyle", "BK"),
    "603677779459895296": (597142631142654002, "cemini23", "Cemini"),
    "1395571693904232448": (959505264615239690, "_themelvin", "Declan"),
    "911113573785550848": (906671292906893322, "dizzydean6", "dizzydean6"),
    "1395638093469454336": (162444150577299456, "f.jamal", "f.jamal"),
    "1395573375782367232": (264777559026171905, "2pale", "2Pale"),
    "1395814374639144960": (757772170863837206, "nft_spaceman", "Ry"),
    # 2026-08-23: TipDrop (1393740565673177088 / tipdropio) dropped out
    # the night before the draft ("some real shitty news"); BK replaced
    # him with StinkyDillPickle on roster 3. Identified via Arxfic's
    # best-team tag during the draft.
    "1268074568744976384": (296014750477844502, "re4lsl1msh4dy",
                            "DeepFried"),
    "1135287187546898432": (704361827290579084, "tulch", "Tulch"),
    "737063774686687232": (811385796295655434, "vincenzo9231", "Vincenzo"),
}
# SV (sv77788, discord 1095941993957437521) is co-owner on cbarone's
# roster — he has no Sleeper user record, so he can't appear in the map
# above. Surfaced as a co-owner tag on that roster instead.
CO_OWNERS: dict[str, str] = {"603677779459895296": "SV (co-owner)"}
# Discord author_id -> the room name _resolve_member matches on. Lets
# /ask answer "how's MY matchup" without asking who you are
# (2026-09-03). SV is a co-owner with no Sleeper user record, so he maps
# to the roster he shares.
DISCORD_TO_MANAGER: dict[int, str] = {
    **{aid: room for (aid, _u, room) in SLEEPER_TO_DISCORD.values()},
    1095941993957437521: "Cemini",
}


def manager_for_discord_id(user_id) -> str:
    """Room name for a Discord author_id, '' when they are not a manager."""
    try:
        return DISCORD_TO_MANAGER.get(int(user_id), "")
    except (TypeError, ValueError):
        return ""


def _get(path: str):
    """GET a Sleeper API path, return parsed JSON. Raises on HTTP/parse
    errors — callers that can degrade catch and continue."""
    url = f"{_BASE}{path}"
    req = urllib.request.Request(
        url, headers={"User-Agent": "MarketPulseBot/1.0"}
    )
    with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _records_through(out: dict, rosters: list[dict]) -> None:
    """The last week the records include. Sleeper's current week runs
    ahead of the records until that week's games are processed: "through
    Week 6" was said during Week 6's Monday night game (2026-10-26 audit F3)."""
    games = max((int((r.get("settings") or {}).get("wins") or 0)
                 + int((r.get("settings") or {}).get("losses") or 0)
                 + int((r.get("settings") or {}).get("ties") or 0) for r in rosters), default=0)
    out["records_through_week"] = games
    if games and games < int(out.get("week") or 0):
        out["records_note"] = (f"Records and points cover weeks 1-{games} only; week "
                               f"{out['week']} is not final. Say 'through week {games}'.")


def fetch_state() -> dict:
    """League-wide NFL state: current week, season, season_type."""
    return _get("/state/nfl") or {}


def fetch_league(league_id: str) -> dict:
    return _get(f"/league/{league_id}") or {}


def fetch_users(league_id: str) -> list[dict]:
    return _get(f"/league/{league_id}/users") or []


def fetch_rosters(league_id: str) -> list[dict]:
    return _get(f"/league/{league_id}/rosters") or []


def fetch_matchups(league_id: str, week: int) -> list[dict]:
    return _get(f"/league/{league_id}/matchups/{week}") or []


def fetch_transactions(league_id: str, week: int) -> list[dict]:
    return _get(f"/league/{league_id}/transactions/{week}") or []


def fetch_draft_picks(draft_id: str) -> list[dict]:
    return _get(f"/draft/{draft_id}/picks") or []


def fetch_trending(kind: str = "add", hours: int = 24,
                   limit: int = 12) -> list[dict]:
    """League-wide (all of Sleeper) trending adds/drops."""
    kind = "drop" if kind == "drop" else "add"
    return _get(
        f"/players/nfl/trending/{kind}"
        f"?lookback_hours={hours}&limit={limit}"
    ) or []


def fetch_projections(season: str, week: int) -> dict:
    """UNDOCUMENTED endpoint — {} on any failure, by design."""
    try:
        return _get(f"/projections/nfl/regular/{season}/{week}") or {}
    except Exception as e:
        log.info(f"sleeper projections unavailable (undocumented): {e}")
        return {}


def fetch_weekly_stats(season: str, week: int) -> dict:
    """UNDOCUMENTED endpoint — {} on any failure, by design."""
    try:
        return _get(f"/stats/nfl/regular/{season}/{week}") or {}
    except Exception as e:
        log.info(f"sleeper weekly stats unavailable (undocumented): {e}")
        return {}


_SCHEDULE_URL = "https://api.sleeper.app/schedule/nfl/regular/{season}"
_STATUS_CACHE: dict = {}          # (season, week) -> (fetched_at, {team: state})
_STATUS_TTL_S = 60


def fetch_game_states(season: str, week: int) -> dict[str, str]:
    """NFL team -> 'pre' | 'live' | 'final' for one week, from Sleeper's
    schedule (undocumented, public). {} on any failure.

    2026-10-04: the payload counted a player as done once his game had
    STARTED (weekly stats carry `gp` from kickoff), so during Sunday Night
    Football 2Pale's QB Bryce Young was "played", the tool reported zero
    players left, and the bot told the room 2Pale had "0% chance" with
    "zero players left to play". The schedule is the only Sleeper source
    that says a game is still in progress ('in_game')."""
    import time as _time
    key = (str(season), int(week))
    hit = _STATUS_CACHE.get(key)
    if hit and _time.monotonic() - hit[0] < _STATUS_TTL_S:
        return hit[1]
    try:
        req = urllib.request.Request(_SCHEDULE_URL.format(season=season),
                                     headers={"User-Agent": "MarketPulseBot/1.0"})
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            games = json.loads(resp.read().decode("utf-8")) or []
    except Exception as e:
        log.info(f"sleeper schedule unavailable (undocumented): {e}")
        return {}
    states: dict[str, str] = {}
    days: dict[str, str] = {}
    for g in games:
        if not isinstance(g, dict) or g.get("week") != int(week):
            continue
        s = str(g.get("status") or "")
        state = "final" if s == "complete" else "live" if s == "in_game" else "pre"
        day = _day_label(str(g.get("date") or ""))
        for team in (g.get("home"), g.get("away")):
            if team:
                states[str(team)] = state
                if day:
                    days[str(team)] = day
    _STATUS_CACHE[key] = (_time.monotonic(), states)
    _DAYS_CACHE[key] = days
    return states


_DAYS_CACHE: dict[tuple, dict[str, str]] = {}


def _day_label(iso: str) -> str:
    """'2026-10-15' -> 'Thu Oct 15'."""
    from datetime import date
    try:
        d = date.fromisoformat(iso[:10])
    except ValueError:
        return ""
    return f"{d:%a %b} {d.day}"


def game_days(season: str, week: int) -> dict[str, str]:
    """NFL team -> the day its game is played this week ('Thu Oct 15').
    2026-10-18 audit F2: with no game day in the payload the bot put
    Mahomes on Monday night (KC played Sunday) and JSN on Monday (SEA
    played Thursday). {} when the schedule is down."""
    key = (str(season), int(week))
    if key not in _DAYS_CACHE:
        fetch_game_states(season, week)
    return _DAYS_CACHE.get(key) or {}


# 'Bryce Young (QB, CAR)' -> 'CAR'. The resolver labels players from the
# sleeper_players cache as name (position, team); a team defense is
# labelled by its abbreviation alone.
_TEAM_IN_LABEL = re.compile(r"\((?:[A-Z0-9/]+,\s*)?([A-Z]{2,3})\)\s*$")


def team_of(label: str) -> str:
    m = _TEAM_IN_LABEL.search(label or "")
    if m:
        return m.group(1)
    bare = (label or "").strip()
    return bare if re.fullmatch(r"[A-Z]{2,3}", bare) else ""


def game_state(label: str, started: bool | None, states: dict[str, str]) -> str | None:
    """'pre', 'live' or 'final' for one starter. Falls back to the stats
    flag when the schedule is down or the team is unknown: a started
    game then counts as 'final' (the old behaviour) and an unstarted one
    as 'pre'. None when neither source knows."""
    s = states.get(team_of(label)) if states else None
    if s:
        return s
    if started is None:
        return None
    return "final" if started else "pre"


# Spread of one player's weekly score around his projection. Sleeper does
# not publish a variance; 0.6 of the projection is the usual rule of thumb
# for fantasy scoring and is what makes a 20-point lead with one QB left
# a likely win, not a certain one.
_PLAYER_SD_FRACTION = 0.6


def win_chance(points_a: float, rem_a: list[float],
               points_b: float, rem_b: list[float]) -> tuple[int, int] | None:
    """(A %, B %) that each side finishes ahead: current points plus the
    projection still to come, with each remaining player's score spread
    around his projection. The bot's own estimate. Sleeper's in-app Win%
    is not in any Sleeper API (checked 2026-10-04: REST and GraphQL)."""
    import math
    mean = (points_a + sum(rem_a)) - (points_b + sum(rem_b))
    sd = math.sqrt(sum((_PLAYER_SD_FRACTION * r) ** 2 for r in rem_a + rem_b))
    if sd < 0.5:
        if abs(mean) < 0.005:
            return 50, 50
        return (100, 0) if mean > 0 else (0, 100)
    pa = 0.5 * (1 + math.erf(mean / (sd * math.sqrt(2))))
    a = max(0, min(100, round(pa * 100)))
    return a, 100 - a


def fetch_players_trimmed() -> list[tuple[str, str, str, str]]:
    """Download the full ~15MB players dump and trim to
    (player_id, name, position, team) rows for the DB cache. Called at
    most daily by the scheduler job / lazy first-use refresh."""
    raw = _get("/players/nfl") or {}
    rows: list[tuple[str, str, str, str]] = []
    for pid, p in raw.items():
        if not isinstance(p, dict):
            continue
        name = (
            p.get("full_name")
            or f"{p.get('first_name', '')} {p.get('last_name', '')}".strip()
            or pid
        )
        rows.append((
            str(pid), name,
            (p.get("position") or "")[:6],
            (p.get("team") or "")[:4],
        ))
    return rows


# ---------------------------------------------------------------------
# Payload builder
# ---------------------------------------------------------------------

TOPICS = (
    "league", "standings", "matchups", "roster",
    "transactions", "draft", "trending", "projections",
    # The league table computed from the weekly scores, for any week
    # played: records, points, remaining opponents, playoff odds
    # (report/league_table.py, 2026-11-19).
    "table",
    # How good each roster is: every team's best lineup at full health and
    # with who is playing now (report/roster_strength.py, 2026-11-26).
    "strength",
    # What a trade of the named players does to each side's best lineup
    # (report/roster_strength.py :: trade, 2026-11-27).
    "trade",
    # What players ACTUALLY scored, against what they were projected to.
    # fetch_weekly_stats has existed since the module was written and no
    # topic ever called it, so "what did he actually put up" was
    # unanswerable while "what is he projected for" was not (2026-09-09,
    # owner: "so users can ask for stats ... anything sleeper offers?").
    "stats",
    # One manager's whole week in one payload: roster with projections
    # and slots, this week's matchup with both sides' starters, record
    # and the standings table. The prefetch for any league question
    # from a manager (2026-09-03, owner: "the bot should be presented
    # with all the relevant info from the API").
    "situation",
)


def _owner_label(sleeper_user_id: str, users_by_id: dict) -> str:
    """'BK (bankerkyle)' when mapped, Sleeper display name otherwise.

    A mapped member's Sleeper username follows it: the room names teams
    by it ("how is stinky dill pickle's team doing" is
    StinkyDillPickle, DeeP FRieD's account), and on 2026-10-07 the model,
    seeing only Discord names, answered with 2Pale's team."""
    mapped = SLEEPER_TO_DISCORD.get(str(sleeper_user_id))
    sleeper_name = (
        users_by_id.get(str(sleeper_user_id), {}).get("display_name")
        or str(sleeper_user_id)
    )
    # Team names stay out of the label: one is an anti-Islam joke that the
    # safety filter can block a whole payload over. _resolve_member still
    # matches them when a member is named that way.
    label = (
        f"{mapped[2]} ({mapped[1]}) · Sleeper {sleeper_name}" if mapped
        else f"{sleeper_name} (not on discord)"
    )
    co = CO_OWNERS.get(str(sleeper_user_id))
    return f"{label} + {co}" if co else label


def _table_name(sleeper_user_id: str, users_by_id: dict) -> str:
    """The short name a table row carries: the room's name for a mapped
    manager, the Sleeper display name otherwise."""
    mapped = SLEEPER_TO_DISCORD.get(str(sleeper_user_id))
    if mapped:
        return mapped[2]
    return str(users_by_id.get(str(sleeper_user_id), {}).get("display_name") or sleeper_user_id)


def _resolve_member(member: str, users_by_id: dict) -> str | None:
    """Loose member -> sleeper user_id. Accepts discord username, room
    name, or sleeper display name, case-insensitive substring both ways."""
    m = (member or "").strip().lower().lstrip("@")
    if not m:
        return None
    def _within(name: str) -> bool:
        # a name inside the question counts only as a whole word: "Ry"
        # inside "reverse terry" is not Ry
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(name)}(?:'?s)?(?![a-z0-9])", m))

    for sid, (_aid, uname, room) in SLEEPER_TO_DISCORD.items():
        if m in uname.lower() or _within(uname.lower()) \
                or m in room.lower() or _within(room.lower()):
            return sid
    # Sleeper usernames and team names, compared without spaces or
    # punctuation: "stinky dill pickle" is StinkyDillPickle.
    flat = _flat(m)
    if len(flat) < 3:
        return None
    for sid, u in users_by_id.items():
        for name in (u.get("display_name"), (u.get("metadata") or {}).get("team_name")):
            n = _flat(name or "")
            if len(n) >= 3 and (flat in n or n in flat):
                return sid
    return None


def _flat(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _names(ids: list, resolver) -> list[str]:
    """Translate player IDs via the resolver; unknown IDs pass through
    raw so a stale cache degrades to visible IDs, never silence."""
    ids = [str(i) for i in (ids or []) if i]
    known = resolver(ids) if ids else {}
    return [known.get(i, f"id:{i}") for i in ids]


def _name1(pid, resolver) -> str:
    """One id -> one name, total: a missing/None id returns '?' instead
    of the IndexError `_names([pid])[0]` raises when pid is falsy
    (2026-08-20 review — a malformed trending/draft row would have
    killed the whole payload)."""
    got = _names([pid], resolver)
    return got[0] if got else "?"


# Surnames that are everyday words: matched only by the full name, so
# "my young wr" is not Bryce Young.
_WORD_SURNAMES = frozenset({
    "young", "love", "hill", "white", "brown", "green", "king", "price", "rice",
    "hunt", "bell", "cook", "long", "little", "wood", "worthy", "waddle", "golden",
    "pace", "wells", "banks", "mayer", "booth", "guy", "hall", "ward", "hand"})


_NAME_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv", "v"})
_NAME_PARTICLES = frozenset({"st", "de", "van", "von"})


def _plain(text: str) -> str:
    """Lowercase, with the marks a typed name drops removed: "D'Andre" is
    "dandre", "A.J." is "aj", "Amon-Ra" is "amon ra". A possessive loses
    its 's ("Henry's" is "henry") and a full stop that ends a sentence is
    a space ("for henry.thoughts" keeps "henry" a word)."""
    t = (text or "").lower().replace("’", "'")
    t = re.sub(r"'s\b", "", t).replace("'", "")
    t = re.sub(r"(?<=\b[a-z])\.", "", t)
    return re.sub(r"\s+", " ", t.replace(".", " ").replace("-", " ")).strip()


def _name_forms(name: str) -> tuple[str, str]:
    """(the full name without a generational suffix, the surname) in plain
    form. 'Kenneth Walker III' is ('kenneth walker', 'walker') and
    'Amon-Ra St. Brown' is ('amon ra st brown', 'st brown'). Until
    2026-11-27 the surname was the last token, so "Walker", "Harrison" and
    every other Jr. or III was matched by the full name with its suffix
    and nothing else."""
    parts = _plain(name).split()
    while len(parts) > 1 and parts[-1] in _NAME_SUFFIXES:
        parts.pop()
    if not parts:
        return "", ""
    last = " ".join(parts[-2:]) if len(parts) >= 3 and parts[-2] in _NAME_PARTICLES else parts[-1]
    return " ".join(parts), last


def _players_named(text: str, rosters: list[dict], resolver) -> list[tuple]:
    """[(player_id, label, owner_id, slot)] for every rostered player the
    text names by full name, or by last name when no other rostered
    player shares it. Labels are the resolver's "Name (POS, TEAM)"."""
    low = _plain(text)
    if not low:
        return []
    owner_slot: dict[str, tuple[str, str]] = {}
    for r in rosters or []:
        starters = {str(p) for p in (r.get("starters") or []) if p}
        for p in r.get("players") or []:
            owner_slot[str(p)] = (str(r.get("owner_id") or ""),
                                  "starter" if str(p) in starters else "bench")
    ids = list(owner_slot)
    labels = dict(zip(ids, _names(ids, resolver)))
    forms = {pid: _name_forms(lab.split(" (")[0]) for pid, lab in labels.items()
             if not lab.startswith("id:")}
    last_count: dict[str, int] = {}
    for _, last in forms.values():
        last_count[last] = last_count.get(last, 0) + 1

    def _says(word: str) -> bool:
        return re.search(r"(?<![a-z])" + re.escape(word) + r"(?![a-z])", low) is not None

    out = []
    for pid, (name, last) in forms.items():
        if not name:
            continue
        if _says(name) or (len(last) >= 4 and last_count.get(last) == 1
                           and last not in _WORD_SURNAMES and _says(last)):
            out.append((pid, labels[pid], *owner_slot[pid]))
    return out[:6]


def _still_to_come(row: dict) -> float:
    """Projected points a starter has left: the whole projection before
    kickoff, the unscored part while his game is live, none after."""
    pr = row.get("projected") or 0.0
    if row.get("game_state") == "pre":
        return pr
    if row.get("game_state") == "live":
        # A player already past his projection still has game left: keep a
        # quarter of it so the estimate does not treat him as finished.
        return max(pr - (row.get("actual") or 0.0), 0.25 * pr)
    return 0.0


def _matchup_side(side: dict, stats: dict, proj: dict, names: dict,
                  states: dict | None = None) -> dict:
    """One team in a matchup: its starters' points so far, who has not
    played yet, who is playing right now, and what is still projected to
    come."""
    pp = side.get("players_points") or {}
    # "0" is Sleeper's id for an empty starting slot
    starters = [str(p) for p in (side.get("starters") or []) if p and str(p) != "0"]
    rows = []
    for pid in starters:
        st = stats.get(pid) or {}
        started = bool(st.get("gp") or st.get("gms_active")) if stats else None
        actual = pp.get(pid)
        if actual is None and st.get("pts_ppr") is not None:
            actual = st.get("pts_ppr")
        pr = (proj.get(pid) or {}).get("pts_ppr") if proj else None
        label = names.get(pid, pid)
        state = game_state(label, started, states or {})
        if state is None and states:
            state = "pre"        # schedule up, stats down, team unknown: still to come
        rows.append({
            "player": label,
            "actual": round(float(actual), 1) if actual is not None else None,
            "projected": round(float(pr), 1) if pr is not None else None,
            "game_started": state in ("live", "final") if state else started,
            "game_state": state,
        })
    points = round(float(side.get("points") or 0), 2)
    yet = [r for r in rows if r["game_state"] == "pre"]
    live = [r for r in rows if r["game_state"] == "live"]
    known = bool(proj) and (bool(stats) or bool(states))
    rem_each = [round(_still_to_come(r), 1) for r in yet + live]
    remaining = round(sum(rem_each), 1) if known else None
    played = [r for r in rows if r["game_started"] and r["actual"] is not None]
    out = {
        "points": points,
        "yet_to_play": [{"player": r["player"], "projected": r["projected"]}
                        for r in yet],
        # Starters whose game is in progress: still scoring. A side with
        # anyone here is not done, whatever yet_to_play says.
        "playing_now": [{"player": r["player"], "points_so_far": r["actual"],
                         "projected": r["projected"]} for r in live],
        "remaining_projected": remaining,
        "projected_final": (round(points + remaining, 1)
                            if remaining is not None else None),
        "players_played": sum(1 for r in rows if r["game_state"] == "final"),
        "players_left": len(yet) + len(live),
        "_starters": rows,
        "_remaining_each": rem_each if known else None,
    }
    if played:
        top = max(played, key=lambda r: r["actual"])
        out["standout"] = {k: top[k] for k in ("player", "actual", "projected")}
        with_proj = [r for r in played if r["projected"] is not None]
        if with_proj:
            dud = min(with_proj, key=lambda r: r["actual"] - r["projected"])
            if dud["actual"] < dud["projected"]:
                out["dud"] = {k: dud[k] for k in ("player", "actual", "projected")}
    return out


def _game_story(sides: list[dict]) -> dict:
    """Leader, margin and the projected result for a two-team game."""
    if len(sides) != 2:
        return {}
    a, b = sides
    if a["points"] == b["points"]:
        story = {"leader": None, "margin": 0.0}
    else:
        lead, trail = (a, b) if a["points"] > b["points"] else (b, a)
        story = {"leader": lead["manager"],
                 "margin": round(lead["points"] - trail["points"], 2)}
    if a.get("projected_final") is not None and b.get("projected_final") is not None:
        pa, pb = a["projected_final"], b["projected_final"]
        if pa != pb:
            win = a if pa > pb else b
            story["projected_winner"] = win["manager"]
            story["projected_margin"] = round(abs(pa - pb), 1)
            story["comeback_projected"] = bool(
                story["leader"] and win["manager"] != story["leader"])
    if any(s.get("remaining_projected") is None for s in sides):
        story["status"] = "unknown"          # game status endpoint down
    elif all(s["players_left"] == 0 for s in sides):
        story["status"] = "final"
    elif all(s["players_played"] == 0 and not s.get("playing_now") for s in sides):
        story["status"] = "not started"
    else:
        story["status"] = "in progress"
    if all(s.get("_remaining_each") is not None for s in sides):
        ca, cb = win_chance(a["points"], a["_remaining_each"],
                            b["points"], b["_remaining_each"])
        story["win_chance_estimate"] = {a["manager"]: ca, b["manager"]: cb}
    return story


def _season_inputs(league: dict, rosters: list[dict], users_by_id: dict, resolver, season) -> tuple:
    """(last scored week, roster id -> manager name, player id -> label,
    lineup slots, the season's weekly points) for report/roster_strength.py."""
    from report import roster_strength as _rs
    last = int((league.get("settings") or {}).get("last_scored_leg") or 0)
    ids = sorted({str(p) for r in rosters for p in (r.get("players") or []) if p})
    names = {r.get("roster_id"): _table_name(str(r.get("owner_id")), users_by_id)
             for r in rosters if r.get("roster_id") is not None}
    weeks = _rs.fetch_season(season, last, league.get("scoring_settings") or {}) if season and last else {}
    return last, names, (resolver(ids) if ids else {}), league.get("roster_positions") or [], weeks


def build_topic_payload(
    league_id: str,
    topic: str,
    *,
    week: int | None = None,
    member: str | None = None,
    player_name_resolver=None,
    players: str | None = None,
) -> dict:
    """Compose Sleeper API calls into one compact dict for the model.

    Never raises for a data-shaped problem: unknown topic / member /
    empty week all return a payload that says so. Network errors on the
    PRIMARY endpoint propagate — the executor turns those into a tool
    error result.
    """
    resolver = player_name_resolver or (lambda ids: {})
    topic = (topic or "standings").strip().lower()
    if topic not in TOPICS:
        return {
            "status": "error",
            "error": f"unknown topic {topic!r} — use one of {TOPICS}",
        }

    state = {}
    try:
        state = fetch_state()
    except Exception as e:
        log.info(f"sleeper state fetch failed (non-fatal): {e}")
    season = str(state.get("season") or "")
    current_week = int(state.get("week") or 1) or 1
    wk = int(week) if week else current_week

    league = fetch_league(league_id)
    users_by_id = {
        str(u.get("user_id")): u for u in fetch_users(league_id)
    }
    rosters = fetch_rosters(league_id)
    roster_owner = {
        r.get("roster_id"): str(r.get("owner_id")) for r in rosters
    }

    out: dict = {
        "league": league.get("name"),
        "season": league.get("season"),
        "league_status": league.get("status"),
        "week": wk,
        "topic": topic,
    }

    if topic == "league":
        s = league.get("scoring_settings") or {}
        out["settings"] = {
            "teams": league.get("total_rosters"),
            "ppr": s.get("rec"),
            "pass_td": s.get("pass_td"),
            "playoff_teams": (league.get("settings") or {}).get(
                "playoff_teams"),
            "trade_deadline_week": (league.get("settings") or {}).get(
                "trade_deadline"),
            "waiver_budget": (league.get("settings") or {}).get(
                "waiver_budget"),
        }
        out["managers"] = [
            _owner_label(str(r.get("owner_id")), users_by_id)
            for r in rosters
        ]

    elif topic == "table" or (topic == "standings" and week):
        # The table computed from the weekly scores, for any week played
        # (report/league_table.py). `standings` with a week goes here too:
        # until 2026-11-19 it returned the current table labelled with the
        # week asked for, and the week-6 standings were invented from it.
        from report import league_table as _lt
        ls = league.get("settings") or {}
        playoff_start = int(ls.get("playoff_week_start") or 15)
        names = {r.get("roster_id"): _table_name(str(r.get("owner_id")), users_by_id)
                 for r in rosters if r.get("roster_id") is not None}
        weeks = _lt.fetch_weeks(league_id, current_week, playoff_start - 1)
        table = _lt.build(weeks, names, playoff_start=playoff_start,
                          spots=int(ls.get("playoff_teams") or 6), season=season,
                          through=int(week) if week else None,
                          final_week=ls.get("last_scored_leg"), current_week=current_week)
        out["week"] = table["through_week"] or wk
        out["records_through_week"] = table["through_week"]
        if topic == "table":
            # whose row the posted lines lead with, and the names a question
            # may use for a team (discord_bot/league_lines.py)
            sid = _resolve_member(member or "", users_by_id) if member else None
            table["asker"] = _table_name(sid, users_by_id) if sid else ""
            owner = {r.get("roster_id"): str(r.get("owner_id")) for r in rosters}
            for t in table["teams"]:
                oid = owner.get(t["roster_id"], "")
                t["aliases"] = [a for a in ((SLEEPER_TO_DISCORD.get(oid) or ("", "", ""))[1],
                                            (users_by_id.get(oid) or {}).get("display_name")) if a]
            out["table"] = table
        else:
            out["standings"] = [
                {"manager": t["manager"],
                 "record": f"{t['wins']}-{t['losses']}" + (f"-{t['ties']}" if t["ties"] else ""),
                 "points_for": t["points_for"], "points_against": t["points_against"]}
                for t in table["teams"]]
            if week and int(week) > table["last_played_week"]:
                out["records_note"] = (f"Week {int(week)} is not final. These records cover weeks "
                                       f"1-{table['through_week']}.")

    elif topic == "strength":
        # How good each roster is: its best lineup at full health and with
        # who is playing now, from every player's average in the games he
        # played (report/roster_strength.py, 2026-11-26).
        from report import roster_strength as _rs
        last, names, labels, slots, weeks = _season_inputs(league, rosters, users_by_id, resolver, season)
        sid = _resolve_member(member or "", users_by_id)
        strength = _rs.build(rosters, names, labels, slots, weeks, through_week=last,
                             asker=_table_name(sid, users_by_id) if sid else "")
        out["week"] = last or wk
        if strength.get("status") != "ok":
            return {**out, **strength}
        # the names a question may use for a team (discord_bot/league_lines.py)
        owner = {r.get("roster_id"): str(r.get("owner_id")) for r in rosters}
        for t in strength["teams"]:
            oid = owner.get(t["roster_id"], "")
            t["aliases"] = [a for a in ((SLEEPER_TO_DISCORD.get(oid) or ("", "", ""))[1],
                                        (users_by_id.get(oid) or {}).get("display_name")) if a]
        out["strength"] = strength

    elif topic == "trade":
        # What moving the named players does to each side's best lineup,
        # from season averages (report/roster_strength.py, 2026-11-27).
        from report import roster_strength as _rs
        named = _players_named(players, rosters, resolver) if players else []
        if not named:
            return {**out, "status": "empty",
                    "note": "The asker's own words name no rostered player, so no trade was measured. If the "
                            "conversation says which players are in it (a trade-offer screenshot, the message "
                            "above), call this tool again with topic='trade' and `players` set to their full "
                            "names. If it does not, ask which players. One week's projections do not value a "
                            "trade, and no player is valued from memory."}
        last, names, labels, slots, weeks = _season_inputs(league, rosters, users_by_id, resolver, season)
        sid = _resolve_member(member or "", users_by_id)
        mine = next((r.get("roster_id") for r in rosters if sid and str(r.get("owner_id")) == sid), None)
        res = _rs.trade(rosters, names, labels, slots, weeks, through_week=last,
                        named=[n[0] for n in named], asker_roster=mine)
        out["week"] = last or wk
        if res.get("status") != "ok":
            return {**out, **res}
        out["trade"] = res

    elif topic == "standings":
        rows = []
        for r in rosters:
            st = r.get("settings") or {}
            rows.append({
                "manager": _owner_label(str(r.get("owner_id")), users_by_id),
                "record": f"{st.get('wins', 0)}-{st.get('losses', 0)}"
                          + (f"-{st['ties']}" if st.get("ties") else ""),
                "points_for": st.get("fpts", 0),
                "points_against": st.get("fpts_against", 0),
                "waiver_budget_used": st.get("waiver_budget_used", 0),
            })
        rows.sort(
            key=lambda x: (
                -int(x["record"].split("-")[0]), -float(x["points_for"] or 0)
            )
        )
        out["standings"] = rows
        _records_through(out, rosters)

    elif topic == "matchups":
        mus = fetch_matchups(league_id, wk)
        # Player detail per side (2026-09-27, owner: "more entertaining
        # than just the score, like comebacks, player performance, win
        # conditions"). The payload was two totals per game, so answers
        # read as a scoreboard, and the model computed its own margins,
        # which the figure-provenance guard could not find in any source
        # and hedged ("Couldn't verify these specifics"). Margins,
        # remaining projections and projected finals are computed HERE.
        stats, proj = {}, {}
        if season and mus:
            # both endpoints are independent and each can be slow
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=2) as pool:
                f_stats = pool.submit(fetch_weekly_stats, season, wk)
                f_proj = pool.submit(fetch_projections, season, wk)
                stats = f_stats.result() or {}
                proj = f_proj.result() or {}
        by_matchup: dict = {}
        for m in mus:
            by_matchup.setdefault(m.get("matchup_id"), []).append(m)
        ids = sorted({str(p) for m in mus for p in (m.get("starters") or [])
                      if p and str(p) != "0"})
        names = dict(zip(ids, _names(ids, resolver)))
        states = fetch_game_states(season, wk) if season else {}
        games, performances = [], []
        for mid, pair in sorted(by_matchup.items(), key=lambda kv: kv[0] or 0):
            if mid is None:
                continue  # teams without an opponent this week (bye)
            sides = []
            for side in pair:
                owner = roster_owner.get(side.get("roster_id"), "")
                team = _matchup_side(side, stats, proj, names, states)
                team["manager"] = _owner_label(owner, users_by_id)
                # the short name and the names a question may use for the
                # team, for the week's ranking (league_lines.week_rank_lines)
                team["name"] = _table_name(owner, users_by_id)
                team["aliases"] = [a for a in ((SLEEPER_TO_DISCORD.get(owner) or ("", "", ""))[1],
                                               (users_by_id.get(owner) or {}).get("display_name")) if a]
                for r in team.pop("_starters"):
                    if r["game_started"]:
                        performances.append({
                            "player": r["player"], "actual": r["actual"],
                            "projected": r["projected"],
                            "manager": team["manager"]})
                sides.append(team)
            story = _game_story(sides)
            for team in sides:
                team.pop("_remaining_each", None)
            games.append({"matchup": mid, "teams": sides, **story})
        out["matchups"] = games
        _sid = _resolve_member(member or "", users_by_id) if member else None
        out["asker"] = _table_name(_sid, users_by_id) if _sid else ""
        if not games:
            out["note"] = (
                f"No matchups for week {wk} — the season may not have "
                "started. Say so; do NOT invent scores."
            )
        else:
            played = [p for p in performances if p["actual"] is not None]
            out["week_standouts"] = sorted(
                played, key=lambda r: r["actual"], reverse=True)[:3]
            out["week_busts"] = sorted(
                [p for p in played if p["projected"]],
                key=lambda r: r["actual"] - r["projected"])[:3]
            out["note"] = (
                "Tell each game as a story, not a scoreboard: who leads "
                "and by how much (margin), who each side still has to "
                "play and what they are projected for (yet_to_play, "
                "remaining_projected), who is playing right now and still "
                "scoring (playing_now: a side with anyone there is not "
                "done, never say it has no players left), the standout and the dud on each "
                "side, and whether the trailing team is projected to "
                "come back (comeback_projected). win_chance_estimate is "
                "the bot's own estimate from points and projections; call "
                "it that, never Sleeper's or Kalshi's Win%, which no API "
                "exposes. week_standouts and "
                "week_busts are the league's best and worst starter "
                "performances against projection. Quote the margins and "
                "projected finals given here; do not work out your own. "
                "Projections or game status missing (null) means Sleeper's "
                "unofficial endpoint was down: say so rather than guess. A "
                "starter on bye or ruled out never gets a game status, so "
                "he shows in yet_to_play; if yet_to_play names someone who "
                "is out, say the projection counts him."
            )

    elif topic == "roster":
        sid = _resolve_member(member or "", users_by_id)
        if not sid:
            return {
                "status": "empty",
                "note": (
                    f"Could not match {member!r} to a league manager. "
                    "Say so — do NOT guess a roster. Managers: "
                    + ", ".join(
                        _owner_label(s, users_by_id)
                        for s in SLEEPER_TO_DISCORD
                    )
                ),
            }
        r = next(
            (x for x in rosters if str(x.get("owner_id")) == sid), None)
        if not r:
            return {
                "status": "empty",
                "note": "Manager matched but holds no roster — say so.",
            }
        starters = r.get("starters") or []
        bench = [p for p in (r.get("players") or []) if p not in starters]
        out["manager"] = _owner_label(sid, users_by_id)
        out["starters"] = _names(starters, resolver)
        out["bench"] = _names(bench, resolver)
        if not starters and not bench:
            out["note"] = (
                "Roster is empty (pre-draft). Say so; do NOT invent "
                "players."
            )

    elif topic == "situation":
        sid = _resolve_member(member or "", users_by_id)
        if not sid:
            return {
                "status": "empty",
                "note": (
                    f"Could not match {member!r} to a league manager. "
                    "Say so — do NOT guess. Managers: "
                    + ", ".join(
                        _owner_label(s, users_by_id)
                        for s in SLEEPER_TO_DISCORD
                    )
                ),
            }
        proj = {}
        if season:
            try:
                proj = fetch_projections(season, wk) or {}
            except Exception as e:
                log.info(f"sleeper projections failed (non-fatal): {e}")

        def _pts(pid) -> float | None:
            p = proj.get(str(pid)) or {}
            v = p.get("pts_ppr")
            return round(float(v), 1) if v is not None else None

        # Who has actually played (2026-09-13: "how's my team doing" was
        # answered with "depending on who's left on your board" because
        # the payload carried projections and totals but never said
        # which starters had taken the field). Sleeper's weekly stats
        # carry `gp` once a player's game has started; a starter with
        # no entry has not played yet.
        stats = {}
        if season:
            try:
                stats = fetch_weekly_stats(season, wk) or {}
            except Exception as e:
                log.info(f"sleeper weekly stats failed (non-fatal): {e}")

        def _actual(pid) -> float | None:
            s = stats.get(str(pid)) or {}
            v = s.get("pts_ppr")
            return round(float(v), 1) if v is not None else None

        def _started(pid) -> bool:
            s = stats.get(str(pid)) or {}
            return bool(s.get("gp") or s.get("gms_active"))

        states = fetch_game_states(season, wk) if season else {}
        days = game_days(season, wk) if season else {}

        def _row(p, label: str, slot: str) -> dict:
            # no stats at all -> _started is False -> 'pre', the old
            # behaviour: every starter counts as still to play
            state = game_state(label, _started(p), states)
            row = {"player": label, "slot": slot, "projected": _pts(p),
                   "actual": _actual(p),
                   "game_started": state in ("live", "final") if state else _started(p),
                   "game_state": state}
            if days.get(team_of(label)):
                row["game_day"] = days[team_of(label)]
            return row

        def _lineup(r: dict) -> dict:
            starters = [p for p in (r.get("starters") or []) if p]
            bench = [p for p in (r.get("players") or []) if p not in starters]
            names = dict(zip([str(p) for p in starters + bench],
                             _names(starters + bench, resolver)))
            rows = ([_row(p, names[str(p)], "starter") for p in starters]
                    + [_row(p, names[str(p)], "bench") for p in bench])
            starters_rows = [x for x in rows if x["slot"] == "starter"]
            yet = [x["player"] for x in starters_rows if x["game_state"] == "pre"]
            live = [x["player"] for x in starters_rows if x["game_state"] == "live"]
            rem_each = [round(_still_to_come(x), 1) for x in starters_rows
                        if x["game_state"] in ("pre", "live")]
            # Points already scored plus what is still to come, the same
            # sum win_chance uses. The sum of every starter's pre-game
            # projection ignored points already on the board, so a live
            # week read "projected 129.6 vs 133.0" beside a 77% win
            # estimate for the same side (2026-10-09, BK vs Ry after the
            # Thursday game). Before kickoff the two are equal.
            scored = sum(x["actual"] or 0 for x in starters_rows
                         if x["game_state"] in ("live", "final"))
            unknown = sum(x["projected"] or 0 for x in starters_rows
                          if x["game_state"] is None)
            total = round(scored + sum(rem_each) + unknown, 1)
            # the day each starter still to play takes the field
            # (2026-10-18 audit F2)
            plays = {x["player"]: x["game_day"] for x in starters_rows
                     if x["game_state"] == "pre" and x.get("game_day")}
            return {"players": rows, "projected_total": total,
                    "yet_to_play": yet, "playing_now": live,
                    "yet_to_play_game_day": plays,
                    "remaining_projected": round(sum(rem_each), 1),
                    "_remaining_each": rem_each}

        mine = next((x for x in rosters if str(x.get("owner_id")) == sid), None)
        if not mine:
            return {"status": "empty",
                    "note": "Manager matched but holds no roster — say so."}
        out["manager"] = _owner_label(sid, users_by_id)
        st = mine.get("settings") or {}
        out["record"] = (f"{st.get('wins', 0)}-{st.get('losses', 0)}"
                         + (f"-{st['ties']}" if st.get("ties") else ""))
        out["points_for"] = st.get("fpts", 0)
        out["waiver_budget_used"] = st.get("waiver_budget_used", 0)
        out["roster"] = _lineup(mine)

        # This week's opponent, with their lineup, so a matchup read can
        # be argued player by player rather than total vs total.
        opp = None
        try:
            mus = fetch_matchups(league_id, wk)
            my_m = next((m for m in mus if m.get("roster_id") == mine.get("roster_id")), None)
            if my_m and my_m.get("matchup_id") is not None:
                other = next((m for m in mus
                              if m.get("matchup_id") == my_m.get("matchup_id")
                              and m.get("roster_id") != mine.get("roster_id")), None)
                if other:
                    opp_roster = next((x for x in rosters
                                       if x.get("roster_id") == other.get("roster_id")), None)
                    opp_lineup = _lineup(opp_roster) if opp_roster else None
                    mine_pts = float(my_m.get("points") or 0)
                    opp_pts = float(other.get("points") or 0)
                    # Two labelled sides (2026-10-11 audit: with the
                    # opponent under "matchup" beside a "my_points_so_far",
                    # the answer gave 2Pale Abe's players still to play and
                    # Abe's win chance). Each side carries its own points,
                    # starters left, projected final and win chance.
                    you = {"manager": out["manager"], "points": mine_pts,
                           "still_to_play": out["roster"]["yet_to_play"],
                           "still_to_play_game_day": out["roster"].get("yet_to_play_game_day", {}),
                           "playing_now": out["roster"]["playing_now"]}
                    them = {"manager": _owner_label(
                                roster_owner.get(other.get("roster_id"), ""), users_by_id),
                            "points": opp_pts,
                            "still_to_play": (opp_lineup or {}).get("yet_to_play", []),
                            "still_to_play_game_day": (opp_lineup or {}).get("yet_to_play_game_day", {}),
                            "playing_now": (opp_lineup or {}).get("playing_now", []),
                            "players": (opp_lineup or {}).get("players", [])}
                    opp = {"you": you, "opponent": them}
                    if opp_lineup and proj:
                        mine_pct, opp_pct = win_chance(
                            mine_pts, out["roster"]["_remaining_each"],
                            opp_pts, opp_lineup["_remaining_each"])
                        you["win_chance_pct"], them["win_chance_pct"] = mine_pct, opp_pct
                        # the totals beside the estimate come from the same
                        # points, Sleeper's league-scored matchup points
                        you["projected_final"] = round(
                            mine_pts + sum(out["roster"]["_remaining_each"]), 1)
                        them["projected_final"] = round(
                            opp_pts + sum(opp_lineup["_remaining_each"]), 1)
                        out["roster"]["projected_total"] = you["projected_final"]
                        opp["win_chance_estimate"] = {
                            f"{you['manager']} (you)": mine_pct,
                            f"{them['manager']} (opponent)": opp_pct}
        except Exception as e:
            log.info(f"sleeper matchups failed (non-fatal): {e}")
        out["matchup"] = opp or {
            "note": f"No matchup for week {wk} — the season may not have started."}
        out["roster"].pop("_remaining_each", None)

        rows = []
        for r in rosters:
            s2 = r.get("settings") or {}
            rows.append({
                "manager": _owner_label(str(r.get("owner_id")), users_by_id),
                "record": f"{s2.get('wins', 0)}-{s2.get('losses', 0)}",
                "points_for": s2.get("fpts", 0),
            })
        rows.sort(key=lambda x: (-int(x["record"].split("-")[0]),
                                 -float(x["points_for"] or 0)))
        out["standings"] = rows
        _records_through(out, rosters)
        out["note"] = (
            "Everything about this manager's week. Analyse from it: "
            "start/sit is bench vs starter at an eligible slot, the "
            "matchup is lineup vs lineup, the standings give the stakes. "
            "matchup.you is the asker's side and matchup.opponent the other "
            "manager's, each with its own points, still_to_play, "
            "playing_now, projected_final and win_chance_pct: a player "
            "listed under opponent is never the asker's, and each side's "
            "percentage is its own. "
            "Each player carries projected, actual (points so far) and "
            "game_state (pre, live, final); yet_to_play NAMES the starters "
            "whose game has not started, playing_now the ones whose game is "
            "in progress and still scoring, and remaining_projected is what "
            "is still on the board, for both sides. Use those names: never "
            "say 'depending on who is left' when the list is right here, "
            "and never say a side has no one left while playing_now names "
            "someone. still_to_play_game_day gives the day each of those "
            "players takes the field; name a game day only from it. "
            "win_chance_pct is the bot's own estimate "
            "from points and projections; call it that, never Sleeper's or "
            "Kalshi's Win%, which no API exposes. Projections "
            "missing (null) means the endpoint was down; say so rather "
            "than inventing numbers. Draft, transactions and trending are "
            "separate topics."
        )

    elif topic == "transactions":
        txs = []
        for w in {wk, max(1, wk - 1)}:
            try:
                txs.extend(fetch_transactions(league_id, w))
            except Exception as e:
                log.info(f"sleeper transactions week {w} failed: {e}")
        txs.sort(key=lambda t: t.get("created") or 0, reverse=True)
        rendered = []
        for t in txs[:20]:
            adds = t.get("adds") or {}
            drops = t.get("drops") or {}
            add_names = _names(list(adds.keys()), resolver)
            drop_names = _names(list(drops.keys()), resolver)
            actors = [
                _owner_label(roster_owner.get(rid, ""), users_by_id)
                for rid in (t.get("roster_ids") or [])
            ]
            faab = sum(
                (b.get("amount") or 0)
                for b in (t.get("waiver_budget") or [])
            )
            rendered.append({
                "type": t.get("type"),
                "status": t.get("status"),
                "managers": actors,
                "adds": add_names,
                "drops": drop_names,
                **({"faab_spent": faab} if faab else {}),
            })
        out["transactions"] = rendered
        if not rendered:
            out["note"] = (
                "No transactions found for this window. Say so; do NOT "
                "invent trades or waiver moves."
            )

    elif topic == "draft":
        picks = []
        try:
            draft_id = str(league.get("draft_id") or "")
            picks = fetch_draft_picks(draft_id) if draft_id else []
        except Exception as e:
            log.info(f"sleeper draft picks fetch failed: {e}")
        rendered = []
        for p in picks:
            meta = p.get("metadata") or {}
            nm = (
                f"{meta.get('first_name', '')} "
                f"{meta.get('last_name', '')}".strip()
                or _name1(p.get("player_id"), resolver)
            )
            rendered.append({
                "pick": f"{p.get('round')}.{p.get('pick_no')}",
                "player": f"{nm} ({meta.get('position', '?')})",
                "manager": _owner_label(
                    str(p.get("picked_by") or ""), users_by_id),
            })
        out["picks"] = rendered
        # Grouped view (2026-08-23): report-card asks need rosters, and
        # reassembling 180 flat picks in-context invites cross-team
        # attribution errors. Same data, pre-grouped.
        by_mgr: dict[str, list] = {}
        for r in rendered:
            by_mgr.setdefault(r["manager"], []).append(
                f"{r['pick']} {r['player']}")
        out["rosters_by_manager"] = by_mgr
        if not rendered:
            out["note"] = (
                f"Draft has no picks yet (league status: "
                f"{league.get('status')}). Say so; do NOT invent picks."
            )

    elif topic == "trending":
        out["trending_adds"] = [
            {"player": _name1(t.get("player_id"), resolver),
             "adds": t.get("count")}
            for t in fetch_trending("add")
        ]
        out["trending_drops"] = [
            {"player": _name1(t.get("player_id"), resolver),
             "drops": t.get("count")}
            for t in fetch_trending("drop")
        ]
        out["scope"] = "all of Sleeper (not just this league)"

    elif topic == "stats":
        # Results, and the projection beside them so the answer can say
        # who beat their number rather than just who scored.
        stats = fetch_weekly_stats(season, wk) if season else {}
        if not stats:
            return {
                "status": "empty",
                "note": (
                    "Weekly stats are unavailable (unofficial endpoint). "
                    "Say the data isn't available — do NOT invent points "
                    "scored."
                ),
            }
        proj = fetch_projections(season, wk) if season else {}
        sid = _resolve_member(member or "", users_by_id)
        slot_of: dict[str, str] = {}
        if sid:
            r = next(
                (x for x in rosters if str(x.get("owner_id")) == sid), None)
            starters = (r.get("starters") or []) if r else []
            bench = [p for p in ((r.get("players") or []) if r else [])
                     if p not in starters]
            ids = list(starters) + bench
            slot_of = {**{str(p): "starter" for p in starters},
                       **{str(p): "bench" for p in bench}}
            out["manager"] = _owner_label(sid, users_by_id)
            out["note"] = (
                "actual points scored in week %s, with the projection "
                "beside each so the answer can name who beat or missed "
                "their number. A player who did not play shows 0.0." % wk
            )
        else:
            # No member named: the week's top scorers league-wide, which
            # is what a question about a player in someone else's league
            # (or a screenshot) needs.
            ids = sorted(
                stats, key=lambda k: (stats[k] or {}).get("pts_ppr") or 0,
                reverse=True,
            )[:15]
            out["note"] = (
                "top scorers across the NFL in week %s, not only this "
                "league's rosters." % wk
            )
        names = _names(ids, resolver)
        out["actual_ppr"] = [
            {"player": n,
             "pts": round((stats.get(str(i)) or {}).get("pts_ppr") or 0, 1),
             "projected": round(
                 (proj.get(str(i)) or {}).get("pts_ppr") or 0, 1),
             **({"slot": slot_of[str(i)]} if str(i) in slot_of else {})}
            for i, n in zip(ids, names)
        ]

    elif topic == "projections":
        proj = fetch_projections(season, wk) if season else {}
        if not proj:
            return {
                "status": "empty",
                "note": (
                    "Projections are unavailable (unofficial endpoint). "
                    "Say the data isn't available — do NOT invent "
                    "projected points."
                ),
            }
        named = _players_named(players, rosters, resolver) if players else []
        if named:
            # The players the question named, wherever they are rostered
            # (2026-10-11 audit: "Michael Wilson is the better pick for
            # DeepFried instead of Odunze?" got the league's top 15, which
            # held neither, and the answer was written from memory).
            out["players_asked"] = [
                {"player": label,
                 "pts": round((proj.get(pid) or {}).get("pts_ppr") or 0, 1),
                 "has_projection": bool((proj.get(pid) or {}).get("pts_ppr")),
                 "manager": _owner_label(owner, users_by_id),
                 "slot": slot}
                for pid, label, owner, slot in named]
            out["note"] = (
                "players_asked are the players the question named, with "
                "this week's projection and who has them. has_projection "
                "false means no projection this week (out, injured or on "
                "bye): say that, never guess a number. A start/sit answer "
                "compares these projections; injuries, targets, ranks and "
                "matchups not in this payload are not stated.")
            out["status"] = "ok"
            return out
        if players:
            return {"status": "empty",
                    "note": "The question names no rostered player. A start/sit "
                            "answer about the asker's own team uses the "
                            "situation payload's roster projections."}
        sid = _resolve_member(member or "", users_by_id)
        slot_of: dict[str, str] = {}
        if sid:
            r = next(
                (x for x in rosters if str(x.get("owner_id")) == sid), None)
            starters = (r.get("starters") or []) if r else []
            # Bench too, or "who should I start" has nothing to compare
            # and the answer is a recital of the lineup already set
            # (2026-09-03, the screenshot with ten arrows and no words).
            bench = [p for p in ((r.get("players") or []) if r else [])
                     if p not in starters]
            ids = list(starters) + bench
            slot_of = {**{str(p): "starter" for p in starters},
                       **{str(p): "bench" for p in bench}}
            out["manager"] = _owner_label(sid, users_by_id)
            out["note"] = (
                "starters are the lineup as currently set on Sleeper; "
                "bench is everyone else on the roster. A start/sit answer "
                "names the swaps where a bench player projects higher at "
                "a slot he is eligible for, and says so when the lineup "
                "is already optimal."
            )
        else:
            ids = sorted(
                proj, key=lambda k: (proj[k] or {}).get("pts_ppr") or 0,
                reverse=True,
            )[:15]
        names = _names(ids, resolver)
        out["projected_ppr"] = [
            {"player": n,
             "pts": round((proj.get(str(i)) or {}).get("pts_ppr") or 0, 1),
             **({"slot": slot_of[str(i)]} if str(i) in slot_of else {})}
            for i, n in zip(ids, names)
        ]

    out["status"] = "ok"
    return out
