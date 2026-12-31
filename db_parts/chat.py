"""Chat ingestion and members: chat_messages, user_profiles, protected users, catch-up watermarks, Sleeper players.

Moved verbatim from db.py on 2026-09-01. Every reference to a db.py
function goes through `_db.<name>` so the facade stays the single
patch point and the thread-local connection model lives in db.py.
"""
from datetime import datetime, date, timedelta
import logging
import re

import db as _db  # noqa: E402
from data_access import chat_clause  # the asker's channels, on an /ask turn

log = logging.getLogger("db")


def get_recent_user_chat_trades(
    user_id: int, days: int = 2, limit: int = 15
) -> list[dict]:
    """A user's recent chat messages that read as trade statements.

    Best-effort signal, NOT a verified ledger — these are the member's
    own words ("self-reported"). Returns [{posted_at, channel, text}],
    most recent first. Empty list on error or no matches.
    """
    try:
        cutoff = (datetime.utcnow() - timedelta(days=max(1, int(days)))).isoformat()
        rows = _db.get_connection().execute(
            "SELECT posted_at, channel_name, content FROM chat_messages "
            "WHERE author_id = ? AND posted_at >= ? " + chat_clause() +
            " ORDER BY posted_at DESC LIMIT 300",
            (int(user_id), cutoff),
        ).fetchall()
    except Exception as e:
        log.warning(f"get_recent_user_chat_trades failed: {e}")
        return []
    out: list[dict] = []
    for r in rows:
        content = (r["content"] or "").strip()
        if not content or not _db._CHAT_TRADE_RE.search(content):
            continue
        out.append({
            "posted_at": (r["posted_at"] or "")[:16].replace("T", " "),
            "channel": r["channel_name"],
            "text": content[:180],
        })
        if len(out) >= limit:
            break
    return out


def upsert_user_profile(
    *,
    user_id: int,
    username: str | None,
    display_name: str | None,
    profile_text: str,
    message_count_at_update: int,
    last_seen_message_at: str | None,
    slur_count: int = 0,
    racial_humor_score: int | None = None,
    trader_score: int | None = None,
    trader_rationale: str | None = None,
    racism_rationale: str | None = None,
    slur_examples: str | None = None,
    trader_examples: str | None = None,
    personal_ammo: str | None = None,
    last_full_rebuild_at: str | None = None,
    profile_sources: str | None = None,
) -> None:
    """Insert or replace a user profile. updated_at is auto-stamped.
    last_full_rebuild_at is stamped only on cold-start builds (None
    preserves the prior value via COALESCE).

    Metrics (slur_count, racial_humor_score, trader_score, trader_rationale,
    slur_examples, trader_examples) are part of the profile row.
    trader_rank is NOT set here — it's computed on-read via
    get_global_trader_ranks() (the stored column is deprecated).

    racial_humor_score is accepted and dropped: the column is written
    NULL (2026-09-26). The racism board is db.race_board, and a second,
    LLM-judged racism number in the same table is what query_data kept
    finding and quoting against it.

    slur_examples and trader_examples are JSON-encoded list[str] payloads
    (use json.dumps in the caller). Stored as TEXT to keep schema simple.
    """
    conn = _db.get_connection()
    conn.execute(
        """INSERT INTO user_profiles
             (user_id, username, display_name, profile_text,
              message_count_at_update, last_seen_message_at,
              slur_count, racial_humor_score,
              trader_score, trader_rationale, racism_rationale,
              slur_examples, trader_examples, personal_ammo,
              last_full_rebuild_at, profile_sources, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
           ON CONFLICT(user_id) DO UPDATE SET
             username = excluded.username,
             display_name = excluded.display_name,
             profile_text = excluded.profile_text,
             message_count_at_update = excluded.message_count_at_update,
             last_seen_message_at = excluded.last_seen_message_at,
             slur_count = excluded.slur_count,
             racial_humor_score = NULL,
             trader_score = COALESCE(excluded.trader_score, user_profiles.trader_score),
             trader_rationale = COALESCE(excluded.trader_rationale, user_profiles.trader_rationale),
             racism_rationale = COALESCE(excluded.racism_rationale, user_profiles.racism_rationale),
             slur_examples = COALESCE(excluded.slur_examples, user_profiles.slur_examples),
             trader_examples = COALESCE(excluded.trader_examples, user_profiles.trader_examples),
             personal_ammo = COALESCE(excluded.personal_ammo, user_profiles.personal_ammo),
             last_full_rebuild_at = COALESCE(excluded.last_full_rebuild_at, user_profiles.last_full_rebuild_at),
             profile_sources = COALESCE(excluded.profile_sources, user_profiles.profile_sources),
             updated_at = datetime('now')""",
        (
            int(user_id), username, display_name, profile_text,
            int(message_count_at_update), last_seen_message_at,
            int(slur_count), None,
            trader_score, trader_rationale, racism_rationale,
            slur_examples, trader_examples, personal_ammo,
            last_full_rebuild_at, profile_sources,
        ),
    )
    conn.commit()


def get_global_trader_ranks() -> tuple[dict[int, int], int]:
    """Compute global trader rank ordering live (1 = best). Returns
    (rank_by_uid, total_ranked).

    Replaces the previously-stored user_profiles.trader_rank column.
    Now computed on-read so it can never drift from current
    trader_score values — same pattern as racism_rank in
    format_user_profiles_for_context. Cost: one SELECT across
    user_profiles (~50-100 rows) + a Python enumerate. Sub-ms.

    Tied scores break by user_id ASC (deterministic, matches the
    previous stored ordering).
    """
    rows = _db.get_connection().execute(
        """SELECT user_id
           FROM user_profiles
           WHERE trader_score IS NOT NULL
           ORDER BY trader_score DESC, user_id ASC"""
    ).fetchall()
    rank_by_uid: dict[int, int] = {
        int(r["user_id"]): i + 1 for i, r in enumerate(rows)
    }
    return rank_by_uid, len(rows)


def stamp_profile_rebuild(user_id: int, stamp: str) -> None:
    """Mark a profile's deep rebuild as done without rewriting it. The
    backfill uses this for members below the 30-message floor: with
    nothing to rebuild from, an unstamped profile stays the oldest and
    takes one of the run's six rebuild slots every run (2026-09-26)."""
    conn = _db.get_connection()
    conn.execute(
        "UPDATE user_profiles SET last_full_rebuild_at = ? WHERE user_id = ?",
        (stamp, int(user_id)),
    )
    conn.commit()


def rescore_dormant_profile(user_id: int, trader_score: int | None) -> None:
    """The weekly dormant sweep's only write: the trader score from
    receipts alone (None keeps the stored one) and message_count_at_update
    0, which the prune ranks by so a silent member drops off first.
    Nothing else changes. Until 2026-10-05 the sweep rewrote the whole row
    through upsert_user_profile, which re-stamped updated_at (10 of 42
    "rewritten" profiles in the audit window were only re-stamped, one of
    them five months stale) and reset slur_count to 0."""
    conn = _db.get_connection()
    conn.execute(
        "UPDATE user_profiles SET trader_score = COALESCE(?, trader_score), "
        "message_count_at_update = 0 WHERE user_id = ?",
        (trader_score, int(user_id)),
    )
    conn.commit()


def get_user_profile(user_id: int) -> dict | None:
    row = _db.get_connection().execute(
        "SELECT * FROM user_profiles WHERE user_id = ?", (int(user_id),)
    ).fetchone()
    return dict(row) if row else None


def get_user_profile_by_username(username: str) -> dict | None:
    """Look up by case-insensitive username (Discord global username)."""
    row = _db.get_connection().execute(
        "SELECT * FROM user_profiles WHERE LOWER(username) = LOWER(?)",
        (username,),
    ).fetchone()
    return dict(row) if row else None


def get_profiles_for_users(user_ids: list[int]) -> dict[int, dict]:
    """Bulk fetch profiles for a set of user_ids. Returns id-keyed dict
    so the caller can look up matching profiles without a second query."""
    if not user_ids:
        return {}
    placeholders = ",".join("?" * len(user_ids))
    rows = _db.get_connection().execute(
        f"SELECT * FROM user_profiles WHERE user_id IN ({placeholders})",
        [int(u) for u in user_ids],
    ).fetchall()
    return {r["user_id"]: dict(r) for r in rows}


def prune_user_profiles_to_top_n(n: int) -> list[dict]:
    """Delete user_profiles rows that aren't in the top N by
    message_count_at_update. Returns the rows that were deleted so
    callers can announce / log them.

    Used by the weekly refresh after backfill upserts the newly-active
    users — anyone who dropped below the activity cutoff gets removed
    so the table stays bounded at the configured cap.

    Pass n=0 to disable (returns []).
    """
    if n <= 0:
        return []
    conn = _db.get_connection()
    survivors = conn.execute(
        "SELECT user_id FROM user_profiles "
        "ORDER BY message_count_at_update DESC LIMIT ?",
        (int(n),),
    ).fetchall()
    survivor_ids = [r["user_id"] for r in survivors]
    if not survivor_ids:
        return []
    placeholders = ",".join("?" * len(survivor_ids))
    targets = conn.execute(
        f"""SELECT user_id, username, display_name,
                   message_count_at_update
            FROM user_profiles
            WHERE user_id NOT IN ({placeholders})""",
        survivor_ids,
    ).fetchall()
    if not targets:
        return []
    target_ids = [r["user_id"] for r in targets]
    target_placeholders = ",".join("?" * len(target_ids))
    conn.execute(
        f"DELETE FROM user_profiles WHERE user_id IN ({target_placeholders})",
        target_ids,
    )
    conn.commit()
    return [dict(r) for r in targets]


def export_user_profiles_markdown() -> str:
    """Render every row in user_profiles as a single markdown document.

    Format: header with generation timestamp + profile count, then one
    section per user (sorted by message count desc) with display name,
    username, msg count, last-seen timestamp, and the full profile text.

    Used by the daily refresh job to publish a snapshot to GitHub
    (pulse-data branch) so users can read the current dossier set
    without shell access to /data/reports.db.
    """
    from datetime import datetime, timezone
    import json as _json
    rows = _db.get_connection().execute(
        """SELECT user_id, display_name, username, message_count_at_update,
                  last_seen_message_at, datetime(updated_at) AS updated_at,
                  profile_text,
                  slur_count, racial_humor_score,
                  trader_score, trader_rationale, racism_rationale,
                  slur_examples
           FROM user_profiles
           ORDER BY message_count_at_update DESC"""
    ).fetchall()

    # Compute trader_rank on-read across all profiled users — replaces
    # the previously-stored trader_rank column. See
    # get_global_trader_ranks() docstring for the deprecation note.
    trader_rank_by_uid, trader_rank_total = _db.get_global_trader_ranks()
    try:
        race = _db.race_board()
        race_rows = {r["user_id"]: r for r in race["rows"]}
    except Exception as e:
        log.warning(f"race board failed in snapshot export: {e}")
        race, race_rows = None, {}

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines: list[str] = [
        "# User profiles snapshot",
        "",
        "_Auto-generated by the daily user-profile refresh job._",
        f"_Generated at: **{now}**_  ",
        f"_Total profiles: **{len(rows)}**_",
        "",
        "Profiles are sorted by message count (most active first). Each "
        "profile is regenerated daily by `scripts/backfill_user_profiles.py` "
        "when the user has accumulated `profile_delta_threshold` new "
        "messages since the last refresh.",
        "",
        "---",
        "",
    ]

    for r in rows:
        dn = r["display_name"] or r["username"] or "?"
        uname = r["username"] or ""
        msg_count = r["message_count_at_update"] or 0
        last_seen = (r["last_seen_message_at"] or "")[:19].replace("T", " ")
        updated = r["updated_at"] or ""
        body = (r["profile_text"] or "").strip()
        slur_n = r["slur_count"] or 0
        ts = r["trader_score"]
        tr_rank = trader_rank_by_uid.get(int(r["user_id"]))
        try:
            slur_examples_list = _json.loads(r["slur_examples"] or "[]")
        except Exception:
            slur_examples_list = []
        # personal_ammo + trader_examples columns no longer rendered.
        # Their content lives inside profile_text now (5 sections).
        # Stale DB data in those columns is ignored by all consumers.

        header = f"## {dn}"
        if uname and uname.lower() != dn.lower():
            header += f" (`{uname}`)"
        lines.append(header)
        lines.append("")
        # Identity + activity line. user_id is the canonical Discord
        # snowflake — surfaced here so a reader can disambiguate
        # display-name collisions (e.g. multiple "kloh" variants) and
        # so /ask mentions resolve cleanly back to the right profile.
        uid_str = str(r["user_id"]) if r["user_id"] else "?"
        lines.append(
            f"_user_id: `{uid_str}` · {msg_count:,} msgs · "
            f"last activity {last_seen} · refreshed {updated} UTC_"
        )
        lines.append("")

        # Scores block. The racism figure is the board's count
        # (2026-09-26), the same number /ask ranks by.
        score_bits: list[str] = []
        rrow = race_rows.get(int(r["user_id"]))
        if rrow:
            score_bits.append(
                f"**racism-rank:** #{rrow['rank']}/{race['total']} "
                f"({rrow['race_edged']} race-edged msgs in 30d)")
        elif race is not None:
            score_bits.append("**racism-rank:** unranked (0 race-edged msgs in 30d)")
        if ts is not None:
            score_bits.append(f"**trader-score:** {ts}/100")
        if tr_rank is not None:
            score_bits.append(f"**trader-rank:** #{tr_rank}/{trader_rank_total}")
        if score_bits:
            lines.append(f"> {' · '.join(score_bits)}")
        # The record, from the log. The writer's two paragraphs about
        # the score are not printed (2026-11-20, audit run 13 M2 and M3:
        # four members with no slur on record were said to "drop slurs",
        # and the member with the best record was a "tilt-prone gambler").
        try:
            record = _db.format_member_ledger_line(_db.member_ledger_summary(int(r["user_id"])))
        except Exception as e:
            log.warning(f"ledger line failed in snapshot export: {e}")
            record = ""
        if record:
            lines.append(f"> _trades: {record}_")
        # Profile body now carries all the ammo content inline in
        # named sections (Voice / Retarded takes / Recent trades /
        # Recent personal life). For OLD profiles that haven't been
        # re-rendered under the 5-section structure yet, surface
        # the regex slur block as a fallback only.
        if slur_examples_list and "**Voice" not in (body or ""):
            lines.append(">")
            lines.append("> **Recent slur usage (regex fallback):**")
            for ex in slur_examples_list[:3]:
                snippet = (ex or "")[:140].replace("\n", " ").strip()
                if snippet:
                    lines.append(f"> - {snippet}")
        lines.append("")

        lines.append(body)
        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------- aliases
#
# What the room calls a member (2026-09-24). On 9/22 the bot told the
# room "kyle" was "blowing accounts on weekly lottos" while his log
# carried 17 wins to 3 losses. Nobody types "bankerkyle" or "BK"; they
# type "kyle". The name matcher of the time keyed on the CURRENT display
# name and username, so "kyle" resolved to nobody, his record never
# reached the writer, and the ledger check could not tie the claim to
# him. Since 2026-11-09 this map is the only name matcher.
#
# Source: every display name a member has actually posted under, from
# chat_messages.author_display (the name at the time of each message).
# The room keeps using retired names ("Ling Mai" for Ligma, "Tulch",
# "abe", "Moonsoon", "Wock"). Measured the same day.
#
# The trap is prank renames: Grand Nagus Yeezy has posted as "Banker
# Kyle" (10 messages) and "Abullish" (3), Aunt Jemima as "Monsoon" (7).
# Matching on every name ever used would have pinned "kyle" on Yeezy.
# So a display name counts for a member only when they used it for real
# (ALIAS_MIN_MSGS and ALIAS_MIN_SHARE), ordinary words never count, and
# a surface two members both qualify for is dropped. PINNED_ALIASES are
# owner-confirmed and override all of it.

PINNED_ALIASES: dict[str, int] = {
    "kyle": 423994649317736448,   # bankerkyle (BK), owner 2026-09-24
    "wiz": 1217874012659519580,   # Wizard of Alt, owner 2026-11-06 (run 8 M11)
}
ALIAS_MIN_MSGS = 50
ALIAS_MIN_SHARE = 0.02
ALIAS_MIN_LEN = 3
# Words that ride along in display names ("Ling Mai Bear", "A Bullish
# Grand Nagus", "Wock (The Oriental)") and must never resolve a member.
ALIAS_STOPWORDS = frozenset({
    "the", "and", "big", "lil", "mr", "mrs", "dr", "bot", "on",
    "bear", "bears", "bull", "bulls", "bullish", "bearish", "grand",
    "dark", "trans", "edition", "crashing", "out", "employee", "eow",
    "banker", "real", "official", "alt", "sir", "king", "queen",
    # measured on production 2026-09-24: ordinary words and a company
    # name that current display names would otherwise turn into member
    # aliases ("oracle" is ORCL before it is The Oracle)
    "oracle", "the oracle", "cat", "fire", "tomato", "deep", "fried",
    "husband", "oriental", "bunny", "texas", "rope", "aids", "mic",
    "astro",
})

_alias_cache: dict = {"map": None}


# Two-letter words a display name's first word must not turn into an
# alias ("Al Capone" may keep "al"; "ok whatever" may not keep "ok").
_SHORT_STOP = frozenset({
    "ah", "ai", "am", "an", "as", "at", "be", "bc", "by", "dm", "do", "ex", "fr", "gg",
    "go", "ha", "he", "hi", "if", "im", "in", "is", "it", "lo", "me", "mf", "mr", "ms",
    "my", "no", "np", "of", "oh", "ok", "on", "or", "pc", "pm", "rn", "so", "tf", "to",
    "tv", "ty", "uh", "um", "up", "ur", "us", "we", "ya", "ye", "yo",
})


def _short_ok(word: str) -> bool:
    """A two-letter name the room types for a member: "SV", "BK", "Ry"."""
    return len(word) == 2 and word.isalpha() and word.lower() not in _SHORT_STOP


def _alias_surfaces(display: str) -> list[str]:
    """The whole display name, its words and its adjacent words run
    together ("Deep Fried" -> "deepfried"), lowercased. A two-letter
    name counts when it is the whole name or its first word ("SV",
    "Ry_bry" -> "ry"; 2026-11-09, SV had 12,181 messages and no alias).
    A one-letter name ("G") is kept as the capital and matched only as a
    standalone capital."""
    disp = (display or "").strip()
    if not disp:
        return []
    if len(disp) == 1 and disp.isalpha() and disp.isupper() and disp not in ("A", "I"):
        return [disp]
    out = []
    # commas too: the header lists aliases comma-separated
    whole = re.sub(r"\s+", " ", re.sub(r"[()\[\]<>,;]", " ", disp)).strip().lower()
    if whole not in ALIAS_STOPWORDS and (len(whole) >= ALIAS_MIN_LEN or _short_ok(whole)):
        out.append(whole)
    toks = re.findall(r"[A-Za-z][A-Za-z0-9_]*", disp)
    for i, tok in enumerate(toks):
        t = tok.lower()
        if t in ALIAS_STOPWORDS or t in out:
            continue
        if len(t) >= ALIAS_MIN_LEN or (i == 0 and _short_ok(t)):
            out.append(t)
    # a two-letter first piece of a handle: "Ry_bry" is Ry. Only that
    # piece: "Soaring_Nopal" must not make "soaring" a member.
    first = re.match(r"([A-Za-z]{2})_", disp)
    if first and _short_ok(first.group(1)) and first.group(1).lower() not in out:
        out.append(first.group(1).lower())
    # space-separated words of two letters or more, run together: not
    # "Ry_bry" (already one word) and not "A Bullish" (Abe's "abullish")
    spaced = [re.sub(r"[^A-Za-z0-9]", "", w) for w in disp.split()]
    for a, b in zip(spaced, spaced[1:]):
        j = (a + b).lower()
        if (len(a) >= 2 and len(b) >= 2 and len(j) >= 5 and j not in out
                and j not in ALIAS_STOPWORDS
                and not {a.lower(), b.lower()} & {"the", "of", "and", "mf"}):
            out.append(j)
    return out


def build_member_aliases(rows, profiles=()) -> dict[str, int]:
    """surface -> author_id from (author_id, author_display, n) rows and
    (user_id, username, display_name) profile rows.

    Display names count only past the prank thresholds. A profile adds
    its username (a stable handle: "sleep04025", "reportufirst"), never
    its current display name, which may be a prank rename. Pure, so the
    thresholds are testable against the measured rows."""
    totals: dict[int, int] = {}
    for aid, _disp, n in rows:
        totals[aid] = totals.get(aid, 0) + int(n or 0)
    claims: dict[str, set[int]] = {}
    for aid, disp, n in rows:
        n = int(n or 0)
        if n < ALIAS_MIN_MSGS or n < ALIAS_MIN_SHARE * max(totals.get(aid, 0), 1):
            continue
        for s in _alias_surfaces(disp):
            claims.setdefault(s, set()).add(aid)
    for uid, username, *_ in profiles or ():
        u = (username or "").strip().lower()
        if len(u) >= ALIAS_MIN_LEN and u not in ALIAS_STOPWORDS:
            claims.setdefault(u, set()).add(int(uid))
    out = {s: next(iter(ids)) for s, ids in claims.items() if len(ids) == 1}
    out.update(PINNED_ALIASES)
    return out


def refresh_member_aliases() -> int:
    """Rebuild the alias map from chat history and profile usernames.
    Returns the surface count, or -1 on failure, in which case the
    previous map stays in place.

    Runs from the scheduler (at boot and hourly), never inside an /ask:
    it is a GROUP BY over the whole chat_messages table (2026-09-24
    review). A failed read keeps the last good map instead of replacing
    it with the pinned-only fallback."""
    try:
        conn = _db.get_connection()
        rows = conn.execute(
            "SELECT author_id, author_display, COUNT(*) FROM chat_messages "
            "WHERE author_display IS NOT NULL GROUP BY author_id, author_display"
        ).fetchall()
        profiles = conn.execute(
            "SELECT user_id, username, display_name FROM user_profiles").fetchall()
        amap = build_member_aliases([(r[0], r[1], r[2]) for r in rows],
                                    [(p[0], p[1], p[2]) for p in profiles])
    except Exception as e:
        log.warning(f"member_aliases: refresh failed, keeping previous map: {e}")
        return -1
    _alias_cache["map"] = amap
    return len(amap)


def member_aliases() -> dict[str, int]:
    """The current alias map. Never touches the database: before the
    first refresh it is the owner-pinned aliases alone."""
    amap = _alias_cache["map"]
    return amap if amap is not None else dict(PINNED_ALIASES)


_NAME_SUFFIX = r"(s|es|ing|ed|in)"
# "my G" is slang and a quoted "G" is the letter (2026-11-09 labels)
_SLANG_CAPITAL_RE = re.compile(r"(?:\bmy|\blil|[\"'“‘])\s*$", re.I)
_QUOTES = "\"'”’"


def members_named_in_text(text: str, aliases: dict[str, int] | None = None
                          ) -> dict[int, list[str]]:
    """{user_id: [surfaces found]} for members named in `text`. The one
    name matcher (2026-11-09: a second one over the profile table had no
    stopwords and loaded The Oracle for "oracle").

    - a surface whole-word, case-insensitive ("kyle", "abe's")
    - a one-letter name as a standalone capital ("G", never "5G", "g",
      "my G" or a quoted "G")
    - a nickname of 3-5 letters with an ending that makes no English word
      ("wocking", "abes", "kyles", never "marks" for Mark), never a slur

    The profile matcher's prefix pass ("zach" for Zachary) is gone: on the
    820 labelled questions since 9/1 it found no member and matched
    "report", "bullish" and "bearish" to members whose names start so.
    """
    raw = text or ""
    low = raw.lower()
    if not low:
        return {}
    from discord_bot.listed_symbols import english_words
    words = english_words()
    amap = aliases if aliases is not None else member_aliases()
    out: dict[int, list[str]] = {}

    def add(uid: int, surface: str) -> None:
        if surface not in out.setdefault(uid, []):
            out[uid].append(surface)

    for surface, uid in amap.items():
        if len(surface) == 1:
            for m in re.finditer(r"(?<![A-Za-z0-9_])" + re.escape(surface)
                                 + r"(?![A-Za-z0-9_])", raw):
                after = raw[m.end():m.end() + 3]
                quoted = after[:1] in _QUOTES and not re.match(r"['’]s\b", after)
                if not _SLANG_CAPITAL_RE.search(raw[:m.start()]) and not quoted:
                    add(uid, surface)
                    break
            continue
        if re.search(r"(?<![a-z0-9_])" + re.escape(surface) + r"(?![a-z0-9_])", low):
            add(uid, surface)
            continue
        if 3 <= len(surface) <= 5 and surface.isalpha():
            for m in re.finditer(r"(?<![a-z0-9_])" + re.escape(surface) + _NAME_SUFFIX
                                 + r"(?![a-z0-9_])", low):
                w = surface + m.group(1)
                if w not in words and not _is_slur(w):
                    # the word as written: chat_count compares surfaces
                    # with the word it counts ("how often did abe say wocking")
                    add(uid, w)
                    break
    return out


def aliases_for(user_id: int, aliases: dict[str, int] | None = None) -> list[str]:
    """Every surface that resolves to this member, longest first."""
    amap = aliases if aliases is not None else member_aliases()
    return sorted((s for s, u in amap.items() if u == user_id),
                  key=lambda s: (-len(s), s))


def find_users_mentioned_in_text(text: str) -> list[int]:
    """User_ids of members `text` names: Discord @-mentions (`<@123>`,
    `<@!123>`) first, then every name members_named_in_text finds."""
    ids: list[int] = []
    for m in re.finditer(r"<@!?(\d+)>", text or ""):
        if int(m.group(1)) not in ids:
            ids.append(int(m.group(1)))
    for uid in members_named_in_text(text or ""):
        if uid not in ids:
            ids.append(uid)
    return ids


def get_promoted_protected_ids() -> set[int]:
    """Author IDs promoted from pending usernames (see protected_users
    table). Merged with settings.protected_user_id_set at ask time."""
    conn = _db.get_connection()
    return {r[0] for r in conn.execute(
        "SELECT author_id FROM protected_users")}


def maybe_promote_protected(
    username: str | None, author_id: int, pending: set[str],
) -> bool:
    """Pin a pending protected USERNAME to its permanent author_id on
    first sighting in ingested chat. Case-insensitive exact match; one
    promotion per username (INSERT OR IGNORE + UNIQUE(username)), so a
    released-and-reclaimed handle can never inherit protection. Returns
    True when a promotion happened."""
    u = (username or "").strip().lower()
    if not u or u not in pending:
        return False
    conn = _db.get_connection()
    cur = conn.execute(
        "INSERT OR IGNORE INTO protected_users (author_id, username) "
        "VALUES (?, ?)",
        (int(author_id), u),
    )
    conn.commit()
    if cur.rowcount > 0:
        log.info(
            f"protected: username {u!r} promoted to author_id "
            f"{author_id} on first sighting"
        )
        return True
    return False


def store_chat_message(
    *,
    discord_message_id: int,
    channel_id: int,
    channel_name: str,
    author_id: int,
    author_username: str | None,
    author_display: str | None,
    content: str | None,
    posted_at: str,
    has_attachments: bool = False,
    attachment_urls: str | None = None,
    embed_texts: str | None = None,
    reply_parent_id: int | None = None,
) -> bool:
    """INSERT a row into chat_messages, silently skipping duplicates via
    the UNIQUE constraint on discord_message_id. Returns True if a new
    row was written, False if it was a duplicate (caller can use this
    return value to count new ingestions during catch-up).

    `attachment_urls` and `embed_texts` are pre-JSON-encoded strings (or
    None) — caller does the encoding so this helper stays thin.
    """
    # Pending-protected promotion: this is the single funnel every
    # ingested message passes through, so the first message from a
    # pending username pins its permanent author_id here. Set-membership
    # check first — zero cost when the pending list is empty.
    try:
        from config import settings as _settings
        _pending = _settings.protected_pending_username_set
        if _pending:
            _db.maybe_promote_protected(author_username, author_id, _pending)
    except Exception as e:
        log.warning(f"protected promotion check failed (non-fatal): {e}")
    conn = _db.get_connection()
    try:
        cur = conn.execute(
            """INSERT OR IGNORE INTO chat_messages
                 (discord_message_id, channel_id, channel_name,
                  author_id, author_username, author_display,
                  content, posted_at,
                  has_attachments, attachment_urls, embed_texts,
                  reply_parent_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                int(discord_message_id), int(channel_id), channel_name,
                int(author_id), author_username, author_display,
                content, posted_at,
                1 if has_attachments else 0, attachment_urls, embed_texts,
                int(reply_parent_id) if reply_parent_id else None,
            ),
        )
        conn.commit()
        return cur.rowcount > 0
    except Exception as e:
        # Schema problems, encoding edge cases, etc. — never raise to the
        # caller; chat ingestion is best-effort. It is said out loud: on
        # 11-02 messages stopped being stored for hours with nothing logged.
        log.warning(f"chat message {discord_message_id} not stored: {e}")
        return False


def chat_window(channel_id: int, start_iso: str, end_iso: str, limit: int = 6000) -> list[dict]:
    """Every stored message in one channel between two UTC times, oldest first,
    for a chat recap (discord_bot/chat_recap.py). posted_at is T-form with its
    offset, so a T-form bound compares correctly as text."""
    rows = _db.get_connection().execute(
        """SELECT id, author_id, author_username, author_display, channel_name, content,
                  image_ocr_text, posted_at
             FROM chat_messages
            WHERE channel_id = ? AND posted_at >= ? AND posted_at <= ?"""
        + chat_clause() + " ORDER BY posted_at ASC LIMIT ?",
        (int(channel_id), start_iso, end_iso, int(limit))).fetchall()
    return [dict(r) for r in rows]


def chat_mentions(words: list[str], since_iso: str, limit: int = 400) -> list[dict]:
    """Stored messages since `since_iso` whose text contains any of `words`
    (case-insensitive LIKE, newest first), for what the room said about a
    stock (discord_bot/room_lines.py). The caller checks word boundaries."""
    words = [w for w in words if w]
    if not words:
        return []
    where = " OR ".join("lower(content) LIKE ?" for _ in words)
    rows = _db.get_connection().execute(
        f"""SELECT id, channel_id, author_id, author_username, author_display, channel_name,
                   content, posted_at
              FROM chat_messages
             WHERE posted_at >= ? AND ({where}){chat_clause()}
             ORDER BY posted_at DESC LIMIT ?""",
        (since_iso, *[f"%{w.lower()}%" for w in words], int(limit))).fetchall()
    return [dict(r) for r in rows]


def find_oldest_chat_gap(
    channel_id: int,
    *,
    days: int = 30,
    gap_minutes: int = 60,
    since_iso: str | None = None,
) -> str | None:
    """Find the earliest gap in stored chat_messages for a channel,
    within the last `days`. A "gap" is any stretch >= `gap_minutes`
    between consecutive stored messages.

    Returns the timestamp of the LAST message before the oldest such
    gap (so the catchup can resume scanning from there forward to fill
    it). Returns None when no gaps are found — in that case the caller
    should fall back to the MAX-based resume.

    This is the structural fix for the bug we hit: live ingestion
    advanced MAX(posted_at) to today after a partial catchup, hiding
    a historical gap from the simple latest-buffer resume. Gap-detect
    finds the hole regardless of what's been written since.
    """
    from datetime import datetime, timedelta, timezone
    cutoff = (
        datetime.now(timezone.utc) - timedelta(days=int(days))
    ).isoformat()
    # Sealed-range floor (2026-08-23): a range already fully rescanned
    # (chat_catchup_watermark) is not re-examined — that is what stops
    # the permanent monthly rescan. See the table comment in the schema.
    if since_iso and str(since_iso) > cutoff:
        cutoff = str(since_iso)
    row = _db.get_connection().execute(
        """WITH ordered AS (
               SELECT posted_at,
                      LAG(posted_at) OVER (ORDER BY posted_at) AS prev_at
               FROM chat_messages
               WHERE channel_id = ? AND posted_at >= ?
           )
           SELECT MIN(prev_at) AS gap_start
           FROM ordered
           WHERE prev_at IS NOT NULL
             AND (julianday(posted_at) - julianday(prev_at)) * 24 * 60 >= ?""",
        (int(channel_id), cutoff, int(gap_minutes)),
    ).fetchone()
    return row[0] if row and row[0] else None


def count_chat_messages_for_channels(
    channel_names: list[str] | None,
    *,
    days: int = 30,
) -> int:
    """Quick coverage check: how many chat_messages rows exist within
    the last `days`, optionally scoped to specific channels.

    `channel_names`:
      - None or empty list → count across ALL ingested channels
      - non-empty list → scope to those channels

    Used by the profile-refresh pipeline to decide whether the local
    store has enough data to skip the Discord scan.
    """
    from datetime import datetime, timedelta, timezone
    cutoff = (
        datetime.now(timezone.utc) - timedelta(days=int(days))
    ).isoformat()
    if channel_names:
        placeholders = ",".join("?" for _ in channel_names)
        row = _db.get_connection().execute(
            f"""SELECT COUNT(*) FROM chat_messages
                WHERE channel_name IN ({placeholders})
                  AND posted_at >= ?""",
            (*channel_names, cutoff),
        ).fetchone()
    else:
        row = _db.get_connection().execute(
            """SELECT COUNT(*) FROM chat_messages
               WHERE posted_at >= ?""",
            (cutoff,),
        ).fetchone()
    return int(row[0]) if row else 0


def load_chat_messages_for_profiles(
    channel_names: list[str] | None = None,
    *,
    days: int = 30,
) -> list[dict]:
    """Load every non-empty chat_messages row within the last `days`,
    ordered oldest-first. Returned dicts carry the keys the
    profile-refresh pipeline needs:

      author_id, author_username, author_display, channel_name,
      content, posted_at, attachment_urls, embed_texts,
      image_ocr_text

    `channel_names`:
      - None or empty list → no channel filter, load EVERY ingested
        channel. This is the default since the profile builder switched
        to "use all chat_messages content."
      - non-empty list → restrict to those channel names (legacy path,
        kept for ad-hoc backfill runs that want to scope tighter).

    image_ocr_text is included so screenshot content (especially from
    eager-OCR channels like gain-loss-porn) contributes to the profile
    signal alongside text and embeds.

    This replaces the Discord-history scan in
    scripts/backfill_user_profiles.py with a single SQL query —
    cheaper, faster, immune to gateway flaps + twin-client contention.
    """
    from datetime import datetime, timedelta, timezone
    cutoff = (
        datetime.now(timezone.utc) - timedelta(days=int(days))
    ).isoformat()
    if channel_names:
        placeholders = ",".join("?" for _ in channel_names)
        rows = _db.get_connection().execute(
            f"""SELECT author_id, author_username, author_display,
                       channel_name, content, posted_at,
                       attachment_urls, embed_texts, image_ocr_text,
                       discord_message_id, reply_parent_id, id
                FROM chat_messages
                WHERE channel_name IN ({placeholders})
                  AND posted_at >= ?
                ORDER BY posted_at ASC""",
            (*channel_names, cutoff),
        ).fetchall()
    else:
        rows = _db.get_connection().execute(
            """SELECT author_id, author_username, author_display,
                      channel_name, content, posted_at,
                      attachment_urls, embed_texts, image_ocr_text,
                       discord_message_id, reply_parent_id, id
               FROM chat_messages
               WHERE posted_at >= ?
               ORDER BY posted_at ASC""",
            (cutoff,),
        ).fetchall()
    return [dict(r) for r in rows]


def purge_old_chat_messages(days: int) -> int:
    """Delete chat_messages older than `days`. Returns count of deleted
    rows. Used by the daily retention cron — table stays bounded.
    Called with days=0 means "delete nothing"; we guard at the entry
    to avoid wiping the table by accident.
    """
    if days <= 0:
        return 0
    conn = _db.get_connection()
    cur = conn.execute(
        "DELETE FROM chat_messages WHERE posted_at < datetime('now', ?)",
        (f"-{int(days)} days",),
    )
    conn.commit()
    return cur.rowcount


def get_chat_message_row(discord_message_id: int) -> dict | None:
    """Fetch a single chat_messages row by Discord message ID. Used by
    the OCR helper to read the URL list + check the cached OCR text
    before deciding whether to call Gemini.
    """
    row = _db.get_connection().execute(
        """SELECT id, discord_message_id, channel_id, channel_name,
                  author_id, author_username, author_display, content,
                  posted_at, has_attachments, attachment_urls,
                  embed_texts, reply_parent_id,
                  image_ocr_text, image_ocr_status, image_ocr_at
             FROM chat_messages
            WHERE discord_message_id = ?""",
        (int(discord_message_id),),
    ).fetchone()
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def set_chat_image_ocr(
    discord_message_id: int,
    *,
    ocr_text: str | None,
    status: str,
) -> bool:
    """Write OCR result back to chat_messages. `status` is one of:
      - 'success'    — ocr_text contains the extracted content
      - 'no_images'  — message has attachments but none were images
      - 'failed'     — OCR call errored or returned empty (cache the
                       failure so we don't retry on every /ask)
    Returns True if a row was updated, False if no matching row.
    """
    conn = _db.get_connection()
    cur = conn.execute(
        """UPDATE chat_messages
              SET image_ocr_text = ?,
                  image_ocr_status = ?,
                  image_ocr_at = datetime('now')
            WHERE discord_message_id = ?""",
        (ocr_text, status, int(discord_message_id)),
    )
    conn.commit()
    if status == "success" and cur.rowcount > 0:
        # a screenshot already stored as an exit is checked against the
        # screen's text now that it exists (analyst_log/exit_evidence.py)
        try:
            _db.recheck_exits(discord_message_id=int(discord_message_id))
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"exit re-check after OCR failed: {e}")
    return cur.rowcount > 0


def get_latest_chat_message_posted_at(channel_id: int | None = None) -> str | None:
    """Most-recent posted_at across stored chat. Optionally scoped to a
    channel — used by the catch-up pass to know how far back to scan.
    Returns ISO timestamp string or None if no rows.
    """
    if channel_id is not None:
        row = _db.get_connection().execute(
            "SELECT MAX(posted_at) FROM chat_messages WHERE channel_id = ?",
            (int(channel_id),),
        ).fetchone()
    else:
        row = _db.get_connection().execute(
            "SELECT MAX(posted_at) FROM chat_messages"
        ).fetchone()
    return row[0] if row and row[0] else None


def trader_evidence(user_id: int, days: int = 21) -> dict:
    """The documented record behind a trader rank: the same 21-day ledger
    the score's receipt points come from (db.compute_member_points)."""
    pts = _db.compute_member_points(int(user_id), days=days) or {}
    led = _db.member_ledger_summary(int(user_id), days=days, points=pts) or {}
    avg = led.get("avg_gain_pct")
    return {
        "window_days": int(days),
        "wins": led.get("wins", 0),
        "losses": led.get("losses", 0),
        # positions opened in the window that expired with no exit posted,
        # from the same count as the wins and losses (db.trade_tally)
        "ghosted": int(led.get("expired_no_exit") or 0),
        "receipt_points": int(pts.get("points") or 0),
        "avg_gain_pct_on_closes": round(avg) if avg is not None else None,
        "avg_covers_trades": led.get("avg_of"),
        # member_recent_tickers returns a set; slicing it raised TypeError on
        # every trader rank (2026-10-18 audit A5).
        "tickers": sorted(led.get("tickers") or ())[:6],
    }


def _racism_payload(standing: dict, examples: list[dict] | None) -> dict:
    out = {k: standing.get(k) for k in (
        "race_edged", "racial_slurs", "messages", "per_100", "window_days",
        "coverage", "prior_rank", "prior_rank_total", "prior_race_edged",
        "prior_coverage") if k in standing}
    if examples is not None:
        out["examples"] = examples
    return out


def lookup_user_ranks(
    *,
    username: str | None = None,
    metric: str | None = None,
    rank_position: int | None = None,
    top_n: int = 5,
    from_bottom: bool = False,
) -> dict:
    """Look up rank info. Three modes (use exactly one):

      1. `username` set -> that user's trader rank and racism rank, each
         with its evidence.
      2. `metric` + `rank_position` -> the ONE user at that position (no
         cap on N). `from_bottom` counts from the worst end; the returned
         `rank` is still the position from the top ("#49/49").
      3. `metric` in {"trader", "racism"} alone -> the top `top_n`.

    Trader ranks order user_profiles.trader_score. Racism ranks come from
    race_board(): race-edged messages over the last 30 days (2026-09-26,
    replacing the LLM-judged racial_humor_score). Every user in every
    mode carries `trader_evidence` or `racism_evidence`, so a rank is
    never returned without the record behind it (owner, 2026-09-26).

    Returns {"users": [...], "count": int, ...}; errors return
    {"error": "...", "users": []}.
    """
    conn = _db.get_connection()

    if username and username.strip():
        row = conn.execute(
            """SELECT user_id, display_name, username
                 FROM user_profiles
                WHERE LOWER(username) = LOWER(?)""",
            (username.strip(),),
        ).fetchone()
        if not row:
            return {
                "error": f"No profile found for username '{username}'.",
                "users": [],
            }
        trader_ranks, trader_total = _db.get_global_trader_ranks()
        uid = int(row["user_id"])
        board = race_board()
        prior = race_board(offset_days=RACE_WINDOW_DAYS)
        standing = race_standing(uid, board, prior)
        return {
            "users": [{
                "username": row["username"],
                "display_name": row["display_name"],
                "user_id": uid,
                "trader_rank": trader_ranks.get(uid),
                "trader_rank_total": trader_total,
                # The writer's paragraph about the trader is not served
                # (2026-11-20, audit run 13 M3: "tilt-prone gambler" for the
                # member with the best record). The record is, from the log.
                "trader_evidence": trader_evidence(uid),
                "racism_rank": standing["rank"],
                "racism_rank_total": standing["rank_total"],
                "racism_evidence": _racism_payload(
                    standing, race_evidence(uid)),
            }],
            "count": 1,
            "mode": "single_user",
        }

    metric = (metric or "").strip().lower()
    if metric not in ("trader", "racism"):
        return {
            "error": "Must specify either `username` for a single-user "
                     "lookup, or `metric` ('trader' or 'racism') for "
                     "a position / top-N lookup.",
            "users": [],
        }

    if metric == "trader":
        ranked = [
            {"user_id": int(r["user_id"]), "username": r["username"],
             "display_name": r["display_name"]}
            for r in conn.execute(
                """SELECT user_id, display_name, username
                     FROM user_profiles
                    WHERE trader_score IS NOT NULL
                    ORDER BY trader_score DESC, user_id ASC""").fetchall()
        ]
    else:
        board = race_board()
        ranked = [dict(r) for r in board["rows"]]

    def _with_evidence(u: dict, rank: int, detail: bool) -> dict:
        out = {"rank": rank, "rank_total": len(ranked), "metric": metric,
               "username": u["username"], "display_name": u["display_name"],
               "user_id": u["user_id"]}
        if metric == "trader":
            out["trader_evidence"] = trader_evidence(u["user_id"])
        else:
            st = dict(u, rank_total=board["total"],
                      window_days=board["window_days"],
                      coverage=board["coverage"])
            out["racism_evidence"] = _racism_payload(
                st, race_evidence(u["user_id"]) if detail else None)
        return out

    if rank_position is not None:
        try:
            pos = max(1, int(rank_position))
        except (TypeError, ValueError):
            return {
                "error": "rank_position must be a positive integer.",
                "users": [],
            }
        total = len(ranked)
        if pos > total:
            return {
                "error": f"No user at {metric}-rank #{pos} (fewer "
                         f"than {pos} users have a score).",
                "users": [],
            }
        true_rank = total - pos + 1 if from_bottom else pos
        u = _with_evidence(ranked[true_rank - 1], true_rank, detail=True)
        u["from_bottom"] = bool(from_bottom)
        return {"users": [u], "count": 1, "mode": "rank_position"}

    try:
        capped_n = max(1, int(top_n))
    except (TypeError, ValueError):
        capped_n = 5
    users = [_with_evidence(u, i + 1, detail=False)
             for i, u in enumerate(ranked[:capped_n])]
    return {
        "users": users,
        "count": len(users),
        "metric": metric,
        "mode": "top_n",
    }


def resolve_username_to_user_id(username: str | None) -> int | None:
    """Resolve a Discord username to a user_id, trying two sources in order.

    1. user_profiles.username — LLM-canonical, lowercase. Exact match,
       case-insensitive.
    2. chat_messages.author_username — most recent message row's
       author_id. Case-insensitive. Used when a member has chat
       activity but no profile yet.

    Returns None when neither source has an exact match, when input is
    empty / None / whitespace, or when DB access fails.
    """
    if not username:
        return None
    name = username.strip().lstrip("@")
    if not name:
        return None
    conn = _db.get_connection()
    try:
        row = conn.execute(
            "SELECT user_id FROM user_profiles "
            "WHERE LOWER(username) = LOWER(?) LIMIT 1",
            (name,),
        ).fetchone()
        if row:
            return int(row["user_id"])
        row = conn.execute(
            "SELECT author_id FROM chat_messages "
            "WHERE LOWER(author_username) = LOWER(?) "
            "ORDER BY posted_at DESC LIMIT 1",
            (name,),
        ).fetchone()
        if row:
            return int(row["author_id"])
    except Exception as e:
        log.warning(f"resolve_username_to_user_id failed for {name!r}: {e}")
    return None


def get_user_profile_recent_trades_section(user_id: int) -> str:
    """Extract the "Recent trades" markdown section from a user's profile.

    The profile builder lays out user profiles with bold section headers:
      **Personality and style.**
      **Voice.**
      **Retarded takes.**
      **Recent trades.**
      **Recent personal life.**

    This helper pulls the body of the Recent trades section — the bullet
    lines beneath the heading — and returns them as a single string. The
    section ends at the next bold heading of the same shape (`**Word.**`)
    OR end-of-string.

    Returns "" when:
      - the user has no profile row
      - the profile_text is empty
      - the Recent trades heading is absent
      - DB access fails

    Tied to the profile prompt template's heading format. If that template
    changes (e.g. switches to `## Recent Trades` markdown headers), update
    the regex here too.
    """
    if not user_id:
        return ""
    conn = _db.get_connection()
    try:
        row = conn.execute(
            "SELECT profile_text FROM user_profiles WHERE user_id = ? LIMIT 1",
            (int(user_id),),
        ).fetchone()
    except Exception as e:
        log.warning(
            f"get_user_profile_recent_trades_section query failed for "
            f"user_id={user_id}: {e}"
        )
        return ""
    if not row:
        return ""
    text = row["profile_text"] or ""
    if not text:
        return ""
    import re as _re
    m = _re.search(
        r"\*\*Recent\s+trades\.\*\*\s*\n(.*?)(?=\n\*\*[A-Z][^*]*?\.\*\*|\Z)",
        text,
        flags=_re.IGNORECASE | _re.DOTALL,
    )
    if not m:
        return ""
    return m.group(1).strip()


def search_chat_messages_for_ask(
    keyword: str | None = None,
    *,
    days: int = 30,
    username: str | None = None,
    channel_name: str | None = None,
    start_iso: str | None = None,
    end_iso: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """Substring search across chat_messages for /ask tool-calling.

    Three lookup modes, depending on which params are set:

      1. KEYWORD search (keyword set):
         Case-insensitive LIKE on content AND image_ocr_text within
         the trailing `days`-day window. Original behavior.
      2. TIME-WINDOW retrieval (start_iso AND end_iso set,
         keyword empty): returns ALL messages posted between
         start_iso and end_iso (UTC ISO strings), filtered by
         optional username/channel. No keyword needed — SV's
         "what was discussed between 5-9pm EST" lands here.
      3. KEYWORD + WINDOW (both keyword and start/end set):
         keyword match within the explicit window. Use when the
         asker references a topic at a specific time.

    Returns newest-first up to `limit` rows. Caller is responsible
    for the limit — recommended ~200 for time-window queries (more
    coverage), ~20-50 for keyword queries (matches are sparse).

    Used by Gemini's function-calling tool when the asker references
    historical chat content not present in the pre-injected
    subject-verbatim block. Lets the model "look up" what the room
    said about a topic / user / event / time-window without us
    trying to predict every possible lookup at prompt-build time.
    """
    from datetime import datetime, timedelta, timezone
    keyword = (keyword or "").strip() or None
    has_window = bool(start_iso) and bool(end_iso)
    # Shape C: username/channel_name alone is a valid call — recent
    # messages by that user / in that channel within the trailing
    # `days` window. This early return predated shape C (added at the
    # bot layer 2026-06-01) and silently killed it: the bot advertised
    # and validated the shape, then this line returned [] before the
    # filters below ever applied (found 2026-08-19 — the fantasy-league
    # IQ board fabricated 12 verdicts off an empty lookup while 384
    # matching rows sat in the table).
    has_entity_filter = bool((username or "").strip()) or bool(
        (channel_name or "").strip()
    )
    if not keyword and not has_window and not has_entity_filter:
        return []

    sql_parts: list[str] = [
        """SELECT discord_message_id, author_username, author_display,
                  channel_name, content, posted_at, image_ocr_text
             FROM chat_messages"""
    ]
    where: list[str] = []
    params: list = []

    if has_window:
        where.append("posted_at >= ?")
        params.append(start_iso)
        where.append("posted_at <= ?")
        params.append(end_iso)
    else:
        # Trailing days window (legacy keyword-only behavior).
        cutoff = (
            datetime.now(timezone.utc) - timedelta(days=int(days))
        ).isoformat()
        where.append("posted_at >= ?")
        params.append(cutoff)

    if keyword:
        needle = f"%{keyword.lower()}%"
        where.append(
            "(LOWER(COALESCE(content, '')) LIKE ? "
            "OR LOWER(COALESCE(image_ocr_text, '')) LIKE ?)"
        )
        params.extend([needle, needle])

    if username and username.strip():
        where.append("LOWER(author_username) = ?")
        params.append(username.strip().lower())
    if channel_name and channel_name.strip():
        where.append("channel_name = ?")
        params.append(channel_name.strip())

    sql_parts.append("WHERE " + " AND ".join(where) + chat_clause())
    sql_parts.append("ORDER BY posted_at DESC LIMIT ?")
    params.append(int(limit))

    sql = " ".join(sql_parts)
    rows = _db.get_connection().execute(sql, params).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- counts
#
# Read by discord_bot/chat_count.py (2026-10-28): every "how many times
# has X said Y" and "how many messages has X sent" answer. Members by
# author_id, channels by channel_id, windows as UTC ISO bounds.

def _count_where(author_ids=None, since_iso=None, until_iso=None, channel_id=None,
                 like_terms=None) -> tuple[str, list]:
    where, params = ["1=1"], []
    if author_ids:
        where.append(f"author_id IN ({','.join('?' * len(author_ids))})")
        params.extend(int(a) for a in author_ids)
    if since_iso:
        where.append("posted_at >= ?")
        params.append(since_iso)
    if until_iso:
        where.append("posted_at < ?")
        params.append(until_iso)
    if channel_id:
        where.append("channel_id = ?")
        params.append(int(channel_id))
    if like_terms:
        where.append("(" + " OR ".join("LOWER(COALESCE(content, '')) LIKE ?" for _ in like_terms) + ")")
        params.extend(f"%{t.lower()}%" for t in like_terms)
    return " AND ".join(where), params


def chat_count_rows(*, like_terms, author_ids=None, since_iso=None, until_iso=None,
                    channel_id=None) -> list[tuple]:
    """(author_id, channel_id, content, posted_at) of messages whose text
    holds any of `like_terms`, newest first. A substring prefilter: the
    caller matches whole words."""
    w, p = _count_where(author_ids, since_iso, until_iso, channel_id, like_terms)
    return [tuple(r) for r in _db.get_connection().execute(
        f"SELECT author_id, channel_id, content, posted_at FROM chat_messages WHERE {w} "
        "ORDER BY posted_at DESC", p).fetchall()]


def chat_count_groups(*, author_ids=None, since_iso=None, until_iso=None,
                      channel_id=None) -> list[tuple]:
    """(author_id, channel_id, messages) for every author and channel in scope."""
    w, p = _count_where(author_ids, since_iso, until_iso, channel_id)
    return [tuple(r) for r in _db.get_connection().execute(
        f"SELECT author_id, channel_id, COUNT(*) FROM chat_messages WHERE {w} "
        "GROUP BY author_id, channel_id", p).fetchall()]


def chat_log_start(*, author_ids=None, channel_id=None) -> str | None:
    """The first logged message in scope (retention trims the start)."""
    w, p = _count_where(author_ids, None, None, channel_id)
    row = _db.get_connection().execute(
        f"SELECT MIN(posted_at) FROM chat_messages WHERE {w}", p).fetchone()
    return row[0] if row else None


def chat_recent_pool(channel_id: int, *, since_iso: str, n: int) -> tuple[list, list]:
    """(rows since `since_iso`, the last `n` rows) of one channel, each row
    (author_id, posted_at), newest first."""
    conn = _db.get_connection()
    since = conn.execute(
        "SELECT author_id, posted_at FROM chat_messages WHERE channel_id = ? AND posted_at >= ? "
        "ORDER BY posted_at DESC", (int(channel_id), since_iso)).fetchall()
    last = conn.execute(
        "SELECT author_id, posted_at FROM chat_messages WHERE channel_id = ? "
        "ORDER BY posted_at DESC LIMIT ?", (int(channel_id), int(n))).fetchall()
    return [tuple(r) for r in since], [tuple(r) for r in last]


def chat_author_by_name(name: str) -> int | None:
    """The member logged under exactly this username, else exactly this
    display name. A prank rename borrows a display name for a few
    messages, so the author with the most messages under it wins."""
    n = (name or "").strip().lstrip("@").lower()
    if len(n) < 2:
        return None
    conn = _db.get_connection()
    for col in ("author_username", "author_display"):
        r = conn.execute(
            f"SELECT author_id, COUNT(*) AS k FROM chat_messages WHERE LOWER({col}) = ? "
            "GROUP BY author_id ORDER BY k DESC LIMIT 1", (n,)).fetchone()
        if r:
            return int(r[0])
    return None


def chat_names(*, author_ids=(), channel_ids=()) -> tuple[dict, dict]:
    """({author_id: (display, username)}, {channel_id: name}), each from
    the latest logged message."""
    conn = _db.get_connection()
    people, chans = {}, {}
    for a in {int(x) for x in author_ids}:
        r = conn.execute("SELECT author_display, author_username FROM chat_messages "
                         "WHERE author_id = ? ORDER BY posted_at DESC LIMIT 1", (a,)).fetchone()
        if r:
            people[a] = (r[0] or r[1] or "", r[1] or "")
    for c in {int(x) for x in channel_ids}:
        r = conn.execute("SELECT channel_name FROM chat_messages WHERE channel_id = ? "
                         "ORDER BY posted_at DESC LIMIT 1", (c,)).fetchone()
        if r:
            chans[c] = r[0] or ""
    return people, chans


def find_user_messages_matching(
    username: str,
    needle: str,
    *,
    limit: int = 10,
    author_id: int | None = None,
) -> list[dict]:
    """Substring-match a user's actual messages (case-insensitive).
    Returns rows newest-first. Used by the /ask flow to produce
    verbatim receipts when a user challenges a claim with "show me
    where I said that."

    `needle` is matched as a LIKE pattern (callers can include
    SQLite wildcards if they want); helper auto-wraps with % when
    no wildcard char present.
    """
    if not (username or author_id) or not needle:
        return []
    needle = needle.strip()
    pattern = needle if any(c in needle for c in ("%", "_")) else f"%{needle}%"
    if author_id:
        # Identity is author_id (CLAUDE.md): a username changes and a
        # profile check by name missed a member's own lines (2026-10-18 M10).
        rows = _db.get_connection().execute(
            """SELECT discord_message_id, channel_name, content, posted_at,
                      author_display, author_username
               FROM chat_messages
               WHERE author_id = ? AND content LIKE ? COLLATE NOCASE""" + chat_clause() + """
               ORDER BY posted_at DESC LIMIT ?""",
            (int(author_id), pattern, int(limit))).fetchall()
        return [dict(r) for r in rows]
    rows = _db.get_connection().execute(
        """SELECT discord_message_id, channel_name, content, posted_at,
                  author_display, author_username
           FROM chat_messages
           WHERE LOWER(author_username) = LOWER(?)
             AND content LIKE ? COLLATE NOCASE""" + chat_clause() + """
           ORDER BY posted_at DESC
           LIMIT ?""",
        (username.strip(), pattern, int(limit)),
    ).fetchall()
    return [dict(r) for r in rows]


def get_recent_messages_by_author(author_id: int, channel_id: int, *,
                                  minutes: int = 20, limit: int = 6) -> list[str]:
    """The texts of one member's messages in one channel over the last
    `minutes`, newest first. By author_id and channel_id, never by name
    (CLAUDE.md; channel names change). Used to give a subjectless /ask
    ("what happened") the subject the asker was just looking at."""
    from datetime import datetime, timedelta, timezone
    since = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime(
        "%Y-%m-%dT%H:%M:%S")
    rows = _db.get_connection().execute(
        "SELECT content FROM chat_messages WHERE author_id = ? AND channel_id = ? "
        "AND posted_at >= ? ORDER BY posted_at DESC LIMIT ?",
        (int(author_id), int(channel_id or 0), since, int(limit))).fetchall()
    return [r[0] or "" for r in rows]


def get_recent_user_messages(
    username: str,
    *,
    limit: int = 50,
    channel_name: str | None = None,
) -> list[dict]:
    """Return a user's most recent messages, newest-first. Optionally
    scoped to a channel. Used by the profile-refresh pipeline to read
    from the local store instead of re-scanning Discord history.
    """
    if not username:
        return []
    if channel_name:
        rows = _db.get_connection().execute(
            """SELECT discord_message_id, channel_id, channel_name, content,
                      posted_at, has_attachments, attachment_urls, embed_texts,
                      image_ocr_text, image_ocr_status
               FROM chat_messages
               WHERE LOWER(author_username) = LOWER(?)
                 AND channel_name = ?""" + chat_clause() + """
               ORDER BY posted_at DESC
               LIMIT ?""",
            (username.strip(), channel_name, int(limit)),
        ).fetchall()
    else:
        rows = _db.get_connection().execute(
            """SELECT discord_message_id, channel_id, channel_name, content,
                      posted_at, has_attachments, attachment_urls, embed_texts,
                      image_ocr_text, image_ocr_status
               FROM chat_messages
               WHERE LOWER(author_username) = LOWER(?)""" + chat_clause() + """
               ORDER BY posted_at DESC
               LIMIT ?""",
            (username.strip(), int(limit)),
        ).fetchall()
    return [dict(r) for r in rows]


def is_official_caller(author_id: int) -> bool:
    """Return True if this user_id maps to a configured analyst caller.

    Used by the points ledger to apply the caller-only nerf: official
    callers earn points ONLY on wins (entry+winning-close → +5, winning
    standalone screenshot → +2). Losses, ghosts, losing screenshots,
    and pending positions all earn 0 for callers. Members keep the
    full point table.

    The justification: callers are the product (members pay to tail
    them); their score should reward DOCUMENTED WINS, not chat presence
    or ghost-farmed open positions. BK had been accumulating ~30 ghost
    points per refresh from unposted closes; the nerf removes that
    while leaving real win documentation intact.

    Caller status is config-driven (config.py analyst_callers section,
    matched by username) — never derived from row counts, so a caller
    who took the week off doesn't lose their caller designation.
    Returns False on any lookup failure (treat as a member).
    """
    if not author_id:
        return False
    try:
        from config import settings
    except Exception:
        return False
    try:
        row = _db.get_connection().execute(
            "SELECT username FROM user_profiles WHERE user_id = ?",
            (int(author_id),),
        ).fetchone()
    except Exception:
        return False
    if not row:
        return False
    uname = (row["username"] or "").strip().lower()
    if not uname:
        return False
    try:
        for c in settings.resolve_analyst_callers():
            if (c.get("username") or "").strip().lower() == uname:
                return True
    except Exception:
        pass
    return False


def upsert_sleeper_players(rows: list[tuple]) -> int:
    """Replace the sleeper_players cache with a fresh trimmed dump.
    Rows are (player_id, name, position, team). Full replace, not
    incremental — the dump is authoritative and ~11K rows is cheap.

    Anomaly guard: a suspiciously small dump (API hiccup returning a
    near-empty body) must NOT wipe a working cache — the real NFL dump
    is ~11K entries. Keep the stale cache and return 0 instead."""
    if len(rows) < _db.SLEEPER_DUMP_MIN_ROWS:
        return 0
    conn = _db.get_connection()
    conn.execute("DELETE FROM sleeper_players")
    conn.executemany(
        "INSERT OR REPLACE INTO sleeper_players "
        "(player_id, name, position, team, updated_at) "
        "VALUES (?, ?, ?, ?, datetime('now'))",
        rows,
    )
    conn.commit()
    return len(rows)


def get_sleeper_player_names(ids: list[str]) -> dict[str, str]:
    """player_id -> 'Name (POS, TEAM)' for the given ids. Missing ids
    are simply absent from the result — the caller shows the raw id."""
    ids = [str(i) for i in ids if i]
    if not ids:
        return {}
    out: dict[str, str] = {}
    # chunk to stay under SQLite's default 999-var limit
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        placeholders = ",".join("?" * len(chunk))
        rows = _db.get_connection().execute(
            f"SELECT player_id, name, position, team FROM sleeper_players "
            f"WHERE player_id IN ({placeholders})",
            chunk,
        ).fetchall()
        for r in rows:
            extra = ", ".join(x for x in (r["position"], r["team"]) if x)
            out[r["player_id"]] = (
                f"{r['name']} ({extra})" if extra else r["name"]
            )
    return out


def sleeper_players_cache_age_hours() -> float | None:
    """Hours since the cache was last refreshed; None when empty."""
    row = _db.get_connection().execute(
        "SELECT MAX(updated_at) AS ts, COUNT(*) AS n FROM sleeper_players"
    ).fetchone()
    if not row or not row["n"] or not row["ts"]:
        return None
    from datetime import datetime, timezone
    try:
        ts = datetime.fromisoformat(_db._normalize_ts(row["ts"]))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - ts).total_seconds() / 3600.0
    except ValueError:
        return None


def get_catchup_watermark(channel_id: int) -> str | None:
    row = _db.get_connection().execute(
        "SELECT scanned_through FROM chat_catchup_watermark WHERE channel_id = ?",
        (int(channel_id),),
    ).fetchone()
    return row["scanned_through"] if row else None


def set_catchup_watermark(channel_id: int, scanned_through_iso: str) -> None:
    """Seal [.., scanned_through] for this channel: a later catchup only
    gap-scans past it. Only call after a FULL successful history walk."""
    conn = _db.get_connection()
    conn.execute(
        "INSERT INTO chat_catchup_watermark (channel_id, scanned_through, updated_at) "
        "VALUES (?, ?, datetime('now')) "
        "ON CONFLICT(channel_id) DO UPDATE SET "
        "scanned_through = excluded.scanned_through, updated_at = excluded.updated_at",
        (int(channel_id), str(scanned_through_iso)),
    )
    conn.commit()


# --- racism board (2026-09-26) -------------------------------------------
# One tag per chat message (race_tags, written by discord_bot/race_tagger),
# counted over a trailing window. Replaces the LLM-judged
# racial_humor_score as the rank key: that score re-read only the messages
# since the last 6-hourly refresh, so it measured the last few hours of
# chat (one member went 10 -> 92 in two days on 13 lifetime slurs) and no
# member could check it. A count can be checked, and the evidence is the
# tagged messages themselves.

RACE_WINDOW_DAYS = 30

# The dossier renders the board on every /ask and a rank lookup reads it
# twice (this window and the prior one). Each read is two GROUP BYs over
# ~50k rows, so reads within a minute share one result; a tag write
# clears it.
_BOARD_TTL_S = 60
_board_cache: dict[tuple[int, int], tuple[float, dict]] = {}


def _window_bounds(days: int, offset_days: int = 0) -> tuple[str, str]:
    end = datetime.utcnow() - timedelta(days=int(offset_days))
    start = end - timedelta(days=int(days))
    return start.isoformat(), end.isoformat()


def race_untagged(since_iso: str, limit: int = 1000) -> list[dict]:
    """Chat messages at or after `since_iso` with no race tag yet, newest
    first so the current window fills before older history."""
    rows = _db.get_connection().execute(
        "SELECT m.id, m.author_id, m.posted_at, m.content FROM chat_messages m "
        "LEFT JOIN race_tags t ON t.message_id = m.id "
        "WHERE t.message_id IS NULL AND m.posted_at >= ? "
        "ORDER BY m.posted_at DESC LIMIT ?",
        (since_iso, int(limit)),
    ).fetchall()
    return [dict(r) for r in rows]


def insert_race_tags(rows: list[tuple]) -> int:
    """rows: (message_id, author_id, posted_at, race_edged, racial_slurs,
    source). Idempotent: a message already tagged keeps its first tag."""
    if not rows:
        return 0
    _board_cache.clear()
    conn = _db.get_connection()
    cur = conn.executemany(
        "INSERT OR IGNORE INTO race_tags "
        "(message_id, author_id, posted_at, race_edged, racial_slurs, source) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    return cur.rowcount or 0


def race_board(days: int = RACE_WINDOW_DAYS, offset_days: int = 0) -> dict:
    """The racism board over [now - offset - days, now - offset].

    Rank key: race-edged messages in the window, then racial slurs, then
    author_id (deterministic). Only members with at least one race-edged
    message are ranked; everyone else is unranked, not last. `coverage`
    is the share of the window's chat messages that carry a tag, so a
    caller can say the count is still filling in.
    """
    import time as _time
    key = (int(days), int(offset_days))
    hit = _board_cache.get(key)
    if hit and _time.monotonic() - hit[0] < _BOARD_TTL_S:
        return hit[1]
    board = _race_board_uncached(days, offset_days)
    _board_cache[key] = (_time.monotonic(), board)
    return board


def _race_board_uncached(days: int, offset_days: int) -> dict:
    start, end = _window_bounds(days, offset_days)
    conn = _db.get_connection()
    counts = conn.execute(
        "SELECT author_id, SUM(race_edged = 1) AS edged, "
        "       SUM(CASE WHEN race_edged = 1 THEN racial_slurs ELSE 0 END) AS slurs "
        "FROM race_tags WHERE posted_at >= ? AND posted_at < ? "
        "GROUP BY author_id HAVING edged > 0",
        (start, end),
    ).fetchall()
    msgs = {int(r[0]): int(r[1]) for r in conn.execute(
        "SELECT author_id, COUNT(*) FROM chat_messages "
        "WHERE posted_at >= ? AND posted_at < ? GROUP BY author_id",
        (start, end),
    ).fetchall()}
    total_msgs = sum(msgs.values())
    tagged = conn.execute(
        "SELECT COUNT(*) FROM race_tags WHERE posted_at >= ? AND posted_at < ?",
        (start, end),
    ).fetchone()[0]
    ordered = sorted(
        ((int(r["author_id"]), int(r["edged"]), int(r["slurs"] or 0)) for r in counts),
        key=lambda t: (-t[1], -t[2], t[0]),
    )
    names = _race_names([a for a, _, _ in ordered])
    rows = []
    for i, (aid, edged, slurs) in enumerate(ordered):
        n = msgs.get(aid, 0)
        rows.append({
            "rank": i + 1,
            "user_id": aid,
            "username": names.get(aid, ("", ""))[0],
            "display_name": names.get(aid, ("", ""))[1],
            "race_edged": edged,
            "racial_slurs": slurs,
            "messages": n,
            "per_100": round(100 * edged / n, 1) if n else None,
        })
    return {
        "rows": rows,
        "total": len(rows),
        "window_days": int(days),
        "window_start": start[:10],
        "window_end": end[:10],
        "_bounds": (start, end),
        # capped: tags outlive purged chat rows
        "coverage": min(1.0, round(tagged / total_msgs, 3)) if total_msgs else 1.0,
    }


def _race_names(author_ids: list[int]) -> dict[int, tuple[str, str]]:
    """(username, display) per author: the profile row when one exists,
    else the author's most recent chat message."""
    if not author_ids:
        return {}
    conn = _db.get_connection()
    ph = ",".join("?" * len(author_ids))
    out = {int(r["user_id"]): (r["username"] or "", r["display_name"] or r["username"] or "")
           for r in conn.execute(
               f"SELECT user_id, username, display_name FROM user_profiles "
               f"WHERE user_id IN ({ph})", author_ids).fetchall()}
    for aid in author_ids:
        if aid in out:
            continue
        r = conn.execute(
            "SELECT author_username, author_display FROM chat_messages "
            "WHERE author_id = ? ORDER BY posted_at DESC LIMIT 1", (aid,)).fetchone()
        if r:
            out[aid] = (r["author_username"] or "", r["author_display"] or r["author_username"] or "")
    return out


def race_standing(author_id: int, board: dict | None = None,
                  prior: dict | None = None) -> dict:
    """One member's line on the board, with the prior window's rank for a
    month-over-month answer. Unranked members get race_edged 0 and their
    message count, which is the evidence for 'I never said a slur'."""
    board = board or race_board()
    aid = int(author_id)
    row = next((r for r in board["rows"] if r["user_id"] == aid), None)
    if row is None:
        start, end = board["_bounds"]
        n = _db.get_connection().execute(
            "SELECT COUNT(*) FROM chat_messages WHERE author_id = ? "
            "AND posted_at >= ? AND posted_at < ?",
            (aid, start, end),
        ).fetchone()[0]
        row = {"rank": None, "user_id": aid, "race_edged": 0, "racial_slurs": 0,
               "messages": int(n), "per_100": 0.0 if n else None}
    out = dict(row)
    out["rank_total"] = board["total"]
    out["window_days"] = board["window_days"]
    out["coverage"] = board["coverage"]
    if prior is not None:
        prow = next((r for r in prior["rows"] if r["user_id"] == aid), None)
        out["prior_rank"] = prow["rank"] if prow else None
        out["prior_rank_total"] = prior["total"]
        out["prior_race_edged"] = prow["race_edged"] if prow else 0
        out["prior_coverage"] = prior["coverage"]
    return out


def race_evidence(author_id: int, days: int = RACE_WINDOW_DAYS, n: int = 3) -> list[dict]:
    """The member's most recent race-edged messages in the window,
    verbatim, as the receipt for their count."""
    start, end = _window_bounds(days)
    rows = _db.get_connection().execute(
        "SELECT m.posted_at, m.channel_name, m.content FROM race_tags t "
        "JOIN chat_messages m ON m.id = t.message_id "
        "WHERE t.author_id = ? AND t.race_edged = 1 "
        "  AND t.posted_at >= ? AND t.posted_at < ? " + chat_clause("m.channel_id") +
        " ORDER BY t.posted_at DESC LIMIT ?",
        (int(author_id), start, end, int(n)),
    ).fetchall()
    return [{"date": (r["posted_at"] or "")[:10],
             "channel": r["channel_name"],
             "text": " ".join((r["content"] or "").split())[:200]} for r in rows]


def _is_slur(token: str) -> bool:
    try:
        from scripts.slur_patterns import count_racial_slurs
        return count_racial_slurs(token) > 0
    except Exception:
        return False
