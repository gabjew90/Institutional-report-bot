"""The /ask tool layer: declarations (`_build_*_tool`) and executors
(`_execute_*`) for every function Gemini can call, plus the small helpers
only they use.

Extracted verbatim from discord_bot/bot.py on 2026-09-01 (review P2:
bot.py was 10.9k lines and this block was 2.1k of it). bot.py re-imports
every name here, so `bot._execute_x` still resolves for call sites, tests
and smokes. Routing text lives in discord_bot/tool_docs.py.
"""
from config import settings
from datetime import datetime, timedelta, timezone
from discord_bot.tool_docs import TOOL_DOCS as _TOOL_DOCS
import world_context as _wc
import asyncio
import data_access
import db
import discord
import logging
import pytz
import re
import time

log = logging.getLogger(__name__)


_CHAT_SEARCH_RESULT_LIMIT = 20


# Time-window queries return more rows because the asker wants
# coverage of an entire span, not just keyword matches. 200 caps
# the embed size at ~16k chars even on a busy channel hour.
_CHAT_TIME_WINDOW_RESULT_LIMIT = 200


def _build_chat_search_tool():
    """Construct the search_chat_messages FunctionDeclaration for the
    Gemini tools list. Lazy because google.genai.types import is heavy
    and we don't want module-load side effects."""
    from google.genai import types
    return types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="search_chat_messages",
                description=_TOOL_DOCS["search_chat_messages"] + (
                    "Search this Discord server's chat history. Two "
                    "shapes:\n"
                    "(A) KEYWORD search — pass `keyword` (and optionally "
                    "`days`, `username`, `channel_name`). Returns "
                    "matching messages within the trailing `days`-day "
                    "window. Use for 'what did kloh say about TSLA' or "
                    "'has BK ever mentioned QQQ'.\n"
                    "(B) TIME-WINDOW retrieval — pass `start_iso` AND "
                    "`end_iso` (and optionally `channel_name`), leave "
                    "`keyword` empty. Returns up to 200 messages "
                    "posted between those two UTC timestamps. Use for "
                    "'what was discussed between 5-9pm EST', 'summarize "
                    "the last hour of chat', 'recap this afternoon's "
                    "conversation'. You compute start_iso and end_iso "
                    "yourself by reading CURRENT TIME from the system "
                    "header (in UTC), converting any user-stated local "
                    "times accordingly, and formatting as ISO-8601 "
                    "(2026-05-31T22:00:00Z).\n"
                    "(C) USER / CHANNEL retrieval — pass `username` "
                    "OR `channel_name` (no `keyword`, no `start_iso`/"
                    "`end_iso`). Returns recent messages from that "
                    "user or in that channel within the trailing "
                    "`days` window (default 30, max 180). Use for "
                    "'what has Kyle been crying about today' / "
                    "'recap recent messages in #stonks-yapping' — "
                    "questions about a person or channel's recent "
                    "activity that don't have a specific keyword.\n"
                    "Use this ONLY when the asker references something "
                    "not already visible in your pre-injected context "
                    "(Recent channel chat covers only ~50 msgs / 24h of "
                    "THIS channel). Do NOT call for current events that "
                    "need Google Search."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "keyword": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "Shape A. Substring to match "
                                "(case-insensitive) against message "
                                "content AND OCR'd image text. Be "
                                "SPECIFIC — 'CRWV' or 'powell speech', "
                                "not generic words like 'the' or 'stock'. "
                                "Leave empty for shape B."
                            ),
                        ),
                        "days": types.Schema(
                            type=types.Type.INTEGER,
                            description=(
                                "Shape A. How many days back to search "
                                "for the keyword. Default 30. Hard cap "
                                "180 (chat retention window). Ignored "
                                "when start_iso/end_iso are set."
                            ),
                        ),
                        "username": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "Optional. Scope to this user's "
                                "messages only (use their Discord "
                                "username, not display name)."
                            ),
                        ),
                        "channel_name": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "Optional. Scope to a specific channel "
                                "name (e.g. '💬-stonks-yapping-💬'). "
                                "If unset on a time-window query, "
                                "returns chat across ALL ingested "
                                "channels."
                            ),
                        ),
                        "start_iso": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "Shape B. UTC ISO-8601 start of the "
                                "time window (e.g. "
                                "'2026-05-31T22:00:00Z' for 22:00 UTC "
                                "= 5pm EST). When set together with "
                                "end_iso, returns all messages in the "
                                "window (no keyword filter unless one "
                                "is also passed). YOU compute the UTC "
                                "value from CURRENT TIME in the system "
                                "header + the user's stated local time."
                            ),
                        ),
                        "end_iso": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "Shape B. UTC ISO-8601 end of the time "
                                "window. Must be later than start_iso. "
                                "See start_iso for the conversion rule."
                            ),
                        ),
                    },
                ),
            ),
        ],
    )


async def _execute_chat_search(args: dict) -> dict:
    """Run the search_chat_messages tool call against the local DB.
    Returns a dict shaped for Gemini's function_response part.

    Two shapes accepted (see tool description in _build_chat_search_tool):
      (A) keyword search — keyword required, trailing days window
      (B) time-window retrieval — start_iso AND end_iso required,
          keyword optional. Returns more rows (200 vs 20) since the
          asker wants window coverage rather than match density.
    """
    keyword = (args.get("keyword") or "").strip()
    start_iso = (args.get("start_iso") or "").strip() or None
    end_iso = (args.get("end_iso") or "").strip() or None
    has_window = bool(start_iso) and bool(end_iso)
    # Extract username + channel_name early so the shape-C validation
    # below can check them (was extracted later; moved up here).
    username = (args.get("username") or "").strip() or None
    channel_name = (args.get("channel_name") or "").strip() or None

    # Accept three shapes:
    #   A: keyword (optionally + username/channel/days) — keyword search
    #   B: start_iso + end_iso (optionally + keyword/channel) — time window
    #   C: username OR channel_name (no keyword, no window) — recent
    #      messages filtered by user or channel. Closes the "what has
    #      Kyle been crying about today" gap that needed keyword-invention
    #      before.
    if not keyword and not has_window and not username and not channel_name:
        return {
            "status": "error",
            "error": (
                "Provide at least one of: `keyword` (shape A), BOTH "
                "`start_iso` AND `end_iso` (shape B), or `username`/"
                "`channel_name` (shape C — recent messages by user / "
                "in channel)."
            ),
            "matches": [],
        }

    days = args.get("days") or 30
    try:
        days = max(1, min(180, int(days)))
    except (TypeError, ValueError):
        days = 30

    # Validate ISO timestamps shape so the tool can return a clean
    # error instead of leaking the SQL/parse error to the model. Accepts
    # the common Z-suffix form ('2026-05-31T22:00:00Z') and the
    # numeric-offset form ('2026-05-31T22:00:00+00:00').
    if has_window:
        from datetime import datetime as _dt
        for label, val in (("start_iso", start_iso), ("end_iso", end_iso)):
            try:
                # SQLite text-comparison only needs a stable ISO prefix;
                # explicit parse here is for validation feedback to the
                # model.
                _dt.fromisoformat(val.replace("Z", "+00:00"))
            except (ValueError, AttributeError):
                return {
                    "error": (
                        f"{label}={val!r} is not a valid ISO-8601 "
                        f"timestamp. Use UTC like "
                        f"'2026-05-31T22:00:00Z' or "
                        f"'2026-05-31T22:00:00+00:00'."
                    ),
                    "matches": [],
                }
        # SQLite chat_messages.posted_at is stored as ISO text. SQLite
        # text comparison treats Z-suffix and +00:00 differently from
        # each other and from the space-separator form. Normalize the
        # window bounds to the same shape as stored rows.
        from db import _normalize_ts
        start_iso = _normalize_ts(start_iso)
        end_iso = _normalize_ts(end_iso)
        limit = _CHAT_TIME_WINDOW_RESULT_LIMIT
    else:
        limit = _CHAT_SEARCH_RESULT_LIMIT

    # Compute the actual window bounds we queried so the response can
    # report them. Shape B already has start_iso/end_iso; shapes A and C
    # use a trailing `days` window we synthesize here so the model can
    # phrase "in the last N days from X to Y".
    from datetime import datetime as _dt2, timedelta as _td2, timezone as _tz2
    as_of_dt = _dt2.now(_tz2.utc)
    if has_window:
        window_start = start_iso
        window_end = end_iso
    else:
        window_end = as_of_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        window_start = (as_of_dt - _td2(days=days)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    try:
        rows = await asyncio.to_thread(
            db.search_chat_messages_for_ask,
            keyword=keyword or None,
            days=days,
            username=username,
            channel_name=channel_name,
            start_iso=start_iso,
            end_iso=end_iso,
            limit=limit,
        )
    except Exception as e:
        log.warning(f"search_chat_messages tool exec failed: {e}")
        return {
            "status": "error",
            "error": str(e)[:200],
            "matches": [],
            "window_start": window_start,
            "window_end": window_end,
        }

    # Time-window queries return newest-first per SQL; flip to
    # chronological for the model (easier to summarize a window
    # in order).
    if has_window:
        rows = list(reversed(rows))

    matches = [
        {
            "author": (
                r.get("author_display") or r.get("author_username") or "?"
            ),
            "username": r.get("author_username") or "",
            "channel": r.get("channel_name") or "",
            "timestamp": (r.get("posted_at") or "")[:16],
            "content": ((r.get("content") or "") + (
                f" [IMAGE-OCR: {r['image_ocr_text'][:200]}]"
                if r.get("image_ocr_text") else ""
            ))[:400],
        }
        for r in rows
    ]
    # Total-size cap (2026-06-10): a 200-row time-window result at
    # ~500 chars/row serializes to ~100KB inside ONE tool response —
    # blowing the context window for subsequent rounds. Cap the
    # serialized total at ~12KB by dropping the OLDEST rows; record how many
    # were dropped so the model can say "showing the most recent N of M".
    # A window query is chronological by now, so it walks from the end: it
    # used to keep the oldest rows and drop the newest (found 2026-11-02).
    _CHAT_RESULT_MAX_CHARS = 12_000
    truncated_from = None
    serialized = sum(len(str(m)) for m in matches)
    if serialized > _CHAT_RESULT_MAX_CHARS and len(matches) > 1:
        truncated_from = len(matches)
        running = 0
        kept: list[dict] = []
        for m in (reversed(matches) if has_window else matches):
            running += len(str(m))
            if running > _CHAT_RESULT_MAX_CHARS:
                break
            kept.append(m)
        if has_window:
            kept.reverse()
        matches = kept or (matches[-1:] if has_window else matches[:1])
    if has_window:
        log.info(
            f"chat_search tool (window): {start_iso} → {end_iso} "
            f"channel={channel_name!r} username={username!r} "
            f"keyword={keyword!r} → {len(matches)} rows"
        )
    else:
        log.info(
            f"chat_search tool (keyword): keyword={keyword!r} days={days} "
            f"username={username!r} channel={channel_name!r} → "
            f"{len(matches)} matches"
        )
    result = {
        "status": "ok" if matches else "empty",
        "matches": matches,
        "count": len(matches),
        "window_start": window_start,
        "window_end": window_end,
        # Empty is a RESULT, not a shrug (2026-08-19: an empty lookup on
        # the fantasy channel was followed by 12 invented per-member
        # verdicts — the model treated no-rows the same as no-call and
        # fell back to profile priors). Tell it explicitly what an empty
        # result obligates.
        **({} if matches else {"note": (
            "No messages matched these filters. If your answer depends "
            "on this lookup, SAY the search came back empty — do NOT "
            "invent chat content, takes, or behavior you did not "
            "retrieve. Consider retrying with a different keyword or a "
            "wider window before giving up."
        )}),
        "filters": {
            "keyword": keyword or None,
            "days": days if not has_window else None,
            "username": username,
            "channel_name": channel_name,
            "start_iso": start_iso,
            "end_iso": end_iso,
        },
    }
    if truncated_from is not None:
        result["truncated"] = (
            f"showing the {len(matches)} most recent of {truncated_from} "
            f"matches (size cap) — narrow the window or add a keyword "
            f"for the rest"
        )
    return result


def _build_user_profile_tool():
    """FunctionDeclaration for `lookup_user_profile`. Unifies the three
    modes from the legacy `lookup_user_profile` tool and adds an
    `include_profile` flag that returns the full WHO'S TALKING dossier
    on top of rank + rationales.

    Anchors (exactly one required):
      - username: specific user
      - metric: "trader" | "racism" — leaderboard or rank_position lookup
      - metric + rank_position: the ONE user at that rank position

    include_profile=True: also include the user's full profile_text
    (Personality + Voice + Retarded Takes + Recent Personal Life +
    Recent Trades). Rejected in leaderboard mode (5 dossiers too big).
    """
    from google.genai import types
    return types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="lookup_user_profile",
                description=_TOOL_DOCS["lookup_user_profile"] + (
                    "Look up rank + optional full profile for a "
                    "Discord room member. Three anchor shapes "
                    "(use EXACTLY one):\n"
                    "(a) `username` set → returns that user's "
                    "trader-rank and racism-rank, each with evidence. "
                    "Use when asker names a specific user.\n"
                    "(b) `metric` ('trader' or 'racism') + "
                    "`rank_position` (positive integer, no upper "
                    "cap) → returns the ONE user at that rank. Use "
                    "for 'who's #N' questions.\n"
                    "(c) `metric` set with no rank_position → "
                    "returns the TOP 5 leaderboard. Use for "
                    "leaderboard-style asks ('top 5 traders', "
                    "'who's the most racist'). Only these two rankings "
                    "exist: a metric call for anything else ('most "
                    "annoying', 'most gay') is refused.\n"
                    "Set `include_profile=true` on (a) or (b) to also "
                    "return the user's full personality dossier "
                    "(Personality + Voice + Retarded Takes + Recent "
                    "Personal Life). Use when the question needs "
                    "personality / voice / personal context. Rejected "
                    "in leaderboard mode (5 dossiers too big).\n"
                    "Add from_bottom=true with rank_position to count "
                    "from the worst end ('worst trader' → "
                    "rank_position=1, from_bottom=true).\n"
                    "Never quote raw 0-100 scores."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "username": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "Discord username (lowercase, no @). "
                                "Mode (a). Mutually exclusive with metric."
                            ),
                        ),
                        "metric": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "'trader' or 'racism'. Modes (b) and (c). "
                                "Mutually exclusive with username."
                            ),
                        ),
                        "rank_position": types.Schema(
                            type=types.Type.INTEGER,
                            description=(
                                "1-based rank position (any N — no cap). "
                                "Used with metric for mode (b)."
                            ),
                        ),
                        "include_profile": types.Schema(
                            type=types.Type.BOOLEAN,
                            description=(
                                "When true, also return the user's full "
                                "profile dossier. Rejected in mode (c)."
                            ),
                        ),
                        "from_bottom": types.Schema(
                            type=types.Type.BOOLEAN,
                            description=(
                                "Used with rank_position. When true, "
                                "rank_position counts from the worst "
                                "end. Ignored without rank_position."
                            ),
                        ),
                        "top_n": types.Schema(
                            type=types.Type.INTEGER,
                            description=(
                                "Leaderboard mode (c) only: number of "
                                "users to return when the asker names a "
                                "size ('top 10'). Default 5, max 10."
                            ),
                        ),
                    },
                ),
            ),
        ],
    )


async def _execute_user_profile(args: dict) -> dict:
    """Run the lookup_user_profile tool call.

    Validates anchor exclusivity, delegates rank lookup to
    db.lookup_user_ranks (same query the legacy tool used), then
    optionally enriches each returned user with their full profile
    dossier via db.format_user_profiles_for_context.
    """
    username = (args.get("username") or "").strip() or None
    metric_raw = args.get("metric")
    metric = (metric_raw or "").strip() or None if metric_raw is not None else None
    rank_position = args.get("rank_position")
    include_profile = bool(args.get("include_profile"))
    from_bottom = bool(args.get("from_bottom"))

    # Top-level freshness stamp — when this tool call ran. Per-user
    # `updated_at` (when their profile was last refreshed) is filled in
    # below, after we have user_ids.
    from datetime import datetime as _dt2, timezone as _tz2
    as_of = _dt2.now(_tz2.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Validation: exactly one anchor.
    if username and metric:
        return {
            "status": "error",
            "as_of": as_of,
            "error": (
                "Provide exactly one anchor: either `username` "
                "(specific user), or `metric` ('trader'/'racism') "
                "with optional `rank_position`."
            ),
            "users": [],
        }
    if not username and not metric:
        return {
            "status": "error",
            "as_of": as_of,
            "error": (
                "Must provide either `username` (single user), or "
                "`metric` ('trader' / 'racism'), optionally with "
                "`rank_position` for a specific #N lookup."
            ),
            "users": [],
        }

    # Leaderboard mode rejects include_profile (5 dossiers too big).
    if metric and rank_position is None and include_profile:
        return {
            "status": "error",
            "as_of": as_of,
            "error": (
                "include_profile is not supported in leaderboard mode "
                "(5 dossiers is too large). Ask for a specific user "
                "with `username=<...>, include_profile=true` instead, "
                "or for a single ranked user via `metric=<...>, "
                "rank_position=N, include_profile=true`."
            ),
            "users": [],
        }

    try:
        # Leaderboard size: honor the asked-for N, default 5, hard cap
        # 10 (2026-07-29 — kyle asked "top 10", got a silent 5; the
        # full-roster blast radius still argues for a ceiling).
        # rank_position mode has no cap on N.
        try:
            _top_n = int(args.get("top_n") or 5)
        except Exception:
            _top_n = 5
        _top_n = max(1, min(10, _top_n))
        result = await asyncio.to_thread(
            db.lookup_user_ranks,
            username=username,
            metric=metric,
            rank_position=rank_position,
            top_n=_top_n,
            from_bottom=from_bottom,
        )
    except Exception as e:
        log.warning(f"lookup_user_profile rank lookup failed: {e}")
        return {
            "status": "error",
            "as_of": as_of,
            "error": f"rank lookup failed: {type(e).__name__}: {e}",
            "users": [],
        }

    if "error" in result:
        # Username miss / rank-position OOB / metric-invalid — query
        # ran cleanly, just no row matched. Tag as not_found so the
        # model says "no data" rather than fabricating, but
        # distinguishably from a true runtime error.
        result["status"] = "not_found"
        result["as_of"] = as_of
        return result

    # Per-user updated_at: when each profile row was last refreshed.
    # Lets the model say "as of 2 days ago" when a profile is stale
    # instead of treating everything as current.
    if result.get("users"):
        try:
            uids = [
                int(u["user_id"]) for u in result["users"]
                if u.get("user_id") is not None
            ]
            if uids:
                placeholders = ",".join("?" * len(uids))

                def _updated_rows():
                    return db.get_connection().execute(
                        f"SELECT user_id, updated_at FROM user_profiles "
                        f"WHERE user_id IN ({placeholders})",
                        uids,
                    ).fetchall()
                rows = await asyncio.to_thread(_updated_rows)
                updated_map = {
                    int(r["user_id"]): r["updated_at"] for r in rows
                }
                for u in result["users"]:
                    uid = u.get("user_id")
                    if uid is not None:
                        u["updated_at"] = updated_map.get(int(uid))
        except Exception as e:
            log.warning(f"lookup_user_profile updated_at enrich failed: {e}")

    # If include_profile=True, enrich each returned user with their
    # full dossier. format_user_profiles_for_context handles missing
    # profiles gracefully (returns "" for users without a profile row).
    if include_profile and result.get("users"):
        for user in result["users"]:
            uid = user.get("user_id")
            if not uid:
                continue
            try:
                dossier = await asyncio.to_thread(
                    db.format_user_profiles_for_context, [int(uid)])
            except Exception as e:
                log.warning(
                    f"lookup_user_profile dossier fetch failed for user_id={uid}: {e}"
                )
                dossier = ""
            user["profile_text"] = (dossier or "").strip()

    result["status"] = "ok" if result.get("users") else "empty"
    result["as_of"] = as_of
    log.info(
        f"user_profile tool: username={username!r} metric={metric!r} "
        f"rank_position={rank_position!r} include_profile={include_profile} "
        f"→ mode={result.get('mode')} count={result.get('count')} "
        f"status={result.get('status')}"
    )
    return result


def _build_trade_log_tool():
    """FunctionDeclaration for `lookup_trade_log`. Works for two anchors:

    - `caller`: a registered analyst caller (e.g. 'abe', 'bankerkyle').
      Queries analyst_trades caller-mode rows. High fidelity — daily
      cron stitches open/close pairs. Returns ONLY the log data.

    - `username`: any Discord username. Resolves to user_id and pulls
      the 'Recent trades' section from that user's profile. Member-mode
      data quality — no per-trade stitching.

    Exactly one anchor must be provided. `kind` ∈ {open, recent, tally, all}
    slices the response on the caller path. `days` overrides defaults
    (7 for kind=recent, 30 for kind=tally; ignored for kind=open).
    """
    from google.genai import types
    return types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="lookup_trade_log",
                description=_TOOL_DOCS["lookup_trade_log"] + (
                    "Look up trade history. Two anchors (use EXACTLY one):\n"
                    "(a) `caller`: registered analyst caller name "
                    "('abe', 'bankerkyle', ...). Returns structured "
                    "trade log with daily-cron-stitched W/L. Use for "
                    "Abe / BK specifically — their data is high "
                    "fidelity.\n"
                    "(b) `username`: any other Discord username. "
                    "Returns the user's 'Recent trades' snippet from "
                    "their profile. Member-mode fidelity (no W/L "
                    "stitching). Use for non-caller users.\n"
                    "`kind` ∈ {'open','recent','tally','all'} (default "
                    "'all'). 'open' = current open positions only. "
                    "'recent' = last N days of trade events. 'tally' = "
                    "W/L summary. 'all' = everything.\n"
                    "`days` overrides defaults (7 for kind=recent, 30 "
                    "for kind=tally; ignored for kind=open / kind=all).\n"
                    "(c) `scope`: 'room' for every channel, or 'channel' "
                    "with `channel` (\"member alerts\", \"kyle alerts\", "
                    "\"gain loss porn\"), with no caller and no username. "
                    "Returns `record_lines`: wins, losses, positions that "
                    "expired with no exit posted and both win rates, counted "
                    "in code. `contract_type` ('call' | 'put') and `ticker` "
                    "narrow it; `days` up to 45."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "caller": types.Schema(
                            type=types.Type.STRING,
                            description="Registered caller: 'abe', 'bankerkyle', ...",
                        ),
                        "username": types.Schema(
                            type=types.Type.STRING,
                            description="Any other Discord username.",
                        ),
                        "kind": types.Schema(
                            type=types.Type.STRING,
                            description="open | recent | tally | all (default all)",
                        ),
                        "days": types.Schema(
                            type=types.Type.INTEGER,
                            description="Window override in days (1..180).",
                        ),
                        "scope": types.Schema(
                            type=types.Type.STRING,
                            description="room | channel: the record of every channel or of one.",
                        ),
                        "channel": types.Schema(
                            type=types.Type.STRING,
                            description="With scope=channel: the channel as the room names it.",
                        ),
                        "contract_type": types.Schema(
                            type=types.Type.STRING,
                            description="With scope: call | put.",
                        ),
                        "ticker": types.Schema(
                            type=types.Type.STRING,
                            description="With scope: one symbol.",
                        ),
                    },
                ),
            )
        ]
    )


async def _execute_trade_log(args: dict) -> dict:
    """Run the lookup_trade_log tool call.

    Caller path: queries db.format_analyst_trades_for_context with the
    requested kind, returns the rendered block.

    Username path: resolves username → user_id, pulls the Recent trades
    snippet from the user's profile. (Member-mode rows in analyst_trades
    are not joined in v1; defer until QC shows it's worth the SQL
    layer change.)
    """
    caller = (args.get("caller") or "").strip() or None
    username = (args.get("username") or "").strip() or None
    kind = (args.get("kind") or "all").strip().lower()
    days_arg = args.get("days")

    # Freshness stamp on every response shape — top-level. Caller path
    # also gets window_days, username path also gets profile_updated_at
    # (since member fidelity = whatever was true at profile-refresh
    # time, not now).
    from datetime import datetime as _dt2, timezone as _tz2
    as_of = _dt2.now(_tz2.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # --- ROOM OR CHANNEL RECORD ---
    # Counted and worded in code (discord_bot/trade_tally.py, 2026-11-20):
    # "returns on puts this month" had been answered from the model's own
    # SQL, which counted rows.
    scope = (args.get("scope") or "").strip().lower()
    if scope in ("room", "channel"):
        from discord_bot import trade_tally as _tt
        try:
            spec = _tt.spec_for(scope=scope, channel=args.get("channel"),
                                contract_type=args.get("contract_type"),
                                ticker=args.get("ticker"),
                                days=int(days_arg) if days_arg else None)
            res = await asyncio.to_thread(_tt.run, spec, None, None) if spec else None
            record = _tt.lines(res) if res else []
        except Exception as e:
            log.warning(f"lookup_trade_log record path failed: {e}")
            return {"status": "error", "as_of": as_of, "error": f"{type(e).__name__}: {e}"}
        if not record:
            return {"status": "not_found", "as_of": as_of,
                    "error": f"no channel the bot reads matches {args.get('channel')!r}."}
        return {"status": "ok", "as_of": as_of, "anchor": {"type": scope},
                "data_quality": "member", "record_lines": record,
                "note": ("Counted in code from the trade log. Give these figures as written. "
                         "Never count wins or compute a win rate yourself.")}

    # Validation: anchor exclusivity.
    if caller and username:
        return {
            "status": "error",
            "as_of": as_of,
            "error": (
                "Provide exactly one of `caller` or `username` "
                "(got both)."
            ),
        }
    if not caller and not username:
        return {
            "status": "error",
            "as_of": as_of,
            "error": (
                "Provide exactly one of `caller` (registered "
                "analyst — 'abe', 'bankerkyle', ...) or `username` "
                "(any other Discord username)."
            ),
        }
    if kind not in ("all", "open", "recent", "tally"):
        return {
            "status": "error",
            "as_of": as_of,
            "error": f"`kind` must be one of: all, open, recent, tally; got {kind!r}.",
        }

    # Default windows per kind.
    if kind == "recent":
        days = int(days_arg) if days_arg else 7
    elif kind == "tally":
        days = int(days_arg) if days_arg else 30
    else:
        days = 7  # placeholder for kind=open/all (ignored by the formatter)
    days = max(1, min(180, days))

    # --- CALLER ANCHOR ---
    if caller:
        # Resolve display name from the configured caller registry.
        display = None
        try:
            for c in settings.resolve_analyst_callers():
                if c.get("name", "").lower() == caller.lower():
                    display = c.get("display") or caller.title()
                    break
        except Exception as e:
            log.warning(f"lookup_trade_log caller registry lookup failed: {e}")
        display = display or caller.title()
        try:
            text = await asyncio.to_thread(
                db.format_analyst_trades_for_context,
                hours=days * 24,
                caller=caller.lower(),
                display=display,
                tracking_mode="caller",
                kind=kind,
            )
        except ValueError as e:
            # ValueError = malformed arg / unknown caller — clean
            # failure mode, not a runtime crash. Tag not_found so the
            # model says "couldn't find that caller" cleanly.
            return {
                "status": "not_found",
                "as_of": as_of,
                "window_days": days,
                "error": str(e),
            }
        except Exception as e:
            log.warning(f"lookup_trade_log caller path failed: {e}")
            return {
                "status": "error",
                "as_of": as_of,
                "window_days": days,
                "error": f"{type(e).__name__}: {e}",
            }
        if not text:
            return {
                "status": "empty",
                "as_of": as_of,
                "window_days": days,
                "anchor": {"type": "caller", "name": caller},
                "kind": kind,
                "data_quality": "caller",
            }
        return {
            "status": "ok",
            "as_of": as_of,
            "window_days": days,
            "anchor": {"type": "caller", "name": caller, "display": display},
            "kind": kind,
            "data_quality": "caller",
            "trades_text": text,
        }

    # --- USERNAME ANCHOR ---
    try:
        user_id = await asyncio.to_thread(db.resolve_username_to_user_id, username)
    except Exception as e:
        log.warning(f"lookup_trade_log resolve_username_to_user_id failed: {e}")
        return {
            "status": "error",
            "as_of": as_of,
            "window_days": days,
            "error": f"{type(e).__name__}: {e}",
        }
    if user_id is None:
        return {
            "status": "not_found",
            "as_of": as_of,
            "window_days": days,
            "error": f"username {username!r} not found in profiles or chat history.",
        }

    # profile_updated_at: when this user's profile (the source of the
    # Recent trades section) was last refreshed. Stale-snapshot hint.
    profile_updated_at = None
    try:
        row = await asyncio.to_thread(
            lambda: db.get_connection().execute(
                "SELECT updated_at FROM user_profiles WHERE user_id = ?",
                (int(user_id),),
            ).fetchone())
        if row:
            profile_updated_at = row["updated_at"]
    except Exception as e:
        log.warning(f"lookup_trade_log profile_updated_at fetch failed: {e}")

    try:
        profile_snippet = await asyncio.to_thread(
            db.get_user_profile_recent_trades_section, user_id)
    except Exception as e:
        log.warning(f"lookup_trade_log profile snippet fetch failed: {e}")
        return {
            "status": "error",
            "as_of": as_of,
            "window_days": days,
            "profile_updated_at": profile_updated_at,
            "anchor": {"type": "username", "name": username, "user_id": user_id},
            "kind": kind,
            "data_quality": "member",
            "error": f"{type(e).__name__}: {e}",
        }
    # Chat-stated trades — the member's own recent messages that read as
    # trade calls. Most of the room trades by TALKING, not screenshotting,
    # so the ledger/profile snippet alone made the bot tell active
    # traders "you did nothing" (2026-06-17: terlin called META puts
    # +100% in chat, got "zero mentions of META"). These are
    # self-reported, NOT screenshot-verified — labeled as such.
    chat_stated_trades: list[dict] = []
    try:
        chat_stated_trades = await asyncio.to_thread(
            db.get_recent_user_chat_trades,
            user_id, days=max(int(days), 2)
        )
    except Exception as e:
        log.warning(f"lookup_trade_log chat-stated fetch failed: {e}")

    # The member's logged closes as a computed record (2026-10-26 audit A6:
    # a raw query with a 50,900% row printed "100% win rate, +1,919.7%").
    record = None
    try:
        record = {
            "all": await asyncio.to_thread(db.member_close_stats, user_id, max(int(days), 30)),
            "calls": await asyncio.to_thread(db.member_close_stats, user_id, max(int(days), 30), "call"),
            "puts": await asyncio.to_thread(db.member_close_stats, user_id, max(int(days), 30), "put"),
            "note": ("Counted in code from the trade log: closes with a result, positions that "
                     "expired with no exit posted, impossible gains removed. Quote these figures "
                     "for a win rate, record or average and say which win rate you are giving; "
                     "never compute one yourself."),
        }
    except Exception as e:
        log.warning(f"lookup_trade_log close stats failed: {e}")
    if not profile_snippet and not chat_stated_trades and not (record and record["all"]["closes_counted"]):
        return {
            "status": "empty",
            "as_of": as_of,
            "window_days": days,
            "profile_updated_at": profile_updated_at,
            "anchor": {"type": "username", "name": username, "user_id": user_id},
            "kind": kind,
            "data_quality": "member",
        }
    return {
        "status": "ok",
        "as_of": as_of,
        "window_days": days,
        "profile_updated_at": profile_updated_at,
        "anchor": {"type": "username", "name": username, "user_id": user_id},
        "kind": kind,
        "data_quality": "member",
        "profile_recent_trades": profile_snippet or None,
        # Self-reported (NOT screenshot-verified). Their own chat words.
        "chat_stated_trades": chat_stated_trades,
        "logged_record": record,
    }


# Hardcoded crypto symbol allowlist. Extensible — append symbols here
# as crypto questions surface them. Anything not in this set routes
# to Finnhub (stocks/ETFs/indices).
# Crypto-PRIORITY set: symbols routed to Binance.US FIRST (before the
# stock path), because they're unambiguous majors we never want
# mis-resolved to a same-letter stock. This is NO LONGER the ceiling on
# crypto coverage — any symbol that isn't a valid US stock gets a
# Binance.US fallback (see _crypto_quote + the executor), so SUI/PEPE/
# TON/ARB/new-listings resolve dynamically. (2026-07-29: was a hard
# 10-coin allowlist; long-tail coins silently missed in a crypto room.)
_CRYPTO_SYMBOLS = frozenset({
    "BTC", "ETH", "SOL", "DOGE", "ADA", "AVAX", "XRP", "BNB", "LINK",
    "LTC", "DOT", "TRX", "SUI", "TON", "ARB", "OP", "APT", "NEAR",
})


async def _crypto_quote(sym: str, deep: bool = False) -> dict | None:
    """A live Binance.US quote for `sym` (as {SYM}USDT), or None if the
    pair doesn't exist / the fetch fails. The single crypto builder used
    by both the priority path and the stock-miss fallback. `deep` (the
    asker said token or coin) also tries CoinGecko, which lists coins
    Binance.US does not; it stays off the stock-miss path so a mistyped
    ticker is never priced as some coin."""
    from report import market_data as _md
    try:
        data = await asyncio.to_thread(_md._fetch_binance_24h, f"{sym}USDT")
    except Exception:
        data = None
    if not data and deep:
        try:
            cg = await asyncio.to_thread(_md._fetch_coingecko_by_symbol, sym)
        except Exception:
            cg = None
        if cg:
            out = {"symbol": sym, "name": cg["name"], "price": cg["price"],
                   "change_pct": cg["change_24h"], "market_cap_usd": cg["market_cap"],
                   "prev_close": None, "source": "coingecko", "data_freshness": "live_24_7"}
            if cg["other_coins_with_symbol"]:
                out["other_coins_with_symbol"] = cg["other_coins_with_symbol"]
            return out
    if not data:
        return None
    return {
        "symbol": sym,
        "price": data.get("price"),
        "change_pct": data.get("change_24h_rolling"),
        "prev_close": None,
        "source": "binance",
        # Crypto trades 24/7 — Binance.US price is always live regardless
        # of US-market session; tag it so Gemini doesn't false-stale it
        # when mixed with after-hours stock quotes in one batch.
        "data_freshness": "live_24_7",
    }


async def _execute_margin_math(args: dict) -> dict:
    """Prefetch only (ask_router.T_MARGIN): the asker's margin setup with
    each named position priced (2026-10-26 audit A16)."""
    from discord_bot import margin_math as _mm
    positions = [p for p in (args.get("positions") or []) if p.get("symbol") and p.get("entry")]
    prices: dict[str, float] = {}
    if positions:
        res = await _execute_market_price({"symbols": [p["symbol"] for p in positions]})
        for q in res.get("quotes") or []:
            if q.get("price") is not None:
                prices[str(q.get("symbol"))] = float(q["price"])
    return {"status": "ok", **_mm.compute(float(args["leverage"]), args.get("account"),
                                          positions, prices)}


def _build_economic_calendar_tool():
    """FunctionDeclaration for `lookup_economic_calendar`. Reads from
    Finnhub's `/calendar/economic` endpoint — the SAME source the daily
    pulse uses — so /ask answers stay consistent with the pulse's
    macro numbers. Closes the 2026-06-05 NFP cross-source conflict
    (pulse said 120k ADP, /ask said 172k via Google grounding) and
    the recurring macro-print fabrication family.
    """
    from google.genai import types
    return types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="lookup_economic_calendar",
                description=_TOOL_DOCS["lookup_economic_calendar"] + (
                    "Canonical scheduled-time + consensus + previous + "
                    "actual values for US Tier-1 macro releases (CPI, "
                    "PCE, NFP / payrolls, unemployment, GDP, retail "
                    f"sales, ISM, PPI, FOMC, {_wc.FED_CHAIR}) and major foreign "
                    "rate decisions (ECB, BOJ, BOE). Same Finnhub "
                    "source the daily pulse uses, so the numbers you "
                    "get here MATCH the pulse — no cross-source "
                    "drift.\n\n"
                    "USE for: 'when is CPI', 'what's NFP consensus', "
                    "'May payrolls actual', 'ECB next decision', "
                    "'last 3 CPI prints', 'what does street expect "
                    "for retail sales', 'what was last PCE', 'when is "
                    f"next {_wc.FED_CHAIR} speech'.\n\n"
                    "DO NOT use for: forecaster-specific reads ('what "
                    "does Goldman expect for CPI' — that needs Google "
                    "Search), market reaction commentary, or non-Tier-"
                    "1 prints (regional Fed surveys, minor housing "
                    "data, foreign macro without US linkage — those "
                    "are filtered out of this tool's whitelist and "
                    "won't return).\n\n"
                    "Args:\n"
                    "  query: optional case-insensitive event name "
                    "filter (e.g. 'CPI' / 'NFP' / 'ECB' / 'May "
                    "payrolls'). Omit to get all Tier-1 events in "
                    "the window.\n"
                    "  days_window: optional ±days from today (default "
                    "14 — covers 'this week' + 'last week's print'). "
                    "Range 1-30.\n\n"
                    "Response shape: {status, events: [...], as_of}.\n"
                    "Each event row has: event, country, "
                    "scheduled_iso_utc, scheduled_et_human, impact, "
                    "consensus, prev, actual, unit, status. "
                    "`status` = 'released' (actual present) / "
                    "'scheduled' (future, consensus may or may not be "
                    "posted) / 'past_no_data' (after schedule, no "
                    "actual yet — common in the 30-60 min between "
                    "scheduled time and the BLS/BEA release wire).\n\n"
                    "If `consensus` is null on a 'scheduled' event, "
                    "broker desks haven't published consensus yet — "
                    "tell the asker 'no consensus posted yet', do "
                    "NOT pull a forecast from Google."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "query": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "Optional event-name filter (e.g. "
                                "'CPI', 'NFP', 'ECB', 'May "
                                "payrolls'). Omit for full Tier-1 "
                                "window."
                            ),
                        ),
                        "days_window": types.Schema(
                            type=types.Type.INTEGER,
                            description=(
                                "Optional ±days from today (default "
                                "14, range 1-30)."
                            ),
                        ),
                    },
                ),
            )
        ]
    )


async def _execute_economic_calendar(args: dict) -> dict:
    """Run the lookup_economic_calendar tool call.

    Returns LLM-ready dict with status / events list / as_of timestamp.
    Empty events list returns status='no_match' so the model tells the
    asker no event found, rather than fabricating one from memory.
    """
    from datetime import datetime
    from report import news_data as _nd

    query = (args.get("query") or "").strip() or None
    try:
        days_window = int(args.get("days_window") or 14)
    except (TypeError, ValueError):
        days_window = 14
    days_window = max(1, min(30, days_window))

    try:
        # to_thread: the fetcher does synchronous urllib I/O. Calling it
        # directly on the event loop freezes ALL bot activity (message
        # ingestion, other /asks, OCR) for the request duration.
        events = await asyncio.to_thread(
            _nd.fetch_economic_calendar_structured,
            query=query, days_window=days_window,
        )
    except Exception as e:
        # Includes EconomicCalendarUnavailable (Finnhub + ForexFactory
        # both down). The distinction matters: this is "the FEED is
        # down", never "that event doesn't exist".
        log.warning(f"lookup_economic_calendar: fetcher raised: {e}")
        return {
            "status": "error",
            "error": (
                "Economic-calendar feeds are down (Finnhub blocked and "
                "fallback unreachable). No live calendar data — tell "
                "the asker the calendar feed isn't available right "
                "now, then FALL BACK TO GOOGLE SEARCH for the specific "
                "date/print they asked about and answer the actual "
                "question. Do NOT claim the event doesn't exist."
            ),
        }

    if not events:
        return {
            "status": "no_match",
            "query": query,
            "days_window": days_window,
            "error": (
                "No Tier-1 macro events found for that query / window. "
                "Tier-1 covers: CPI, PCE, NFP / payrolls, unemployment, "
                f"GDP, retail sales, ISM, PPI, FOMC + {_wc.FED_CHAIR} speeches, "
                "ECB/BOJ/BOE rate decisions. Anything outside that set "
                "(regional Fed surveys, minor housing data, foreign "
                "macro without US linkage) is filtered out. NOTE: if "
                "the feed is in fallback mode it only covers the "
                "current calendar week — for events outside that "
                "window, use Google Search and answer the actual "
                "question."
            ),
        }

    resp = {
        "status": "ok",
        "query": query,
        "days_window": days_window,
        "events": events[:30],
        "as_of": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
    }
    sources = {e.get("source") for e in events[:30]}
    if sources & {"forexfactory", "fred"}:
        resp["coverage_note"] = (
            "FALLBACK MODE (Finnhub calendar down). Consensus estimates "
            "exist only for the CURRENT CALENDAR WEEK (ForexFactory "
            "rows); rows sourced 'fred' are official release dates "
            "beyond this week with NO consensus — say 'no consensus "
            "posted yet', do NOT invent one. Where `actual` is present "
            "it is an official FRED number and `actual_period` names "
            "the reference month — quote it as that month's print. For "
            "anything still missing, use Google Search and answer the "
            "asker's actual question."
        )
    return resp


async def _execute_price_history(args: dict) -> dict:
    """Run the lookup_price_history tool call — daily/weekly closes for
    one symbol. The ONLY historical market series available; without it
    the model fabricated weekly S&P closes for a correlation chart
    (2026-07-29)."""
    from report import market_data as _md

    symbol = _index_alias(str(args.get("symbol") or "").strip().upper())
    if not symbol:
        return {"status": "error", "error": "symbol is required"}
    start = str(args.get("start") or "").strip()
    end = str(args.get("end") or "").strip() or None
    interval = str(args.get("interval") or "1d").strip().lower()
    if interval not in ("1d", "1wk", "1mo"):
        interval = "1d"
    events = sorted({str(d).strip()[:10] for d in (args.get("event_dates") or [])
                     if re.match(r"^\d{4}-\d{2}-\d{2}", str(d).strip())})[:10]
    after_close = str(args.get("event_after_close") or "").lower() in ("true", "1")
    if events:
        # Returns after dated events, computed here (2026-10-26 audit A19:
        # SpaceX "+4.2% one week after the Aug 6 unlock" when Yahoo shows +23%).
        from datetime import date as _date, timedelta
        start = (_date.fromisoformat(events[0]) - timedelta(days=10)).isoformat()
        end, interval = None, "1d"
    ath = not events and str(args.get("all_time_high") or "").lower() in ("true", "1")
    if ath:
        # Monthly bars back to the listing: the default 90 days never holds
        # the high (2026-10-28 scoreboard).
        start, end, interval = "1970-01-01", None, "1mo"
    if not start:
        from datetime import timedelta
        start = (datetime.utcnow() - timedelta(days=90)).strftime("%Y-%m-%d")
    # Bars are fetched from a little before `start`, so the first bar asked
    # for has a close before it to be measured against (bars_with_changes).
    fetch_start = start
    if not events and not ath:
        from datetime import date as _date, timedelta
        try:
            fetch_start = (_date.fromisoformat(start[:10])
                           - timedelta(days=_LEAD_DAYS.get(interval, 10))).isoformat()
        except ValueError:
            fetch_start = start
    try:
        # closes as printed: adjusted for splits, not for dividends, so a
        # level is the price of that day and a record high is the real one
        hist = await asyncio.to_thread(
            _md.fetch_price_history, symbol, fetch_start, end, interval, False
        )
    except Exception as e:
        return {"status": "error",
                "error": f"{type(e).__name__}: {str(e)[:160]}"}
    if not hist:
        return {
            "status": "no_data",
            "symbol": symbol,
            "error": (
                f"no price history for {symbol} over that window — say so, "
                f"do NOT invent a series"
            ),
        }
    if events:
        return {"status": "ok", "symbol": symbol,
                "returns_after_dates": [returns_after(hist, d, after_close) for d in events],
                "how_to_read": (("base is the close on the date (the event came after the "
                                 "open)" if after_close else "base is the last close before the date")
                                + "; each horizon is "
                                "that many trading sessions later; a horizon that has not "
                                "happened yet is marked so"),
                "as_of": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")}
    if ath:
        return {"status": "ok", "symbol": symbol, **all_time_high(hist),
                "as_of": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")}
    points, window = bars_with_changes(hist, start[:10], interval)
    if not points:
        return {"status": "no_data", "symbol": symbol,
                "error": f"no price history for {symbol} over that window: say so, never invent a series"}
    from discord_bot import price_stats as _ps
    # today's bar while its session runs: its close is a price, not a close
    live = interval == "1d" and not end and _ps._in_session(symbol, str(points[-1]["date"]))
    kept = newest_that_fit(points[-400:])
    left_out = len(points) - len(kept)
    # `points` is last: what describes the stretch must survive any clamp
    return {
        "status": "ok",
        "symbol": symbol,
        "interval": interval,
        "count": len(kept),
        **({"window": window} if window else {}),
        **({"last_bar_in_progress": True} if live else {}),
        **({"points_left_out": (f"the {left_out} oldest bars, before {kept[0]['date']}, are not listed. "
                                "`window` still covers the whole stretch. Ask again with a later `start` "
                                "or a wider `interval` to see them")} if left_out else {}),
        "computed_here": ("each point's change_pct is its close against the bar before it, and `window` "
                          "is the stretch from the base close to the last close: quote these as they "
                          "are, never work a change out from the bars"),
        "as_of": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        "points": kept,
    }


# The bars a result may carry. The /ask loop cuts any tool result at 30,000
# characters (bot._TOOL_RESULT_CHAR_CAP) from the end, and bars are oldest
# first, so a long history reached the model without its newest bars: 10 of
# the 50 logged price-history calls, 09-01 to 12-11. The newest bars that
# fit are kept and the result says how many were left out.
_POINTS_CHAR_BUDGET = 27_000


def newest_that_fit(points: list[dict], budget: int = _POINTS_CHAR_BUDGET) -> list[dict]:
    """The newest bars whose text fits `budget` characters, oldest first."""
    used, n = 2, 0
    for p in reversed(points):
        size = len(str(p)) + 2
        if used + size > budget and n:
            break
        used, n = used + size, n + 1
    return points[len(points) - n:]


# How far before `start` the bars are fetched, so the first bar asked for
# has a close before it: a long weekend for daily bars, a few bars otherwise.
_LEAD_DAYS = {"1d": 10, "1wk": 21, "1mo": 70}


def _px(v):
    """A price as it is quoted: cents, or six places under a dollar.
    Yahoo's floats carry noise past that (7635.4702)."""
    if v is None:
        return None
    v = float(v)
    return round(v, 2) if abs(v) >= 1 else round(v, 6)


def bars_with_changes(hist: list[dict], start: str, interval: str = "1d") -> tuple[list[dict], dict | None]:
    """The bars from `start` on, each with its change against the bar
    before it (and its weekday on daily bars), and the stretch as a whole:
    the base close, the last close, the change between them, the high, the
    low and how many bars closed up and down.

    The model had been handed bare bars and did this arithmetic itself
    (2026-12-10: a day's change given as +0.67%, its close against its own
    open, where the close against the day before was +0.06%). A figure it
    works out is in no payload, so 11 of the 29 logged answers built on raw
    bars were then replaced by a web search (09-01 to 12-11). `hist` starts
    a few bars before `start` (the executor's lead), which is where the
    first bar's change and the base come from. On daily bars the base is
    the last close on or before `start`, the rule of price_stats.change."""
    from datetime import date as _date, timedelta
    rows = [h for h in hist or [] if h.get("close") is not None and h.get("date")]
    # A weekly or monthly bar is dated by its first day, so the bar that
    # holds `start` is dated before it: the first bar kept is that one.
    first = start
    try:
        if interval == "1wk":
            first = (_date.fromisoformat(start) - timedelta(days=6)).isoformat()
        elif interval == "1mo":
            first = start[:8] + "01"
    except ValueError:
        pass
    points, prev = [], None
    for h in rows:
        day = str(h["date"])[:10]
        if day >= first:
            p = {"date": day}
            if interval == "1d":
                try:
                    p["weekday"] = _date.fromisoformat(day).strftime("%a")
                except ValueError:
                    pass
            for k in ("open", "high", "low", "close"):
                if h.get(k) is not None:
                    p[k] = _px(h[k])
            if h.get("volume") is not None:
                p["volume"] = h["volume"]
            if prev is not None and float(prev["close"]) > 0:
                p["change_pct"] = round((float(h["close"]) / float(prev["close"]) - 1) * 100, 2)
            points.append(p)
        prev = h
    if not points:
        return [], None
    # the base: on daily bars the last close on or before `start`, on weekly
    # and monthly bars the period before the first one kept (the bar that
    # holds `start` closes after it)
    at = [h for h in rows if (str(h["date"])[:10] <= start if interval == "1d" else str(h["date"])[:10] < first)]
    base = at[-1] if at else rows[0]
    since = [h for h in rows if str(h["date"])[:10] > str(base["date"])[:10]]
    if not since or float(base["close"]) <= 0:
        return points, None
    hi = max(since, key=lambda h: float(h.get("high") or h["close"]))
    lo = min(since, key=lambda h: float(h.get("low") or h["close"]))
    last = rows[-1]
    # the bars after the base, each against the close before it
    closes = [float(base["close"])] + [float(h["close"]) for h in since]
    up = sum(1 for a, b in zip(closes, closes[1:]) if b > a)
    down = sum(1 for a, b in zip(closes, closes[1:]) if b < a)
    return points, {
        "base_date": str(base["date"])[:10], "base_close": _px(base["close"]),
        "last_date": str(last["date"])[:10], "last_close": _px(last["close"]),
        "change_pct": round((float(last["close"]) / float(base["close"]) - 1) * 100, 2),
        "high": _px(hi.get("high") or hi["close"]), "high_date": str(hi["date"])[:10],
        "low": _px(lo.get("low") or lo["close"]), "low_date": str(lo["date"])[:10],
        "bars": len(since), "bars_up": up, "bars_down": down,
    }


def all_time_high(hist: list[dict]) -> dict:
    """The record high from monthly bars (oldest first): its month, the last
    close, and how far below the high that close sits. A bar without a high
    counts its close. Yahoo's bars are split-adjusted."""
    rows = [h for h in hist if (h.get("high") or h.get("close")) is not None]
    if not rows:
        return {"error": "no bars with a high or close"}
    top = max(rows, key=lambda h: float(h.get("high") or h.get("close")))
    high = float(top.get("high") or top.get("close"))
    last = next((float(h["close"]) for h in reversed(rows) if h.get("close") is not None), None)
    out = {"all_time_high": round(high, 2), "high_month": str(top.get("date"))[:7],
           "history_starts": str(rows[0].get("date"))[:7]}
    if last is not None:
        out["last_close"] = round(last, 2)
        out["pct_below_high"] = round((1 - last / high) * 100, 1)
    return out


_HORIZONS = (("1_day", 1), ("1_week", 5), ("1_month", 21))


def returns_after(hist: list[dict], event: str, after_close: bool = False) -> dict:
    """Returns after one dated event from daily closes (oldest first): the
    base is the last close before the date, so an event that takes effect
    at the open is measured from the session before it. `after_close` (an
    after-close report, a 2 PM Fed decision) bases on that day's own close."""
    rows = [h for h in hist if h.get("close") is not None and h.get("date")]
    before = [i for i, h in enumerate(rows)
              if (str(h["date"])[:10] <= event if after_close else str(h["date"])[:10] < event)]
    if not before:
        return {"date": event, "error": "no close before this date in the history"}
    b = before[-1]
    base = float(rows[b]["close"])
    out = {"date": event, "base_date": str(rows[b]["date"])[:10], "base_close": round(base, 2)}
    for name, n in _HORIZONS:
        if b + n < len(rows):
            c = float(rows[b + n]["close"])
            out[name] = {"date": str(rows[b + n]["date"])[:10], "close": round(c, 2),
                         "return_pct": round((c / base - 1) * 100, 1)}
        else:
            out[name] = f"not yet: {len(rows) - 1 - b} sessions since"
    return out


def _build_price_history_tool():
    """FunctionDeclaration for `lookup_price_history` — historical closes
    for ONE symbol (stocks/ETFs/indices via Yahoo)."""
    from google.genai import types
    return types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="lookup_price_history",
                description=_TOOL_DOCS["lookup_price_history"] + (
                    "Historical daily/weekly CLOSES for one stock, ETF, "
                    "or index — the only source of market price HISTORY "
                    "you have (lookup_market_price is current-only). Use "
                    "it whenever an analysis needs a time series: "
                    "performance since a date, a drawdown, a chart over "
                    "time, or ANY correlation against another series. "
                    "Returns full OHLC — [{date, open, high, low, close, "
                    "volume}] oldest-first — so you can draw real "
                    "candlesticks, not just a close line. Each point also "
                    "carries `change_pct`, its close against the bar before "
                    "it, and on daily bars its `weekday`. `window` is the "
                    "stretch as a whole: the base close (the last one on or "
                    "before `start`), the last close, the change between "
                    "them, the high, the low and how many bars closed up and "
                    "down. All of it is computed here: quote these figures "
                    "and never work a change, a streak or a count out from "
                    "the bars yourself.\n\n"
                    "Index tickers use the Yahoo caret form: ^GSPC "
                    "(S&P 500), ^NDX (Nasdaq 100), ^DJI, ^RUT, ^VIX. "
                    "Plain tickers for everything else (SPY, NVDA, BNO).\n\n"
                    "Args: symbol; start (ISO 'YYYY-MM-DD', default 90d "
                    "ago); end (ISO, optional = today); interval "
                    "('1d'|'1wk'|'1mo', default '1d').\n\n"
                    "`status: 'no_data'` means no series exists for that "
                    "symbol/window — SAY SO; never invent price levels "
                    "to fill a chart axis."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "symbol": types.Schema(
                            type=types.Type.STRING,
                            description="Ticker, e.g. 'SPY' or '^GSPC'.",
                        ),
                        "start": types.Schema(
                            type=types.Type.STRING,
                            description="ISO start date 'YYYY-MM-DD'.",
                        ),
                        "end": types.Schema(
                            type=types.Type.STRING,
                            description="ISO end date (optional).",
                        ),
                        "interval": types.Schema(
                            type=types.Type.STRING,
                            description="'1d' | '1wk' | '1mo'.",
                        ),
                        "event_dates": types.Schema(
                            type=types.Type.ARRAY,
                            items=types.Schema(type=types.Type.STRING),
                            description=("ISO dates of events (unlocks, earnings, Fed days). "
                                         "Returns the 1-day, 1-week and 1-month return after "
                                         "each, computed from the closes. Use it for any "
                                         "'returns after X' question: find the dates with "
                                         "Google, then the returns come only from here."),
                        ),
                        "event_after_close": types.Schema(
                            type=types.Type.BOOLEAN,
                            description=("True when the events land after the open: an "
                                         "after-close earnings report, a 2 PM Fed decision. "
                                         "Returns are then measured from that day's close."),
                        ),
                        "all_time_high": types.Schema(
                            type=types.Type.BOOLEAN,
                            description=("True for an all-time-high question. Returns the "
                                         "highest monthly high on record with its month, the "
                                         "last close and the percent below the high, computed "
                                         "here. Ignores start, end and interval."),
                        ),
                    },
                    required=["symbol"],
                ),
            )
        ]
    )


# Inline mime types Gemini accepts on a request. Code execution can
# emit OTHER artifacts (a saved .npy/.csv comes back as
# application/octet-stream); echoing one of those back into `contents`
# on the next tool round 400s the whole request with "Unsupported MIME
# type: application/octet-stream" — which the user sees as "something
# broke the model" (2026-07-29, "analyze trades ... relative to qqq").
_ECHO_SAFE_INLINE_PREFIXES = ("image/", "application/pdf")


def _safe_echo_parts(parts):
    """Drop response parts that can't be sent back to the API.

    Keeps text / executable_code / code_execution_result / function_call
    (the tool loop needs them) and any inline_data the API accepts;
    drops unsupported inline artifacts."""
    out = []
    for p in (parts or []):
        inl = getattr(p, "inline_data", None)
        if inl is not None:
            mime = (getattr(inl, "mime_type", "") or "").lower()
            if not mime.startswith(_ECHO_SAFE_INLINE_PREFIXES):
                log.info(
                    f"/ask: dropped un-echoable inline part ({mime!r}) "
                    f"from the model turn"
                )
                continue
        out.append(p)
    return out


def _json_safe(obj):
    """Recursively replace non-finite floats (NaN / ±Infinity) with None.

    Bare NaN is invalid JSON; the Gemini API rejects the whole request
    with 400 INVALID_ARGUMENT when a tool result carries one. Applied to
    every tool result in the loop so a single bad float can't kill an
    otherwise good answer."""
    import math as _math
    if isinstance(obj, float):
        return None if (_math.isnan(obj) or _math.isinf(obj)) else obj
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    return obj


_QUERY_ROW_CAP = 500


_QUERY_TIMEOUT_S = 8.0


_QUERY_TEXT_CLAMP = 400


_SQL_WRITE_RE = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|"
    r"pragma|vacuum|reindex|trigger|grant|revoke|truncate)\b",
    re.IGNORECASE,
)


def _validate_select_sql(sql: str):
    """(ok, cleaned_sql_or_error). Read-only, single SELECT/WITH only —
    the model-facing SQL surface, so the validation is strict AND the
    executor opens a mode=ro connection (defense in depth)."""
    if not sql or not sql.strip():
        return False, "empty query"
    s = sql.strip().rstrip(";").strip()
    if ";" in s:
        return False, "one statement only — no ';' inside the query"
    low = s.lower()
    if not (low.startswith("select") or low.startswith("with")):
        return False, "only SELECT / WITH queries are allowed (read-only)"
    if _SQL_WRITE_RE.search(s):
        return False, (
            "read-only: write/DDL/PRAGMA/ATTACH keywords are blocked"
        )
    return True, s


async def _execute_query_data(args: dict) -> dict:
    """Run a read-only SELECT against the SQLite DB and return rows.
    Read-only connection + validation + row cap + timeout + text clamp."""
    ok, s = _validate_select_sql(args.get("sql") or "")
    if not ok:
        return {"status": "error", "error": s}
    capped = (
        s if re.search(r"\blimit\b", s, re.IGNORECASE)
        else f"{s} LIMIT {_QUERY_ROW_CAP}"
    )

    def _run():
        import sqlite3 as _sql
        import time as _t
        try:
            # read-only, and only the tables and channels this turn may read
            conn = data_access.open_limited(settings.db_path)
        except Exception as e:
            return {"status": "error",
                    "error": f"cannot open db read-only: {e}"}
        conn.row_factory = _sql.Row
        _deadline = _t.monotonic() + _QUERY_TIMEOUT_S
        conn.set_progress_handler(
            lambda: 1 if _t.monotonic() > _deadline else 0, 20000
        )
        try:
            cur = conn.execute(capped)
            rows = cur.fetchmany(_QUERY_ROW_CAP)
            cols = [d[0] for d in cur.description] if cur.description else []
            data = [dict(r) for r in rows]
            for r in data:  # clamp wide text so SELECT * can't blow context
                for k, v in list(r.items()):
                    if isinstance(v, str) and len(v) > _QUERY_TEXT_CLAMP:
                        r[k] = v[:_QUERY_TEXT_CLAMP] + "…"
            return {
                "status": "ok",
                "columns": cols,
                "rows": data,
                "row_count": len(data),
                "truncated": len(data) >= _QUERY_ROW_CAP,
            }
        except _sql.DatabaseError as e:
            if "prohibited" in str(e) or "not authorized" in str(e):
                return {"status": "error",
                        "error": "that table or column is not available here: use the "
                                 "tables listed in this tool's description"}
            return {"status": "error",
                    "error": f"{type(e).__name__}: {str(e)[:200]}"}
        except Exception as e:
            return {"status": "error",
                    "error": f"{type(e).__name__}: {str(e)[:200]}"}
        finally:
            conn.close()

    return await asyncio.to_thread(_run)


def _build_query_data_tool():
    """FunctionDeclaration for `query_data` — read-only SQL over the
    bot's SQLite DB, for aggregate/time-series analysis the other tools
    can't do (they return capped individual rows, not GROUP BY counts)."""
    from google.genai import types
    return types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="query_data",
                description=_TOOL_DOCS["query_data"] + (
                    "Run a READ-ONLY SQL SELECT against the bot's SQLite "
                    "database and get rows back — for aggregates, "
                    "trends-over-time, activity-by-hour, group-bys, and "
                    "any analysis the other tools can't do (they return "
                    "capped individual rows, not counts). Pair it with "
                    "code execution: query the aggregate, then chart it. "
                    "SELECT / WITH only; writes, DDL, PRAGMA, ATTACH and "
                    "multi-statement are blocked; results cap at 500 "
                    "rows and wide text fields are truncated.\n\n"
                    "**DON'T PROBE THE SCHEMA — it's fully documented "
                    "below.** `PRAGMA` is blocked and "
                    "sqlite_master/SELECT * round-trips burn your tool "
                    "budget before you get to the actual analysis "
                    "(observed 2026-07-29: three of six rounds spent on "
                    "discovery). Write the real query first time.\n\n"
                    "TABLES (columns):\n"
                    "- **latest_pdf_analyses** (VIEW, ~13K rows — USE "
                    "THIS for institutional-research questions, never "
                    "raw pdf_analyses): analysis_id, pdf_file_id, "
                    "source ('Goldman Sachs', 'JPMorgan', 'UBS'...), "
                    "report_type ('macro','equity_research',"
                    "'morning_briefing','vol_commentary','crypto'...), "
                    "title, priority ('high'/'medium'/'low'), "
                    "file_name, published_at (ISO date the PDF landed), "
                    "analyzed_at, analysis_json. Already deduped to the "
                    "LATEST analysis per PDF and joined to the file "
                    "row — raw pdf_analyses is append-only and will "
                    "double-count reanalyzed PDFs.\n"
                    "- **trade_scoreboard** (VIEW — USE THIS for ANY "
                    "win-rate / performance question, never hand-roll "
                    "it from analyst_trades): trader_key, trader, "
                    "logged_trades, "
                    "documented_wins, documented_losses, "
                    "closed_unscored, never_closed, "
                    "win_rate_BIASED_documented_only, "
                    "win_rate_closed_positions_only, "
                    "win_rate_honest_ghosts_as_losses, "
                    "avg_gain_on_wins_only. The ledger is WINS-BIASED — "
                    "gain_pct exists only where someone posted a close, "
                    "and members screenshot winners while abandoning "
                    "losers — so wins/COUNT(gain_pct) prints fake "
                    "96-100% win rates. THREE rates bracket the truth; "
                    "DEFAULT TO win_rate_closed_positions_only AND "
                    "ALWAYS say the never_closed count next to it "
                    "('X% on N closed positions, with M more opened and "
                    "never closed out'). The BIASED one counts only "
                    "exits posted WITH a number; the ghosts_as_losses "
                    "one calls a position opened this morning a loss. "
                    "Cite either of those only if you say what it does "
                    "to the denominator. NEVER GROUP analyst_trades BY author OR "
                    "caller — this room renames constantly and one "
                    "person posts under many display names (author_id "
                    "423994649317736448 = 'BK' + 'M&AK' + "
                    "'bearishkyle'; 1192771108332650496 = 'abe' + "
                    "'abugs bunny' + 'abullish_xyz' + 'abearish'). "
                    "Name-grouping split one trader's 184 trades into "
                    "81/73/21. Group by author_id, or just use the "
                    "view, which already does.\n"
                    "- **analyst_trades** is 32.9K rows but only ~887 "
                    "have is_trade=1 — the rest are messages the "
                    "extractor read and correctly judged not to be "
                    "trades. ALWAYS filter is_trade=1; a raw COUNT(*) "
                    "overstates activity ~37x. The ledger starts "
                    "2026-05-11, so 'all-time' is only ~3 months.\n"
                    "- closed_unscored vs never_closed are DIFFERENT: "
                    "closed_unscored = the member posted an exit with no "
                    "percentage in it ('sold DELL way too early smh') so "
                    "it can't be scored; never_closed = they announced "
                    "an entry and never showed any exit. Don't describe "
                    "an unscored close as an open position.\n"
                    "- **pdf_entities** (ticker index over the research): "
                    "analysis_id, pdf_file_id, ticker, name, "
                    "asset_class. Join to latest_pdf_analyses on "
                    "analysis_id for 'which banks mentioned $NVDA' — "
                    "indexed, so prefer it over json_each on "
                    "analysis_json.\n"
                    "- analysis_json (in the view) still holds the deep "
                    "fields: key_insights[], market_movers[] "
                    "({ticker,action,rating,price_target,conviction,"
                    "rationale}), trade_ideas[], sector_views[], "
                    "macro_indicators[], key_data_points[], "
                    "theme_stances[], risk_factors[]. Reach into them "
                    "with json_extract / json_each when the columns "
                    "above aren't enough.\n"
                    "- chat_messages (174K rows): id, channel_name, "
                    "author_id (the STABLE identity key — per-member "
                    "GROUP BYs use author_id, never a name; renames "
                    "split one person across many display names), "
                    "author_username, author_display, content, posted_at "
                    "(ISO-8601 TEXT), reply_parent_id, image_ocr_text. "
                    "The full chat corpus — use for activity/trend/"
                    "over-time analysis and for scoring/ranking members "
                    "by a trait (label results with MAX(author_display) "
                    "per author_id). Per-message racism tags are in "
                    "race_tags (join on id).\n"
                    "- analyst_trades (32.9K rows, ~887 real — see "
                    "above): author_username via "
                    "`author`, author_id, caller, ticker, contract_type "
                    "('call'/'put'), strike, expiry, action "
                    "('open'/'add'/'close'/'trim'), gain_pct (ONLY on "
                    "documented closes/trims), inferred_status "
                    "('expired_unknown' = a ghost: opened, never closed), "
                    "posted_at, price. WINS-BIASED — members screenshot "
                    "winners; losses leak as ghosts — so a naive "
                    "COUNT(gain_pct>0)/COUNT(*) is NOT a true win rate; "
                    "note the bias.\n"
                    "- user_profiles (one per user): user_id, "
                    "username, display_name, trader_score, "
                    "message_count_at_update, updated_at.\n"
                    "- race_tags (one per chat message, last 60 days): "
                    "message_id (= chat_messages.id), author_id, "
                    "posted_at, race_edged (1 yes, 0 no, -1 refused), "
                    "racial_slurs. The racism board counts race_edged=1 "
                    "over 30 days; racism ranks come from "
                    "lookup_user_profile, not SQL.\n"
                    "- daily_reports (104 rows): report_date, "
                    "report_type ('daily'/'manual'), pdf_count, "
                    "created_at.\n\n"
                    "NOTES: posted_at/created_at are ISO TEXT — compare "
                    "with date()/datetime(); some rows mix 'T' and space "
                    "separators, so wrap in datetime() to be safe. Bucket "
                    "time with strftime('%Y-%W', posted_at) for weekly, "
                    "strftime('%Y-%m-%d', ...) for daily, "
                    "strftime('%H', ...) for hour-of-day."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "sql": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "A single read-only SELECT/WITH query. "
                                "GROUP BY / aggregates encouraged; a "
                                "LIMIT is auto-added if you omit one."
                            ),
                        ),
                    },
                    required=["sql"],
                ),
            )
        ]
    )


def _build_earnings_slate_tool():
    """Tool: a date's full earnings slate, cap-ranked (2026-09-01)."""
    from google.genai import types
    return types.Tool(function_declarations=[
            types.FunctionDeclaration(
                name="lookup_earnings_slate",
                description=_TOOL_DOCS["lookup_earnings_slate"] + (
                    "\n\nResponse shape: {status, date, before_open: "
                    "[{symbol, name, market_cap_musd, "
                    "session_confirmed}], after_close: [...], counts}. "
                    "status: ok | empty (no US earnings that date) | "
                    "error (feed down — say so, do NOT substitute a "
                    "Google list)."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "date": types.Schema(
                            type=types.Type.STRING,
                            description=("'YYYY-MM-DD', 'tomorrow', 'this_week' or "
                                         "'next_week'; omit for today (ET)"),
                        ),
                    },
                ),
            ),
    ])


def _build_earnings_date_tool():
    """FunctionDeclaration for `lookup_earnings_date`. Per-symbol
    earnings dates from Finnhub's `/calendar/earnings` endpoint. The
    pulse's earnings block is whitelist-filtered (MAG7 / big banks /
    bellwethers — noise control for a broadcast), so /ask had NO data
    source for "when does GEO report next" on a non-whitelist ticker
    and the model dodged the actual question with adjacent facts
    (observed 2026-06-10 19:10 UTC). A user naming a specific ticker
    IS the filter — no whitelist on this tool.
    """
    from google.genai import types
    return types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="lookup_earnings_date",
                description=_TOOL_DOCS["lookup_earnings_date"] + (
                    "Next upcoming earnings date + last reported "
                    "quarter for ONE stock ticker. Returns the next "
                    "report date with timing (before open / after "
                    "close) and EPS/revenue estimates if posted, plus "
                    "the most recent reported quarter's EPS actual vs "
                    "estimate. Works for ANY US-listed ticker — no "
                    "whitelist.\n\n"
                    "USE for: 'when does GEO report', 'NVDA earnings "
                    "date', 'when is SMCI's next quarter', 'did PLTR "
                    "beat last quarter', 'what's expected for AVGO "
                    "earnings'.\n\n"
                    "DO NOT use for: earnings CONTENT questions "
                    "(guidance commentary, call takeaways, why the "
                    "stock moved post-print — Google Search), macro "
                    "data prints (lookup_economic_calendar), or "
                    "broad 'what reports this week' sweeps (Google "
                    "Search — this tool is one symbol at a time).\n\n"
                    "Args:\n"
                    "  symbol: ticker, e.g. 'GEO', 'NVDA', 'BRK.B'.\n\n"
                    "Response shape: {status, symbol, next: {date, "
                    "timing, eps_estimate, revenue_estimate} | null, "
                    "last: {date, eps_actual, eps_estimate, revenue_actual} | null, "
                    "as_of}. `next` null = no confirmed upcoming date "
                    "on the calendar yet (common >6 weeks out — fall "
                    "back to Google Search for the company's announced "
                    "or historically-typical reporting window, and say "
                    "whether the date is confirmed or estimated)."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "symbol": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "Stock ticker (e.g. 'GEO', 'NVDA'). "
                                "One symbol per call."
                            ),
                        ),
                    },
                    required=["symbol"],
                ),
            )
        ]
    )


def _slate_dates(date_arg: str, now_et) -> list[str]:
    """The ISO date(s) a slate request covers. 'this_week' / 'next_week' are
    the weekdays of that week (this week from today on)."""
    from datetime import timedelta
    a = (date_arg or "").strip().lower().replace(" ", "_")
    if not a:
        return [now_et.strftime("%Y-%m-%d")]
    if a == "tomorrow":
        return [(now_et + timedelta(days=1)).strftime("%Y-%m-%d")]
    if a in ("this_week", "next_week"):
        monday = now_et.date() - timedelta(days=now_et.weekday())
        if a == "next_week":
            monday += timedelta(days=7)
        days = [monday + timedelta(days=i) for i in range(5)]
        if a == "this_week":
            days = [d for d in days if d >= now_et.date()]
            if not days:   # asked on the weekend: the coming week
                days = [monday + timedelta(days=7 + i) for i in range(5)]
        return [d.isoformat() for d in days]
    return [date_arg.strip()]


def _slate_day(date_iso: str, top_n: int = 25) -> dict:
    """One date's slate from the calendar sheet's own reconciliation
    (Finnhub checked against Nasdaq, Nasdaq's dollar caps). Caps Nasdaq
    lacks come from the cache only: no per-symbol network call, which is
    what made one week question take 549 s (2026-10-18 audit A1)."""
    from report import calendar_data as _cd
    from report import news_data as _nd

    raw = _nd.fetch_earnings_calendar_all(date_iso)
    if raw is None:
        return {"date": date_iso, "status": "error", "error": "earnings feed unavailable right now"}
    # a short Yahoo budget: a week's slate reconciles five dates in a turn
    rec = _cd.reconcile_earnings(date_iso, raw, _cd._nasdaq_rows_for(date_iso), _cd.cached_caps,
                                 report_dates=lambda syms: _cd.yahoo_report_dates(syms, budget_s=2.0))
    caps, conf = rec["caps"], rec["confirmed"]
    unconfirmed_dates = set(rec.get("finnhub_only_kept") or [])
    if not rec["bmo"] and not rec["amc"]:
        return {"date": date_iso, "status": "empty",
                "note": "no US earnings scheduled for this date"}

    def _rows(syms, n):
        ranked = sorted(syms, key=lambda s: -(caps.get(s, {}).get("cap") or 0))
        return [{
            "symbol": s,
            "name": str(caps.get(s, {}).get("name") or s),
            "market_cap_musd": round(float(caps.get(s, {}).get("cap") or 0)),
            # an unconfirmed session is NOT absence from the slate
            "session_confirmed": bool(conf.get(s)),
            # kept for its size although Nasdaq does not list it for this
            # date (FUBO and UI on 10/30, 2026-10-27 harness)
            "date_confirmed": s not in unconfirmed_dates,
        } for s in ranked[:n]]

    return {"date": date_iso, "status": "ok",
            "before_open": _rows(rec["bmo"], top_n), "after_close": _rows(rec["amc"], top_n),
            "counts": {"before_open": len(rec["bmo"]), "after_close": len(rec["amc"])},
            "dates_checked_against_nasdaq": rec["nasdaq_checked"]}


async def _execute_earnings_slate(args: dict) -> dict:
    """A date's (or a week's) FULL earnings slate, cap-ranked.

    Built 2026-09-01 after the room asked "who reports after close today"
    three times in one afternoon and got three partial answers, each
    missing PANW, the largest name on the slate: a search snippet is a
    partial list by nature.

    2026-10-18 audit A1/A2: it read Finnhub alone, fetched every symbol's
    cap one at a time, and answered one date per call, so "which big
    companies report next week" took five calls and 549 s and gave GE, PM
    and Gilead the wrong days. It now uses the calendar sheet's
    reconciliation (calendar_data.reconcile_earnings) and answers a week in
    one call, the days fetched concurrently.
    """
    from datetime import datetime

    import pytz

    now_et = datetime.now(pytz.timezone(settings.timezone))
    dates = _slate_dates(args.get("date") or "", now_et)
    as_of = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    note = ("Cap-ranked, top 25 per session (12 per session for a week), dates checked against Nasdaq's calendar. "
            "session_confirmed=false means the feed has not stamped the timing, not "
            "that the company is absent: report those names, noting the session is "
            "unconfirmed.")
    try:
        top_n = 25 if len(dates) == 1 else 12   # a week of 25s is ~25 KB of prompt
        days = await asyncio.gather(*(asyncio.to_thread(_slate_day, d, top_n) for d in dates))
    except Exception as e:
        log.warning(f"lookup_earnings_slate failed: {e}")
        return {"status": "error", "as_of": as_of, "date": dates[0],
                "error": f"{type(e).__name__}: {e}"}
    # After the open, today's before-open names have reported: an answer at
    # 3:38 PM led with them (2026-10-26 audit A32).
    if (now_et.hour, now_et.minute) >= (9, 30):
        for d in days:
            if d.get("date") == now_et.date().isoformat() and d.get("before_open"):
                d["before_open_status"] = ("already reported this morning; lead with the "
                                           "after-close names")
    if len(days) == 1:
        d = days[0]
        out = {**d, "as_of": as_of}
        if d.get("status") == "ok":
            out["note"] = note
            # the day's lines are rendered in code too (2026-10-27 audit A14)
            from discord_bot.slate_week import DAY_PER_SESSION, week_outline as _day_outline
            out["week_outline"] = _day_outline([d], per_session=DAY_PER_SESSION)
        return out
    ok = [d for d in days if d.get("status") == "ok"]
    from discord_bot.slate_week import week_outline
    return {"status": "ok" if ok else ((days[0].get("status") if days else None) or "error"),
            "as_of": as_of, "dates": dates, "days": days, "note": note,
            # every day, biggest names first: answer each day (2026-10-26 A4)
            "week_outline": week_outline(days)}


async def _execute_earnings_date(args: dict) -> dict:
    """Run the lookup_earnings_date tool call.

    Distinguishes no-data (status='no_data' — ticker valid but no
    calendar rows; model should fall back to Google Search and answer
    the actual date question) from fetch failure (status='error' —
    same fallback). Both payloads tell the model explicitly: Google is
    the correct next step, and the answer must address the DATE the
    asker asked for — not dodge into adjacent facts about the company.
    """
    from datetime import datetime
    from report import news_data as _nd

    symbol = (args.get("symbol") or "").strip().upper()
    if not symbol:
        return {
            "status": "error",
            "error": "No symbol provided — re-call with a ticker.",
        }

    try:
        # to_thread: synchronous urllib I/O — keep it off the event loop.
        result = await asyncio.to_thread(
            _nd.fetch_earnings_date_for_symbol, symbol,
        )
    except Exception as e:
        log.warning(f"lookup_earnings_date: fetcher raised: {e}")
        result = None

    if result is None:
        return {
            "status": "error",
            "symbol": symbol,
            "error": (
                "Finnhub earnings-calendar fetch failed. FALL BACK TO "
                "GOOGLE SEARCH now and answer the asker's actual "
                "question (the report date) — do not substitute "
                "adjacent facts about the company. Say whether the "
                "date you find is company-confirmed or estimated."
            ),
        }

    if not result.get("next") and not result.get("last"):
        return {
            "status": "no_data",
            "symbol": symbol,
            "error": (
                f"No earnings-calendar rows for {symbol} in the "
                f"-30d/+120d window (unconfirmed date, foreign "
                f"listing, or unrecognized ticker). FALL BACK TO "
                f"GOOGLE SEARCH now and answer the actual date "
                f"question — flag whether the date is confirmed or "
                f"an estimate. Do not dodge into adjacent facts."
            ),
        }

    for key in ("next", "last"):
        row = result.get(key)
        if isinstance(row, dict) and row.get("date"):
            row["when"] = _relative_day_et(str(row["date"]), row.get("timing") or "")
    return {
        "status": "ok",
        **result,
        "as_of": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
    }


def reconcile_earnings_with_snapshot(edate: dict, snap: dict) -> bool:
    """Check the calendar feed's next report against Yahoo's in the same
    turn, in place. Returns True when anything changed.

    2026-10-26 audit A11: "when is MU earnings" answered "$43.39 EPS on
    $69.3B" from Finnhub while the snapshot beside it had Yahoo's $38.28 /
    $61.75B (Micron guided $38.15 / $61.5B), and stated Finnhub's projected
    Dec 15 as fact. Yahoo's consensus wins a disagreement; the date is
    called confirmed only when both feeds list it.

    When both feeds list the same report date, Yahoo's figures replace the
    calendar's whether or not they disagree, so every payload and every
    posted line of a turn carry one consensus (2026-11-17, audit run 13 A8:
    NVDA's was given as $2.53 on $111.28B and, two minutes later, as $2.47
    on $108.7B)."""
    nxt = (edate or {}).get("next")
    g = ((snap or {}).get("growth") or {}) if (snap or {}).get("status") == "ok" else {}
    if not isinstance(nxt, dict) or not nxt.get("date") or not g:
        return False
    changed = False
    nq = g.get("next_quarter") or {}
    fe, ye = nxt.get("eps_estimate"), nq.get("eps")
    try:
        differs = fe is not None and ye is not None and abs(float(fe) - ye) > 0.05 * abs(ye)
    except (TypeError, ValueError):
        differs = False
    # Yahoo's row is the same quarter only when its report date is near the
    # calendar's. In the hours after a report the calendar has moved on to
    # the next quarter and Yahoo has not: the two estimates then differ
    # because they are for different quarters.
    try:
        from datetime import date as _d
        _y = str((g.get("next_report") or {}).get("date") or "")[:10]
        if _y and abs((_d.fromisoformat(_y) - _d.fromisoformat(str(nxt["date"])[:10])).days) > 14:
            differs = False
    except ValueError:
        pass
    if differs:
        nxt["eps_estimate"] = ye
        nxt["revenue_estimate"] = nq.get("revenue")
        nxt["consensus_source"] = ("Yahoo analyst consensus; the calendar feed's estimate "
                                   "disagreed with it and is not used")
        changed = True
    ydate = (g.get("next_report") or {}).get("date")
    if ydate and ydate[:10] == str(nxt["date"])[:10]:
        for key, value in (("eps_estimate", ye), ("revenue_estimate", nq.get("revenue"))):
            if value is not None and nxt.get(key) != value:
                nxt[key] = value
                nxt.setdefault("consensus_source", "Yahoo analyst consensus")
                changed = True
        nxt["date_status"] = "listed by both the calendar feed and Yahoo"
    else:
        nxt["date_status"] = ("projected, not confirmed: say the date is expected, not set"
                              + (f" (Yahoo lists {ydate[:10]})" if ydate else ""))
        changed = True
    return changed


async def _execute_earnings_date_one_consensus(args: dict) -> dict:
    """`lookup_earnings_date` when the model calls it on its own: the same
    result, with its consensus checked against Yahoo's as the prefetch path
    does in phase 2. The snapshot is cached 15 minutes per symbol, and a
    slow or failed read leaves the calendar's figures as they were."""
    import asyncio
    out = await _execute_earnings_date(args)
    if not (isinstance(out, dict) and out.get("status") == "ok" and isinstance(out.get("next"), dict)):
        return out
    try:
        from report import ticker_snapshot as _ts
        sym = str(out.get("symbol") or (args or {}).get("symbol") or "")
        snap = await asyncio.wait_for(asyncio.to_thread(_ts.fetch, sym), timeout=6)
        reconcile_earnings_with_snapshot(out, snap)
        if (args or {}).get("several") and isinstance(snap, dict) and snap.get("growth"):
            # the year-ago figures, so the posted line gives growth first
            # (earnings_block.one_line); no snapshot is prefetched on this route
            out["growth"] = snap["growth"]
    except Exception as e:      # noqa: BLE001  (the date is still the answer)
        log.info(f"lookup_earnings_date: consensus not checked against Yahoo ({e})")
    return out


async def _execute_earnings_date_prefetch(args: dict) -> dict:
    """The router's earnings-date prefetch. For several companies in one
    question no snapshot is prefetched to check each consensus against, so
    this does it itself (`several`); for one, phase 2 does."""
    if (args or {}).get("several"):
        return await _execute_earnings_date_one_consensus(args)
    return await _execute_earnings_date(args)


def _relative_day_et(date_iso: str, timing: str = "", now=None) -> str:
    """'tomorrow (Thu Oct 1), before market open', in New York time. The
    model reads dates against the UTC clock and called a next-morning
    print 'today' at 10:45 PM ET (2026-09-30, ACN)."""
    from datetime import date as _date, datetime as _dt, timezone as _tz
    from zoneinfo import ZoneInfo
    try:
        d = _date.fromisoformat(date_iso[:10])
    except ValueError:
        return ""
    et = (now or _dt.now(_tz.utc)).astimezone(ZoneInfo("America/New_York"))
    today = et.date()
    n = (d - today).days
    rel = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(
        n, f"in {n} days" if n > 1 else f"{-n} days ago")
    out = f"{rel} ({d.strftime('%a %b')} {d.day})"
    out = f"{out}, {timing}" if timing else out
    # A report earlier today may have happened (2026-10-07: APLD and LEVI
    # were called "reports today after the close" 10-16 minutes after
    # release). The clock cannot say it has: see earnings_block.TIME_PASSED.
    from discord_bot.earnings_block import TIME_PASSED
    minutes = et.hour * 60 + et.minute
    t = (timing or "").lower()
    if n == 0 and (("after" in t and minutes >= 16 * 60 + 15)
                   or ("before" in t and minutes >= 9 * 60 + 30)):
        out += " " + TIME_PASSED
    return out


def _build_options_chain_tool():
    """FunctionDeclaration for `lookup_options_chain`. Returns aggregated
    options-chain stats (total call/put volume + OI, ATM IV, put-call
    ratios) for ONE expiration. Without `expiration`, returns the
    nearest expiration's summary plus the list of available expirations
    so the model can re-call for a further-out one.

    Sourced from Yahoo's v7 options endpoint (free, public, no auth).
    Yahoo rate-limits datacenter IPs intermittently — fetch failures
    return `{"status": "error", ...}` and the model should tell the
    asker the chain isn't available rather than inventing numbers.
    """
    from google.genai import types
    return types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="lookup_options_chain",
                description=_TOOL_DOCS["lookup_options_chain"] + (
                    "Aggregated options-chain stats for ONE expiration "
                    "of a stock / ETF / index. Returns total call + put "
                    "volume, total call + put open interest, ATM "
                    "implied volatility, put-call ratios (volume + OI), "
                    "and the list of available expirations.\n\n"
                    "USE for: 'what's the OI on SPY next week', 'NVDA "
                    "options volume for the June 12 expiration', 'put-"
                    "call ratio on QQQ', 'IV on SPY this Friday', AND "
                    "single-strike questions — pass `strike` + "
                    "`contract_type` for one contract's CURRENT OI / "
                    "volume / IV ('what's the OI on MSFT 400c 7/31', "
                    "'IV on the SPY 750 calls'). Snapshot only — there "
                    "is NO multi-day history, so a '5-day OI trend' "
                    "isn't available (say so; don't fabricate it).\n\n"
                    "Args:\n"
                    "  symbol: ticker (SPY, QQQ, NVDA, NDX, SPX, etc.)\n"
                    "  expiration: optional ISO date 'YYYY-MM-DD'. When "
                    "omitted, returns the NEAREST expiration + the "
                    "list of available expirations so you can re-call "
                    "for a further-out one if the asker meant 'next "
                    "week' / 'this Friday' / a specific date.\n"
                    "  strike: optional number. When set, returns that "
                    "ONE contract's stats instead of the aggregate.\n"
                    "  contract_type: 'call' or 'put' (default 'call'); "
                    "used with strike to pick the side.\n\n"
                    "Response carries `status` field: 'ok' / 'no_chain' "
                    "(Yahoo returned nothing — chain may not exist for "
                    "this symbol) / 'error' (fetch failed, rate-limit "
                    "or upstream issue). On 'no_chain' or 'error', "
                    "tell the asker the data isn't available — do NOT "
                    "invent OI / IV / volume numbers."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "symbol": types.Schema(
                            type=types.Type.STRING,
                            description="Ticker, e.g. 'SPY' or 'NDX'.",
                        ),
                        "expiration": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "Optional ISO date 'YYYY-MM-DD'. Omit "
                                "to get the nearest expiration's "
                                "summary + list of available dates."
                            ),
                        ),
                        "through_earnings": types.Schema(
                            type=types.Type.BOOLEAN,
                            description=(
                                "True for an earnings move: returns the first "
                                "expiry that settles after the next report "
                                "(covers_earnings says which). An expiry before "
                                "the report prices a different event."
                            ),
                        ),
                        "strike": types.Schema(
                            type=types.Type.NUMBER,
                            description=(
                                "Optional strike price. When set, "
                                "returns that ONE contract's current "
                                "OI / volume / IV instead of the "
                                "expiration aggregate."
                            ),
                        ),
                        "contract_type": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "'call' or 'put' (default 'call'). "
                                "Used with `strike` to pick the side."
                            ),
                        ),
                    },
                    required=["symbol"],
                ),
            )
        ]
    )


# The last chain summary with live quotes per (symbol, requested expiry),
# served with its time when the market is closed. 20 h covers the close to
# the next open.
_LAST_LIVE_CHAIN: dict = {}
_LAST_LIVE_CHAIN_TTL_S = 20 * 3600


def expiry_covering(expirations: list[str], report_date: str, timing: str = "") -> str | None:
    """The first expiry whose straddle prices the report: on or after a
    before-the-open date, strictly after an after-the-close (or unknown)
    one, since a same-day expiry settles hours before the numbers. Same
    rule as report/implied_move.py."""
    day = str(report_date)[:10]
    bmo = "before" in (timing or "").lower()
    return next((e for e in sorted(expirations) if (e >= day if bmo else e > day)), None)


async def _none():
    return None


async def _next_report(symbol: str) -> dict | None:
    """{'date', 'timing'} of the next report within 60 days, else None."""
    from datetime import date as _date
    from report import news_data as _nd
    try:
        res = await asyncio.to_thread(_nd.fetch_earnings_date_for_symbol, symbol)
    except Exception:
        return None
    row = (res or {}).get("next") or {}
    try:
        d = _date.fromisoformat(str(row.get("date") or "")[:10])
    except ValueError:
        return None
    if (d - _date.today()).days > 60:
        return None
    return {"date": d.isoformat(), "timing": row.get("timing") or ""}


# A strike in the asker's words. Plain ones carry a side or the word beside
# them ("675c", "$675 call", "strike 675"). A bare number ("0dte qqq 675 is
# $600") or "675 calls", which can also be a count, is read only when no
# plain one is there. A dollar amount alone is a price.
_STRIKE_NUM = r"\d{1,5}(?:\.\d{1,2})?"
_PLAIN_STRIKE_RE = re.compile(
    rf"(?<![\w.$/-])\$?(?P<n>{_STRIKE_NUM})(?:\s*(?P<side>[cp])\b|\s*-?\s*strike\s*(?P<side2>call|put)?"
    rf"|\s*(?P<side3>call|put)\b)"
    rf"|\bstrike(?:\s+price)?(?:\s+(?:of|at|is))?\s+\$?(?P<n2>{_STRIKE_NUM})\b", re.I)
_BARE_STRIKE_RE = re.compile(
    rf"(?<![\w.$/-])(?P<n>{_STRIKE_NUM})(?![\w%/:-]|[.,]\d|\s*%)(?:\s+(?P<side>calls|puts)\b)?"
    rf"|(?<!\w)\$(?P<n2>{_STRIKE_NUM})\s+(?P<side2>calls|puts)\b", re.I)
# Words that put the contract on another expiry than the nearest one.
_OTHER_EXPIRY_RE = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may(?=\s+\d)|june?|july?|aug(?:ust)?|sept?(?:ember)?"
    r"|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b|\b\d{1,2}/\d{1,2}\b"
    r"|\b(?:mon|tues|wednes|thurs|fri)day\b|\b(?:tomorrow|tmrw|next|weekly|weeklies|monthly|monthlies|leaps?|opex)\b"
    r"|\b(?:[1-9]\d*)\s*dte\b|\bexp(?:s|iry|iries|iring|ires?|iration\w*)?\b", re.I)


def asked_contracts(raw: dict, words: str, expiry_given: bool = False) -> list[dict]:
    """The contracts on this chain that the asker names, at most two strikes,
    each side they name or both. Nothing when it is not certain the chain is
    theirs: another or a second ticker in the words, or another expiry the
    model did not pass. A strike must be listed and within 20% of the
    underlying, so a premium is not read as one."""
    from discord_bot.ask_router import extract_tickers
    chain, spot = raw.get("chain") or {}, raw.get("underlying_spot_price")
    symbol = str(raw.get("underlying_symbol") or "").upper()
    if not words or not spot or (not expiry_given and _OTHER_EXPIRY_RE.search(words)):
        return []
    if set(extract_tickers(words)) - {symbol}:
        return []
    calls, puts = re.search(r"\bcalls?\b", words, re.I), re.search(r"\bputs?\b", words, re.I)
    default = "c" if calls and not puts else "p" if puts and not calls else ""

    def near(n: float) -> bool:
        return abs(n / spot - 1) <= 0.20

    found = [(float(m["n"] or m["n2"]), (m["side"] or m["side2"] or m["side3"] or default)[:1].lower())
             for m in _PLAIN_STRIKE_RE.finditer(words)]
    if not found:
        found = [(float(m["n"] or m["n2"]), (m["side"] or m["side2"] or default)[:1].lower())
                 for m in _BARE_STRIKE_RE.finditer(words)
                 # "10 calls" is a count
                 if not (m["side"] and float(m["n"]) <= 20)]
        found = [f for f in found if near(f[0])]
        if len({n for n, _ in found}) != 1:
            return []
    out: list[dict] = []
    for n, side in dict.fromkeys(f for f in found if near(f[0])):
        for name, key in (("call", "calls"), ("put", "puts")):
            hit = next((c for c in chain.get(key) or [] if c.get("strike") == n), None)
            if (side and side != name[0]) or not hit:
                continue
            if any(o["strike"] == n and o["contract_type"] == name for o in out):
                continue
            out.append({"symbol": symbol, "strike": n, "contract_type": name,
                        "expiration_iso": chain.get("expiration_iso"), **contract_worth(hit, name, spot)})
    return out[:4]


def contract_worth(contract: dict, contract_type: str, spot) -> dict:
    """What a contract's price is made of, in dollars (2026-12-28: "why are
    these calls so expensive, 0dte qqq 675 is $600", asked before the open,
    was put down to QQQ's share price. The $675 call was $584 in the money at
    the last close, and no figure in the turn said so). A last trade and the
    underlying's price can be hours apart, so only a live quote is split."""
    out: dict = {}
    strike, last = contract.get("strike"), contract.get("lastPrice")
    bid, ask = contract.get("bid") or 0, contract.get("ask") or 0
    out["live_quote"] = bid > 0 or ask > 0
    if last is not None:
        out["last_trade_per_contract"] = round(last * 100)
    if contract.get("last_trade_day"):
        out["last_trade_day"] = contract["last_trade_day"]
    if not strike or not spot:
        return out
    inside = max(0.0, (spot - strike) if contract_type == "call" else (strike - spot))
    out["underlying_price_used"] = round(float(spot), 2)
    out["in_the_money_per_contract"] = round(inside * 100)
    if bid > 0 and ask > 0:
        mid = (bid + ask) / 2
        out["mid_quote_per_contract"] = round(mid * 100)
        if mid >= inside:
            out["mid_quote_above_in_the_money_value"] = round((mid - inside) * 100)
    return out


_STALE_PRICE_NOTE = (
    " A contract price the asker sees now is most likely its last trade from the last session, not a live "
    "price (last_trade_day in asked_contracts says when it traded): say so before explaining why it looks "
    "high or low.")
_WORTH_NOTE = (
    " A contract's price is its in-the-money value plus what is paid for time and movement: for a call the "
    "underlying's price above the strike, for a put the strike above the underlying's price, times 100 shares.")


async def _execute_options_chain(args: dict) -> dict:
    """Run the lookup_options_chain tool call. `_asked`, set by the caller
    and never by the model, is the asker's own words: a strike they name
    comes back in `asked_contracts` even when the model asked for the whole
    expiration.

    Fetches via yfinance (which handles Yahoo's session-crumb gate),
    summarizes via market_data.summarize_options_chain. When
    `expiration` is provided as 'YYYY-MM-DD', resolves to the
    matching available expiration (yfinance returns ISO strings
    directly, no unix conversion needed). Returns an LLM-ready
    dict with status / summary / available_expirations.
    """
    from datetime import datetime
    from report import market_data as _md

    symbol = (args.get("symbol") or "").strip().upper()
    if not symbol:
        return {"status": "error", "error": "symbol is required"}

    expiration_iso = (args.get("expiration") or "").strip()
    want_report = (not expiration_iso
                   and str(args.get("through_earnings") or "").lower() in ("true", "1"))

    # Validate ISO date shape BEFORE the fetch so we can return a clean
    # error without spending a Yahoo call. yfinance is generally tolerant
    # of available_expirations being populated from a separate fetch but
    # we want fast-fail on bad input.
    if expiration_iso:
        try:
            datetime.strptime(expiration_iso, "%Y-%m-%d")
        except ValueError:
            # Get the available list so the model can re-call cleanly.
            # to_thread: yfinance does sync HTTP — never on the event loop.
            raw0 = await asyncio.to_thread(
                _md._fetch_yahoo_options_chain, symbol
            )
            return {
                "status": "error",
                "error": (
                    f"expiration {expiration_iso!r} is not ISO date "
                    f"'YYYY-MM-DD'. Available expirations follow."
                ),
                "available_expirations": (
                    (raw0 or {}).get("expiration_dates", [])[:12]
                ),
            }

    # to_thread: yfinance fetch = multiple sync HTTP round-trips (options
    # list + chain + fast_info). Blocking the event loop here froze the
    # whole bot for the fetch duration (2026-06-10 second-pass review).
    # The next report (for an earnings move) is looked up alongside the
    # first chain fetch, not before it.
    raw, report = await asyncio.gather(
        asyncio.to_thread(_md._fetch_yahoo_options_chain, symbol,
                          expiration_iso=(expiration_iso or None)),
        _next_report(symbol) if want_report else _none(),
    )
    if raw is None:
        return {
            "status": "error",
            "error": (
                f"yfinance options-chain fetch failed for {symbol} "
                f"(rate-limit or upstream issue). No live data — tell "
                f"the asker to check their broker."
            ),
        }

    expirations = raw.get("expiration_dates") or []
    covers = None
    if report and expirations:
        target = expiry_covering(expirations, report["date"], report.get("timing") or "")
        if target and target != ((raw.get("chain") or {}).get("expiration_iso")):
            again = await asyncio.to_thread(
                _md._fetch_yahoo_options_chain, symbol, expiration_iso=target)
            if again:
                raw = again
        # only claimed when the chain really is that expiry
        if target and ((raw.get("chain") or {}).get("expiration_iso")) == target:
            covers = {"report_date": report["date"], "timing": report.get("timing") or "",
                      "expiration": target,
                      "note": "first expiry that settles after the report, so its "
                              "straddle prices the earnings move"}
    if not expirations:
        return {
            "status": "no_chain",
            "symbol": symbol,
            "error": (
                f"yfinance returned no options expirations for {symbol}. "
                f"This symbol may not have listed options chains."
            ),
        }

    # Per-strike path (2026-07-29): current OI/volume/IV for ONE
    # contract. The chain we already fetched carries every strike; when
    # the asker names a specific strike we filter to it instead of only
    # returning the expiration aggregate. Snapshot only — no history.
    strike_raw = args.get("strike")
    if strike_raw not in (None, ""):
        try:
            want = float(strike_raw)
        except (TypeError, ValueError):
            want = None
        ctype = str(args.get("contract_type") or "call").strip().lower()
        side = "puts" if ctype in ("put", "puts", "p") else "calls"
        chain = raw.get("chain") or {}
        contracts = chain.get(side) or []
        avail = sorted({c.get("strike") for c in contracts
                        if c.get("strike") is not None})
        match = None
        if want is not None:
            match = next(
                (c for c in contracts
                 if c.get("strike") is not None
                 and abs(float(c["strike"]) - want) < 1e-6),
                None,
            )
        if match is None:
            return {
                "status": "no_strike",
                "symbol": symbol,
                "contract_type": "put" if side == "puts" else "call",
                "expiration_iso": chain.get("expiration_iso"),
                "error": (
                    f"no {('put' if side == 'puts' else 'call')} at strike "
                    f"{strike_raw} on {symbol} {chain.get('expiration_iso')}"
                ),
                "available_strikes": avail[:40],
                "as_of": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
            }
        # Off hours Yahoo serves a zero bid and ask, zero open interest and
        # a placeholder IV, which the bot called "current" (2026-10-26
        # audit A25). The chain summary already withholds those.
        live = (match.get("bid") or 0) > 0 or (match.get("ask") or 0) > 0
        out = {
            "status": "ok",
            "symbol": symbol,
            "contract": {
                "strike": match.get("strike"),
                "contract_type": "put" if side == "puts" else "call",
                "expiration_iso": chain.get("expiration_iso"),
                "open_interest": match.get("openInterest") if live else None,
                "volume": match.get("volume"),
                "implied_volatility": match.get("impliedVolatility") if live else None,
                "bid": match.get("bid"),
                "ask": match.get("ask"),
                "last_price": match.get("lastPrice"),
                "underlying_spot_price": raw.get("underlying_spot_price"),
                "live_quotes": live,
                **{k: v for k, v in contract_worth(
                    match, "put" if side == "puts" else "call",
                    raw.get("underlying_spot_price")).items() if k != "live_quote"},
            },
            "history_note": (
                "SNAPSHOT ONLY — this is the current OI/volume/IV. No "
                "multi-day history is available; for a 5-day OI trend "
                "tell the asker to pull it from their broker."
            ),
            "available_expirations": expirations[:12],
            "as_of": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        }
        if not live:
            out["quotes_note"] = (
                "This contract is not quoting right now (market closed or before the open): "
                "bid and ask are zero, so implied volatility and open interest are withheld. "
                "last_price is the contract's last trade, from last_trade_day when that is given and "
                "otherwise from an earlier session; say so and never call it the current price." + _WORTH_NOTE)
        return out

    summary = _md.summarize_options_chain(raw)
    as_of = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    key = (symbol, expiration_iso or (covers or {}).get("expiration") or "")
    out = {"status": "ok", "summary": summary,
           "available_expirations": expirations[:12], "as_of": as_of}
    if covers:
        out["covers_earnings"] = covers
    # Yahoo's nearest expiry comes back when the one asked for is not listed
    fetched = (raw.get("chain") or {}).get("expiration_iso")
    contracts = [] if expiration_iso and fetched != expiration_iso else asked_contracts(
        raw, str(args.get("_asked") or ""), expiry_given=bool(expiration_iso))
    if contracts:
        out["asked_contracts"] = contracts
    if summary.get("live_quotes"):
        now = time.monotonic()
        for k, (ts, _s, _a) in list(_LAST_LIVE_CHAIN.items()):
            if now - ts >= _LAST_LIVE_CHAIN_TTL_S:
                _LAST_LIVE_CHAIN.pop(k, None)
        _LAST_LIVE_CHAIN[key] = (now, summary, as_of)
        return out
    # No live quote anywhere: overnight or before the open. Serve the last
    # live read this process saw, labelled with its time, rather than
    # zeros (2026-10-01, ACN "ATM IV 0.8%, zero open interest").
    hit = _LAST_LIVE_CHAIN.get(key)
    if hit and time.monotonic() - hit[0] < _LAST_LIVE_CHAIN_TTL_S:
        return {**out, "summary": hit[1], "as_of": hit[2],
                "quotes_note": (f"Options are not quoting right now. The summary is the last live "
                                f"quotes, from {hit[2]}; say so."
                                + (_STALE_PRICE_NOTE + _WORTH_NOTE if contracts else ""))}
    return {**out, "quotes_note": (
        "Options are not quoting right now (market closed or before the open): there is no "
        "live bid, so implied volatility, open interest and the implied move are unavailable "
        "until quotes return. The volumes are the last session's. Do not quote IV or open "
        "interest from this." + _STALE_PRICE_NOTE + _WORTH_NOTE)}


def _build_fantasy_league_tool():
    """FunctionDeclaration for `lookup_fantasy_league` — live data from
    the room's Sleeper league (settings.sleeper_league_id). Registered
    only when the league id is configured."""
    from google.genai import types
    return types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="lookup_fantasy_league",
                description=_TOOL_DOCS["lookup_fantasy_league"] + (
                    "Live data from the room's Sleeper fantasy football "
                    "league (Omnibeta Degens). Use for ANY question "
                    "about the fantasy league: standings, records, "
                    "matchup scores, rosters, waiver/trade activity, "
                    "draft picks, who's trending, projections. Managers "
                    "are resolved to their Discord identities.\n"
                    "`topic` (required): 'league' (settings + who's in "
                    "it) | 'standings' (records + points) | 'table' (the "
                    "league table computed from the weekly scores, for the "
                    "current week or a past one via `week`: seed, record, "
                    "points for and against, each team's remaining opponents, "
                    "playoff odds and expected wins. USE THIS for standings "
                    "at a past week, strength of schedule and playoff "
                    "chances; never work those out yourself) | 'strength' "
                    "(how good each ROSTER is: every team's best lineup at "
                    "full health and with who is playing now, from each "
                    "player's average in the games he played, with the "
                    "position group that makes it strong or thin. USE THIS "
                    "for best or worst team or roster, power rankings and "
                    "'if everyone were healthy'. Points scored so far are "
                    "not a roster's quality) | 'trade' (what a trade "
                    "does to each side's best lineup, from season averages: "
                    "pass the players in `players`. USE THIS for 'should I "
                    "trade X for Y', 'is this trade fair' and 'what is X "
                    "worth'; one week's projections do not value a "
                    "trade) | 'matchups' "
                    "(every game: scores, margins, who's left to play, "
                    "standouts, projected finals) | 'roster' (one manager's "
                    "starters + bench — requires `member`) | "
                    "'transactions' (waivers/trades/FAAB, recent) | "
                    "'draft' (all picks + rosters_by_manager; USE THIS for draft grading/review/who-drafted-best questions, NOT standings, which is all zeros pre-season) | 'trending' (adds/drops across "
                    "all of Sleeper) | 'projections' (projected PPR "
                    "points; optional `member` for their starters AND "
                    "bench, slot-tagged) | 'stats' (what players ACTUALLY "
                    "scored that week, each with its projection beside it: "
                    "'what did he put up', 'who beat their projection'; "
                    "optional `member`, else the week's top scorers "
                    "league-wide) | 'situation' (requires `member`: "
                    "that manager's whole week in one payload: roster with "
                    "projections and slots, this week's opponent with their "
                    "lineup, record, standings. Start here for any "
                    "start/sit, matchup, outlook or 'how am I doing' "
                    "question).\n"
                    "`week`: NFL week number (defaults to the current "
                    "week).\n"
                    "`member`: a Discord username/display name or "
                    "Sleeper name, for topic='roster', 'projections' or "
                    "'situation'."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "topic": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "league | standings | table | strength | trade | matchups | "
                                "roster | transactions | draft | trending "
                                "| projections | stats | situation"
                            ),
                        ),
                        "week": types.Schema(
                            type=types.Type.INTEGER,
                            description="NFL week (default: current).",
                        ),
                        "member": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "Manager to look up (discord or sleeper "
                                "name) — for roster/projections/stats."
                            ),
                        ),
                        "players": types.Schema(
                            type=types.Type.STRING,
                            description=(
                                "projections and trade: text naming players "
                                "(\"Wilson or Odunze\"); returns each "
                                "rostered player named, with projection, "
                                "team and the manager who has him."
                            ),
                        ),
                    },
                    required=["topic"],
                ),
            )
        ]
    )


async def _execute_fantasy_league(args: dict) -> dict:
    """Run the lookup_fantasy_league tool call. All Sleeper I/O is
    synchronous urllib in report/sleeper_data — run in a thread. Player
    IDs translate through the sleeper_players DB cache, lazily refreshed
    on first use / when older than 26h (the daily scheduler job is the
    primary refresher; this is the backstop)."""
    from report import sleeper_data as _sd

    league_id = (settings.sleeper_league_id or "").strip()
    if not league_id:
        return {
            "status": "error",
            "error": (
                "fantasy league not configured (SLEEPER_LEAGUE_ID unset) "
                "— say the fantasy lookup isn't available."
            ),
        }

    def _sync() -> dict:
        age = db.sleeper_players_cache_age_hours()
        if age is None or age > 26:
            try:
                n = db.upsert_sleeper_players(_sd.fetch_players_trimmed())
                log.info(f"sleeper players cache refreshed ({n} rows)")
            except Exception as e:
                # stale cache still translates most ids; empty cache
                # degrades to raw ids, which the payload surfaces
                log.warning(f"sleeper players cache refresh failed: {e}")
        return _sd.build_topic_payload(
            league_id,
            (args.get("topic") or "standings"),
            week=args.get("week"),
            member=(args.get("member") or "").strip() or None,
            player_name_resolver=db.get_sleeper_player_names,
            players=(args.get("players") or "").strip() or None,
        )

    try:
        result = await asyncio.to_thread(_sync)
    except Exception as e:
        log.warning(f"lookup_fantasy_league failed: {e}")
        return {
            "status": "error",
            "error": (
                f"Sleeper API unavailable ({str(e)[:120]}) — say the "
                "lookup failed. Do NOT invent league data."
            ),
        }
    return result


def _build_market_price_tool():
    """FunctionDeclaration for `lookup_market_price`. Routes symbols
    to Finnhub (stocks) or Binance.US (crypto) based on a hardcoded
    allowlist. Returns a session-labeled snapshot."""
    from google.genai import types
    return types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="lookup_market_price",
                description=_TOOL_DOCS["lookup_market_price"] + (
                    "Get prices for stocks / ETFs / indices and crypto. "
                    "Pass a list of symbols (cap 10 per call). Response "
                    "includes per-symbol price, change_pct, source, "
                    "data_freshness, plus a session label ('OPEN' | "
                    "'PRE-MARKET' | 'AFTER-HOURS' | 'WEEKEND-CLOSED').\n\n"
                    "DATA FRESHNESS PER SYMBOL — check `data_freshness` "
                    "on each quote before phrasing the move:\n"
                    "  - 'live_regular_session' — OPEN-session live "
                    "Finnhub price. Describe as 'session-to-date' or "
                    "'right now'.\n"
                    "  - 'live_extended_hours' — Yahoo extended-hours "
                    "print. `price` is the actual last AH/PRE trade; "
                    "after hours `change_pct` is the regular session's own move "
                    "(today's close vs the prior close) and "
                    "`change_incl_after_hours_pct` adds the AH print; before the "
                    "open `change_pct` is from the latest close; "
                    "`extended_hours_change_pct` is the AH "
                    "move from today's regular close; "
                    "`regular_session_close` is today's 4 PM close. "
                    "Describe as 'after-hours at $X (closed $Y, then "
                    "moved Z% in AH)'.\n"
                    "  - 'regular_session_close' — Finnhub fallback "
                    "when Yahoo AH/PRE data was unavailable. `price` "
                    "is the 4 PM close. Tell the asker the AH/PRE "
                    "print is not in your feed; quote the cash close "
                    "as a reference. Do NOT phrase as 'after-hours "
                    "at $X' — it's the 4 PM close.\n"
                    "  - 'last_trade' — the stock has not traded since "
                    "`last_trade_date`. `price` is that day's, and its move "
                    "is `change_on_last_trade_day_pct`. Say it last traded "
                    "on that date; never call it today's price or move.\n"
                    "Index names (VIX, NDX, SPX, RUT) are priced as Yahoo's "
                    "index (^VIX, ^NDX, ^GSPC, ^RUT).\n\n"
                    "`stock_quote_data_caveat` on the top-level "
                    "response will flag if any stock fell back to the "
                    "regular close. None when every stock has live "
                    "extended-hours data or session is OPEN.\n\n"
                    "Crypto IS live 24/7 regardless of session - "
                    "phrase BTC/ETH normally.\n\n"
                    "Use for 'what's TSLA at', 'how's BTC doing', "
                    "'is SPY green today', 'GTLB after earnings'."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "symbols": types.Schema(
                            type=types.Type.ARRAY,
                            items=types.Schema(type=types.Type.STRING),
                            description="Symbol tickers, e.g. ['TSLA', 'BTC'].",
                        ),
                        "with_volume": types.Schema(
                            type=types.Type.BOOLEAN,
                            description=("Also return each symbol's volume today so far and its "
                                         "20-day average daily volume (a volume question)."),
                        ),
                        "crypto": types.Schema(
                            type=types.Type.BOOLEAN,
                            description=("True when the asker means a crypto token or coin "
                                         "('$tree token'): a symbol a stock also uses is priced "
                                         "as the coin."),
                        ),
                    },
                ),
            )
        ]
    )


def _index_alias(sym: str) -> str:
    """An index under the room's name ("VIX", "NDX", "SPX") as Yahoo's
    caret symbol, when no stock is listed under that name.

    2026-11-29 audit run 14 A3/A4: the model asked its own price tool for
    "VIX" and "NDX", which went to Finnhub and Binance, came back "no live
    feed", and the answers took VIX levels from web pages ("last over 30 in
    March" on a day it printed 40). "DOW" is Dow Inc. and stays a stock."""
    from discord_bot import ask_router as _r
    target = _r.INDEX_SYMBOLS.get(sym)
    if not target:
        return sym
    try:
        from discord_bot import listed_symbols as _ls
        if _ls.is_listed(sym):
            return sym
    except Exception:
        pass
    return target


def _et_date(ts):
    """The New York date of a unix timestamp, or None (Finnhub sends 0 for
    a symbol it has no trade for)."""
    if not ts:
        return None
    try:
        if int(ts) % 86400 == 0:
            # Finnhub stamps a thin stock's quote at midnight UTC of the
            # trading day (ACCH, 2026-12-01: Friday's trade read 00:00 UTC
            # Nov 27), which in New York is the evening before
            return datetime.fromtimestamp(int(ts), timezone.utc).date()
        import pytz
        return datetime.fromtimestamp(int(ts), pytz.UTC).astimezone(
            pytz.timezone("America/New_York")).date()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


# An index's regular session is over by this New York hour: the VIX's last
# regular print is 4:15 PM and a late settlement print of a cash index can
# be stamped after 5:00. A print after it belongs to the overnight session
# (the VIX's starts at 8:15 PM), which the S&P 500 does not have.
_INDEX_SESSION_OVER_HOUR = 18
# A print older than this is not the level now: the index's own market has
# closed (the Nikkei's last print at 8 AM New York is its close).
_INDEX_LIVE_MAX_AGE_S = 45 * 60


def mark_live_index(q: dict, last_ts, session_code: str, expected, now_ts: float | None = None) -> dict:
    """An index quote printed after the last regular session ended, labelled
    as a live print.

    2026-12-13 audit run 17 A1: at 8:09 AM ET on 12-11 the VIX was posted as
    "VIX last close 25.71 (-2.0% that session)". It had closed at 26.23, up
    26.5%. The VIX is computed overnight, so before the open Yahoo's last
    print is that morning's and its move is from the last close. The S&P
    500 and Nasdaq-100 are not computed overnight: their last print is the
    close, and they are left alone here."""
    if session_code == "OPEN" or not last_ts or expected is None:
        return q
    try:
        import pytz
        at = datetime.fromtimestamp(int(last_ts), pytz.UTC).astimezone(pytz.timezone("America/New_York"))
        if now_ts is not None and float(now_ts) - int(last_ts) > _INDEX_LIVE_MAX_AGE_S:
            return q
    except (TypeError, ValueError, OverflowError, OSError):
        return q
    if at.date() > expected or (at.date() == expected and at.hour >= _INDEX_SESSION_OVER_HOUR):
        q["data_freshness"] = "live_outside_session"
        q["note"] = ("a live print outside the regular session: price is the level now and "
                     "change_pct is the move from the last close, not the last session's move")
    return q


def mark_last_trade(q: dict, traded_on, expected) -> dict:
    """A stock quote whose last trade is from a session before the latest
    one, labelled as that day's price.

    2026-11-29 audit run 14 A6: Finnhub served an OTC stock's quote from
    one and two sessions back, and the answers called it today's close and
    today's move. Finnhub's `dp` is the move on the day of the last trade,
    so `change_pct` (which every reader takes as the latest session's) is
    moved to `change_on_last_trade_day_pct`."""
    if traded_on is None or expected is None or traded_on >= expected:
        return q
    q["data_freshness"] = "last_trade"
    q["last_trade_date"] = traded_on.isoformat()
    q["change_on_last_trade_day_pct"] = q.pop("change_pct", None)
    q["note"] = (f"no trade since {traded_on:%a %b} {traded_on.day}: this is that day's price, "
                 f"not today's, and the move is that day's")
    return q


async def _execute_market_price(args: dict) -> dict:
    """Run the lookup_market_price tool call.

    Routes each symbol to Finnhub or Binance.US, collects per-symbol
    responses, prepends a session label so the model can phrase
    correctly. Per-symbol failures don't sink the batch.
    """
    from datetime import datetime
    import pytz
    from report import market_data as _md

    symbols_in = args.get("symbols")
    if not symbols_in or not isinstance(symbols_in, list):
        return {"status": "error", "error": "symbols list cannot be empty"}

    symbols = [str(s).strip().upper() for s in symbols_in if isinstance(s, str) and str(s).strip()]
    if not symbols:
        return {"status": "error", "error": "symbols list cannot be empty"}
    # an index asked by its name is priced as Yahoo's index
    symbols = list(dict.fromkeys(_index_alias(s) for s in symbols))

    truncated_to = None
    if len(symbols) > 10:
        symbols = symbols[:10]
        truncated_to = 10

    # Session label from existing market_data helper. The helper returns
    # BOTH a short code AND an explanatory note — previously we threw the
    # note away (`_note`) and only kept the code. That meant Gemini saw
    # session=AFTER-HOURS + a price but no warning that the Finnhub /quote
    # response on AH/PRE is the regular-session CLOSE, not a live extended-
    # hours print. Wock asked about TSLA/GTLB after-hours on 2026-06-02
    # and got the 4 PM close quoted as if it were the live AH print. The
    # note now flows through to the tool response + an AH/PRE-specific
    # data-quality warning gets appended so the model phrases correctly.
    et = pytz.timezone("America/New_York")
    now_et = datetime.utcnow().replace(tzinfo=pytz.UTC).astimezone(et)
    try:
        session_code, session_note = _md._session_label(now_et)
    except Exception:
        session_code = "UNKNOWN"
        session_note = ""

    # Stock-quote data-quality caveat for sessions where Finnhub /quote
    # does NOT return live extended-hours data. The price field for a
    # stock on AFTER-HOURS / PRE-MARKET / WEEKEND-CLOSED is the most
    # recent REGULAR-session close, not the live extended-hours print.
    # Crypto via Binance.US is always live so this caveat doesn't apply
    # to it — the model should still phrase BTC/ETH as 'right now'.
    quote_data_caveat = ""
    if session_code == "AFTER-HOURS":
        quote_data_caveat = (
            "STOCK PRICES BELOW = today's regular-session CLOSE (4 PM ET). "
            "Finnhub /quote does NOT return live after-hours prints. If the "
            "asker explicitly wants after-hours movement (e.g. on an earnings "
            "name like GTLB / NVDA / MSFT that reported AMC), tell them the "
            "AH print is not in your data feed and quote the cash close as "
            "a reference point. Don't phrase the price as 'after-hours at $X' "
            "— it's the 4 PM close. Crypto prices ARE live."
        )
    elif session_code in ("PRE-MARKET", "WEEKEND-CLOSED"):
        # The day the close belongs to is named: on a Monday morning it is
        # not yesterday's, and on a market holiday it is not Friday's
        # (2026-11-22, before Thanksgiving).
        try:
            _last_day = f"{_md.last_session_day(now_et):%A}"
        except Exception:
            _last_day = "the last session"
        if session_code == "PRE-MARKET":
            quote_data_caveat = (
                f"STOCK PRICES BELOW = {_last_day.upper()}'S regular-session close. Finnhub "
                "/quote does NOT return live pre-market prints. Phrase as "
                f"'{_last_day}'s close' not 'pre-market price at $X'. Crypto prices "
                "ARE live."
            )
        else:
            quote_data_caveat = (
                f"STOCK PRICES BELOW = {_last_day.upper()}'S regular-session close. Markets "
                "are closed today (a weekend or a market holiday). Crypto prices ARE live."
            )

    timestamp = now_et.strftime("%Y-%m-%d %H:%M %Z")
    # the session a current quote belongs to: a stock whose last trade is
    # older is labelled with its own date (mark_last_trade)
    try:
        expected_day = _md.last_session_day(now_et)
    except Exception:
        expected_day = None

    crypto_first = bool(args.get("crypto"))
    quotes: list[dict] = []
    for sym in symbols:
        cq = (await _crypto_quote(sym, deep=True)
              if crypto_first and sym not in _CRYPTO_SYMBOLS else None)
        if cq:
            quotes.append(cq)
        elif sym in _CRYPTO_SYMBOLS:
            cq = await _crypto_quote(sym)
            if cq:
                quotes.append(cq)
            else:
                quotes.append({
                    "symbol": sym,
                    "error": f"no live feed for {sym} (Binance.US quote "
                             f"unavailable right now)",
                })
        else:
            # During AFTER-HOURS / PRE-MARKET, try Yahoo first — it
            # surfaces the actual extended-hours print via the v8
            # chart endpoint. Yahoo can rate-limit datacenter IPs
            # intermittently; fall back to Finnhub on any failure or
            # if Yahoo's reported session doesn't match what we expect.
            yh = None
            expected_yh_session = (
                "post" if session_code == "AFTER-HOURS"
                else "pre" if session_code == "PRE-MARKET"
                else None
            )
            if expected_yh_session:
                try:
                    # to_thread: sync urllib I/O — never on the event loop.
                    yh = await asyncio.to_thread(
                        _md._fetch_yahoo_extended_hours, sym
                    )
                except Exception as e:
                    log.info(f"yahoo AH lookup for {sym} raised: {e}")
                    yh = None

            # Use Yahoo's extended-hours print iff it actually returned
            # a bar from the expected session. Otherwise fall through
            # to Finnhub (regular-session close).
            if (
                yh
                and yh.get("last_session") == expected_yh_session
                and yh.get("last_price") is not None
                and yh.get("regular_close")
                and yh.get("prev_close")
            ):
                last_price = float(yh["last_price"])
                regular_close = float(yh["regular_close"])
                prev_close = float(yh["prev_close"])
                # change_pct vs prior REGULAR close (so the asker
                # sees the full day-over-day move including the AH
                # action). Also surface ah_change_pct = AH move from
                # the regular close so the model can describe both:
                # "GTLB closed +X% then dropped Y% after-hours."
                if expected_yh_session == "pre":
                    # Before the open, Yahoo's regular_close IS the latest
                    # close and prev_close is the session before it. The move
                    # was measured across two sessions: QQQ "-3.2% pre-market"
                    # when it was -1.23%, NVDA -2.1% for -0.3% (2026-10-18
                    # audit A14). Measure from the latest close.
                    prev_close = regular_close
                change_pct = (
                    (last_price - prev_close) / prev_close * 100.0
                    if prev_close
                    else None
                )
                ah_change_pct = (
                    (last_price - regular_close) / regular_close * 100.0
                    if regular_close
                    else None
                )
                q = {
                    "symbol": sym,
                    "price": last_price,
                    "change_pct": change_pct,
                    "prev_close": prev_close,
                    "regular_session_close": regular_close,
                    "extended_hours_change_pct": ah_change_pct,
                    "source": "yahoo_extended_hours",
                    "data_freshness": "live_extended_hours",
                }
                if expected_yh_session == "post":
                    # "up 1.4% today" after hours was the close-to-close move
                    # plus the after-hours print; POWL had closed down 0.5%
                    # (2026-10-26 audit A26). change_pct is the session's own
                    # move; the after-hours move stays separate.
                    q["change_pct"] = (regular_close - prev_close) / prev_close * 100.0
                    q["change_incl_after_hours_pct"] = change_pct
                quotes.append(q)
                continue

            # Index and yield symbols (^TNX, ^GSPC) are Yahoo's: Finnhub has
            # none of them and every one came back no_data, so yields were
            # taken from Google (2026-10-08 audit).
            if sym.startswith("^"):
                try:
                    yi = yh or await asyncio.to_thread(_md._fetch_yahoo_extended_hours, sym)
                except Exception as e:
                    log.info(f"yahoo index quote for {sym} raised: {e}")
                    yi = None
                if yi and yi.get("last_price") is not None:
                    lp, pc = float(yi["last_price"]), yi.get("prev_close")
                    if sym in ("^TNX", "^FVX", "^TYX", "^IRX"):
                        # a yield: its move is in basis points, not a percent of itself
                        quotes.append({
                            "symbol": sym, "price": lp, "yield_pct": lp, "prev_close": pc,
                            "change_bps": round((lp - float(pc)) * 100.0, 1) if pc else None,
                            "source": "yahoo",
                            "note": "a Treasury yield index: yield_pct is the yield in percent; "
                                    "its move is change_bps (basis points)"})
                    else:
                        quotes.append(mark_live_index({
                            "symbol": sym, "price": lp,
                            "change_pct": ((lp - float(pc)) / float(pc) * 100.0) if pc else None,
                            "prev_close": pc, "source": "yahoo"},
                            yi.get("last_timestamp"), session_code, expected_day,
                            now_ts=now_et.timestamp()))
                else:
                    quotes.append({"symbol": sym, "error": f"no Yahoo quote for {sym} right now"})
                continue
            try:
                # to_thread: sync urllib I/O — never on the event loop.
                data = await asyncio.to_thread(_md._fetch_finnhub_quote, sym)
            except Exception as e:
                data = None
                log.info(f"finnhub quote for {sym} raised: {e}")
            if not data:
                # Not a resolvable US stock — try a Binance.US crypto
                # pair before giving up (dynamic crypto coverage: SUI,
                # PEPE, new listings that aren't in the priority set).
                cq = await _crypto_quote(sym)
                if cq:
                    quotes.append(cq)
                    continue
                # Finnhub misses some listings (SpaceX, SPCX, listed 6/12/26:
                # the bot called it "not a recognized US stock" and then an
                # ETF, 2026-10-18 audit A9). Yahoo's chart before giving up.
                try:
                    yq = yh or await asyncio.to_thread(_md._fetch_yahoo_extended_hours, sym)
                except Exception as e:
                    log.info(f"yahoo fallback quote for {sym} raised: {e}")
                    yq = None
                if yq and yq.get("last_price") is not None:
                    lp = float(yq["last_price"])
                    pc = yq.get("prev_close")
                    quotes.append(mark_last_trade({
                        "symbol": sym, "price": lp,
                        "change_pct": ((lp - float(pc)) / float(pc) * 100.0) if pc else None,
                        "prev_close": pc, "source": "yahoo",
                        "data_freshness": ("live_regular_session" if yq.get("last_session") == "regular"
                                           else "last_print"),
                    }, _et_date(yq.get("last_timestamp")), expected_day))
                    continue
                quotes.append({
                    "symbol": sym,
                    "error": f"no live feed for {sym} — not a recognized "
                             f"US stock or Binance.US crypto pair",
                })
                continue
            traded_on = _et_date(data.get("as_of"))
            if traded_on and expected_day and traded_on < expected_day:
                # Finnhub's last trade is from an earlier session. Yahoo
                # may carry a later one (thin and OTC names).
                try:
                    yq = yh or await asyncio.to_thread(_md._fetch_yahoo_extended_hours, sym)
                except Exception as e:
                    log.info(f"yahoo check of a stale quote for {sym} raised: {e}")
                    yq = None
                y_on = _et_date((yq or {}).get("last_timestamp"))
                if yq and yq.get("last_price") is not None and y_on and y_on >= expected_day:
                    lp, pc = float(yq["last_price"]), yq.get("prev_close")
                    quotes.append({
                        "symbol": sym, "price": lp,
                        "change_pct": ((lp - float(pc)) / float(pc) * 100.0) if pc else None,
                        "prev_close": pc, "source": "yahoo",
                        "data_freshness": ("live_regular_session"
                                           if session_code == "OPEN" and yq.get("last_session") == "regular"
                                           else "last_print"),
                    })
                    continue
            quotes.append(mark_last_trade({
                "symbol": sym,
                "price": data.get("price"),
                "change_pct": data.get("change_pct"),
                "prev_close": data.get("prev_close"),
                "source": "finnhub",
                # During extended-hours sessions, Finnhub /quote is the
                # regular-session close (not live). Tag it so Gemini
                # can phrase correctly even when symbols mix sources.
                "data_freshness": (
                    "regular_session_close"
                    if session_code in ("AFTER-HOURS", "PRE-MARKET",
                                        "WEEKEND-CLOSED")
                    else "live_regular_session"
                ),
            }, traded_on, expected_day))

    # On the day of a split the feeds' previous close is still the unsplit
    # price (report/market_data.py, 2026-11-26: SNDK "-88.4% from the last
    # close"). Only a move too large for an ordinary session is checked.
    async def _split(q):
        try:
            price, pc = float(q["price"]), float(q["prev_close"])
            if not pc or _md.SPLIT_SUSPECT[0] <= price / pc <= _md.SPLIT_SUSPECT[1]:
                return
            restated = await asyncio.to_thread(_md.restated_last_close, q["symbol"])
            hit = _md.split_base(price, pc, restated)
            if hit:
                _md.restate_quote(q, *hit)
        except Exception as e:
            log.info(f"split check for {q.get('symbol')} failed (non-fatal): {e}")
    await asyncio.gather(*(_split(q) for q in quotes
                           if q.get("price") is not None and q.get("prev_close")
                           and q.get("source") in ("finnhub", "yahoo", "yahoo_extended_hours")
                           and not str(q.get("symbol") or "").startswith("^")))

    # Caveat applicability depends on how Yahoo did:
    #   all stocks got live AH/PRE data       -> drop the caveat
    #   all stocks fell back to Finnhub close -> keep the original caveat
    #   mixed (some live AH, some stale)      -> narrow caveat to stale ones
    if quote_data_caveat and quotes:
        stock_quotes = [q for q in quotes if q.get("source") != "binance"
                        and "error" not in q]
        if stock_quotes:
            live_ah_count = sum(
                1 for q in stock_quotes
                if q.get("data_freshness") == "live_extended_hours"
            )
            stale_symbols = [
                q["symbol"] for q in stock_quotes
                if q.get("data_freshness") == "regular_session_close"
            ]
            if live_ah_count == len(stock_quotes):
                # All stocks have live AH/PRE data — caveat doesn't apply.
                quote_data_caveat = None
            elif live_ah_count > 0 and stale_symbols:
                # Mixed — narrow the caveat to the stale ones.
                quote_data_caveat = (
                    f"PARTIAL DATA: {','.join(stale_symbols)} fell back to "
                    f"Finnhub regular-session close (Yahoo AH/PRE data was "
                    f"unavailable for those tickers). Other tickers have "
                    f"LIVE extended-hours prints. Per-symbol data_freshness "
                    f"field tells you which is which."
                )
            # else: all stocks stale -> keep original Fix A caveat unchanged

    # Status like every other executor (2026-09-09): "ok" when at least
    # one symbol priced, "no_data" when every symbol failed. The phase-7
    # price backstop gates on status == "ok" and had never seen one.
    # Volume today against the 20-day average (2026-10-18 audit A15:
    # "how is today's volume" had no volume figure to give).
    if args.get("with_volume"):
        async def _vol(q):
            if q.get("price") is None or q["symbol"] in _CRYPTO_SYMBOLS:
                return
            v = await asyncio.to_thread(_md.volume_vs_average, q["symbol"])
            if v:
                q["volume"] = v
        await asyncio.gather(*(_vol(q) for q in quotes), return_exceptions=True)

    priced = any("price" in q and q.get("price") is not None for q in quotes)
    result = {
        "status": "ok" if priced else "no_data",
        "session": session_code,
        "session_note": session_note,
        "stock_quote_data_caveat": quote_data_caveat or None,
        "timestamp": timestamp,
        "quotes": quotes,
    }
    if truncated_to is not None:
        result["truncated_to"] = truncated_to
    return result


def _build_room_positions_tool():
    """FunctionDeclaration for `lookup_room_positions`: the crowding
    view over the member trade ledger (2026-09-04). One query, the two
    ledger traps baked in, the entry-bias caveat in the payload."""
    from google.genai import types
    return types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="lookup_room_positions",
                description=_TOOL_DOCS["lookup_room_positions"] + (
                    "\n\nResponse shape: {status, window_days, active_members, "
                    "positions: [{ticker, members_entered, members_exited, entries, exits, "
                    "members_entered_not_exited, share_of_active_members}], note}. "
                    "Sorted by members_entered desc."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "days": types.Schema(
                            type=types.Type.INTEGER,
                            description="Lookback window in days (default 14, max 90). "
                                        "Use 3 for 'right now / this week'.",
                        ),
                        "min_members": types.Schema(
                            type=types.Type.INTEGER,
                            description="Only tickers with at least this many distinct "
                                        "members (default 2).",
                        ),
                        "ticker": types.Schema(
                            type=types.Type.STRING,
                            description="One symbol: who holds it. Returns {status, ticker, "
                                        "window_days, lines}, where lines are the answer as "
                                        "computed from the log (each holder, exits posted, "
                                        "expiries). Use it instead of SQL for any question "
                                        "about who is in one name.",
                        ),
                    },
                ),
            )
        ]
    )


async def _execute_room_positions(args: dict) -> dict:
    """Run the lookup_room_positions tool call. SQLite via to_thread."""
    try:
        days = int(args.get("days") or 14)
    except (TypeError, ValueError):
        days = 14
    try:
        min_members = int(args.get("min_members") or 2)
    except (TypeError, ValueError):
        min_members = 2
    sym = str(args.get("ticker") or "").strip().upper().lstrip("$")
    if sym:
        # one symbol: the log read as positions (analyst_log/holdings.py),
        # rendered by the same code that answers "who holds X" directly
        from discord_bot import holdings_question as _hq
        try:
            res = await asyncio.to_thread(
                db.room_holdings, ticker=sym, days=max(days, _hq.WINDOW_DAYS))
        except Exception as e:
            log.warning(f"lookup_room_positions ticker={sym} failed: {e}")
            return {"status": "error",
                    "error": f"ledger query failed ({str(e)[:120]}); say the lookup failed, "
                             "do not guess who is in what."}
        return {"status": "ok" if (res["held"] or res["closed"] or res["expired"]) else "empty",
                "ticker": sym, "window_days": res["window_days"], "lines": _hq.lines(res),
                "note": "These lines are computed from the trade log. State them as they are: "
                        "who holds it, the exits posted, the expiries. Do not add a holder, "
                        "an exit or a size the lines do not carry."}
    try:
        res = await asyncio.to_thread(db.get_room_positions, days, min_members)
    except Exception as e:
        log.warning(f"lookup_room_positions failed: {e}")
        return {"status": "error",
                "error": f"ledger query failed ({str(e)[:120]}); say the lookup failed, "
                         "do not guess who is in what."}
    res["status"] = "ok" if res.get("positions") else "empty"
    if res["status"] == "empty":
        res["note"] = (f"No ticker had {min_members}+ distinct members logging an entry in "
                       f"the last {days} days. Say the room is not crowded into anything on "
                       "the ledger; do NOT infer positions from chat.")
    return res


def _build_treasury_auctions_tool():
    """FunctionDeclaration for `lookup_treasury_auctions` (TreasuryDirect,
    2026-10-08 audit)."""
    from google.genai import types
    return types.Tool(function_declarations=[types.FunctionDeclaration(
        name="lookup_treasury_auctions",
        description=_TOOL_DOCS["lookup_treasury_auctions"],
        parameters=types.Schema(type=types.Type.OBJECT, properties={
            "term": types.Schema(type=types.Type.STRING, description=(
                "Optional tenor, e.g. '10-Year', '30-Year', '13-Week'. Omit for every "
                "auction in the window.")),
            "days": types.Schema(type=types.Type.INTEGER, description=(
                "Days of results to read, default 10.")),
        }),
    )])


async def _execute_treasury_auctions(args: dict) -> dict:
    """Run the lookup_treasury_auctions tool call (blocking HTTP in a thread)."""
    from datetime import datetime, timezone
    from report import treasury_auctions as _ta
    term = str(args.get("term") or "").strip()
    try:
        days = max(1, min(int(args.get("days") or 10), 60))
    except (TypeError, ValueError):
        days = 10
    try:
        res = await asyncio.to_thread(_ta.lookup, term, days)
    except Exception as e:
        log.warning(f"lookup_treasury_auctions failed: {e}")
        return {"status": "error", "error": "TreasuryDirect is unavailable right now; say so, "
                                            "do not give an auction result from memory."}
    status = "ok" if (res.get("results") or res.get("upcoming")) else "empty"
    return {"status": status, "term": term or "all", "days": days,
            "as_of": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), **res}
