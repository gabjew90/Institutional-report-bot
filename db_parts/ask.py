"""/ask: query log, quota, bot answers.

Moved verbatim from db.py on 2026-09-01. Every reference to a db.py
function goes through `_db.<name>` so the facade stays the single
patch point and the thread-local connection model lives in db.py.
"""
from datetime import datetime, date, timedelta
import json
import logging

import db as _db  # noqa: E402

log = logging.getLogger("db")


def count_ask_queries_today_for_user(user_id: int) -> int:
    """Count this user's /ask queries since UTC midnight."""
    today_utc_midnight = datetime.utcnow().strftime("%Y-%m-%d 00:00:00")
    row = _db.get_connection().execute(
        "SELECT COUNT(*) AS c FROM ask_queries WHERE user_id = ? AND asked_at >= ?",
        (int(user_id), today_utc_midnight),
    ).fetchone()
    return int(row["c"]) if row else 0


def record_ask_query(user_id: int) -> None:
    conn = _db.get_connection()
    conn.execute("INSERT INTO ask_queries (user_id) VALUES (?)", (int(user_id),))
    conn.commit()


def record_ask_bot_answer(
    asker_user_id: int,
    channel_id: int,
    question: str | None,
    answer: str,
    turn: dict | None = None,
) -> None:
    """Persist the bot's /ask reply so the next /ask from this asker in
    this channel can see it via [YOU said earlier (to this asker, cross-
    window)]: lines — the anti-recycling guard's source of truth when the
    50-msg channel.history window has scrolled past."""
    if not answer or not str(answer).strip():
        return
    conn = _db.get_connection()
    conn.execute(
        "INSERT INTO ask_bot_answers "
        "(asker_user_id, channel_id, question, answer, turn_json) VALUES (?, ?, ?, ?, ?)",
        (
            int(asker_user_id),
            int(channel_id),
            (question or "")[:2000] or None,
            str(answer)[:4000],
            json.dumps(turn) if turn else None,
        ),
    )
    conn.commit()


def get_recent_bot_answers_in_channel(
    channel_id: int,
    limit: int = 6,
    max_age_days: int = 2,
) -> list[dict]:
    """The bot's last `limit` answers in this channel, ANY asker, newest
    first. Same shape as get_recent_bot_answers_to_asker.

    The per-asker view misses what the room actually sees. On
    2026-09-18 three different members asked the same "who's the most
    X" question inside two minutes and got the same cached line about
    the same member four times; each ask was a first ask for that
    asker, so the per-asker guard had nothing to compare against. The
    window is short on purpose: repetition is a within-session read,
    and two days of answers is what a reader remembers."""
    rows = _db.get_connection().execute(
        "SELECT question, answer, answered_at "
        "FROM ask_bot_answers "
        "WHERE channel_id = ? AND answered_at >= datetime('now', ?) "
        "ORDER BY answered_at DESC, id DESC LIMIT ?",
        (int(channel_id), f"-{int(max_age_days)} day", int(limit)),
    ).fetchall()
    return [dict(r) for r in rows]


def get_recent_bot_answers_to_asker(
    asker_user_id: int,
    channel_id: int | None,
    limit: int = 5,
    max_age_days: int = 7,
) -> list[dict]:
    """Return the bot's last `limit` /ask answers to this asker in this
    channel within `max_age_days`, newest first. Returned dicts have
    keys: question, answer, answered_at.

    The recency bound (added 2026-06-10) prevents stale-answer
    injection: count-only bounding meant a quiet channel could surface
    weeks-old answers, suppressing legitimately fresh re-answers when
    circumstances had changed (prices moved, news landed). 7 days
    covers the observed recycling window (the Grand Nagus case was 30
    minutes apart) with a wide margin.

    channel_id None reads every channel: the same description of Wock
    went to BK in two channels three hours apart (2026-10-26 audit A22)."""
    where, params = "asker_user_id = ?", [int(asker_user_id)]
    if channel_id is not None:
        where += " AND channel_id = ?"
        params.append(int(channel_id))
    rows = _db.get_connection().execute(
        "SELECT question, answer, answered_at "
        "FROM ask_bot_answers "
        f"WHERE {where} "
        "  AND answered_at >= datetime('now', ?) "
        "ORDER BY answered_at DESC, id DESC LIMIT ?",
        (*params, f"-{int(max_age_days)} day", int(limit)),
    ).fetchall()
    return [dict(r) for r in rows]


# ------------------------------------------------- ticker primers (2026-09-30)

PRIMER_TTL_DAYS = 30


def get_ticker_primer(symbol: str, max_age_days: int = PRIMER_TTL_DAYS) -> dict | None:
    """The stored primer for `symbol` if it is younger than `max_age_days`."""
    row = _db.get_connection().execute(
        "SELECT symbol, primer, sources, built_at FROM ticker_primers WHERE symbol = ?",
        ((symbol or "").upper(),)).fetchone()
    if not row:
        return None
    try:
        built = datetime.fromisoformat(str(row["built_at"]).replace(" ", "T")[:19])
    except ValueError:
        return None
    from datetime import timezone
    if datetime.now(timezone.utc).replace(tzinfo=None) - built > timedelta(days=max_age_days):
        return None
    import json
    try:
        sources = json.loads(row["sources"] or "[]")
    except ValueError:
        sources = []
    return {"symbol": row["symbol"], "primer": row["primer"], "sources": sources,
            "built_at": str(row["built_at"])}


def upsert_ticker_primer(symbol: str, primer: str, sources: list[dict]) -> None:
    import json
    conn = _db.get_connection()
    conn.execute(
        "INSERT INTO ticker_primers (symbol, primer, sources, built_at) "
        "VALUES (?, ?, ?, strftime('%Y-%m-%dT%H:%M:%S', 'now')) "
        "ON CONFLICT(symbol) DO UPDATE SET primer = excluded.primer, "
        "sources = excluded.sources, built_at = excluded.built_at",
        ((symbol or "").upper(), primer, json.dumps(sources or [])))
    conn.commit()


# ------------------------------- consensus recorded before a report (2026-11-14)

_CONSENSUS_FIELDS = ("eps", "eps_year_ago", "revenue", "revenue_year_ago", "next_eps", "next_revenue")


def upsert_report_consensus(symbol: str, report_date: str, **figures) -> None:
    """Store the estimates for the report `symbol` makes on `report_date`.
    The latest record before the report wins, field by field: a later
    record without a figure keeps the one already stored."""
    vals = [figures.get(f) for f in _CONSENSUS_FIELDS]
    conn = _db.get_connection()
    conn.execute(
        "INSERT INTO report_consensus (symbol, report_date, " + ", ".join(_CONSENSUS_FIELDS)
        + ", captured_at) VALUES (?, ?, " + ", ".join("?" for _ in _CONSENSUS_FIELDS)
        + ", strftime('%Y-%m-%dT%H:%M:%S', 'now')) ON CONFLICT(symbol, report_date) DO UPDATE SET "
        + ", ".join(f"{f} = COALESCE(excluded.{f}, {f})" for f in _CONSENSUS_FIELDS)
        + ", captured_at = excluded.captured_at",
        ((symbol or "").upper(), str(report_date)[:10], *vals))
    conn.commit()


def get_report_consensus(symbol: str, report_date: str, tolerance_days: int = 2) -> dict | None:
    """The estimates recorded for the report nearest `report_date`, within
    `tolerance_days`: the calendar feed and Yahoo can list one report a
    day apart."""
    day = str(report_date)[:10]
    row = _db.get_connection().execute(
        "SELECT * FROM report_consensus WHERE symbol = ? "
        "AND ABS(julianday(report_date) - julianday(?)) <= ? "
        "ORDER BY ABS(julianday(report_date) - julianday(?)), captured_at DESC LIMIT 1",
        ((symbol or "").upper(), day, tolerance_days, day)).fetchone()
    return dict(row) if row else None


def bot_answers_mentioning(terms: list[str], days: int = 7, limit: int = 2) -> list[dict]:
    """The bot's own recent answers, any channel, whose question or answer
    names one of `terms`, newest first. What the room was already told
    about a subject (2026-10-06: the bot listed Anduril exposure without
    KRKNF, which it had named the day before)."""
    terms = [t for t in (terms or []) if t and len(t) >= 2][:4]
    if not terms:
        return []
    where = " OR ".join(["(question LIKE ? OR answer LIKE ?)"] * len(terms))
    params: list = []
    for t in terms:
        params += [f"%{t}%", f"%{t}%"]
    rows = _db.get_connection().execute(
        "SELECT question, answer, answered_at FROM ask_bot_answers "
        f"WHERE answered_at >= datetime('now', ?) AND ({where}) "
        "ORDER BY answered_at DESC, id DESC LIMIT ?",
        (f"-{int(days)} day", *params, int(limit)),
    ).fetchall()
    return [dict(r) for r in rows]


def ask_turn_of_answer(channel_id: int, text: str, hours: int = 72) -> dict | None:
    """What the bot answer whose text is `text` (a reply's parent) was about,
    or None for an answer not found or older than the record
    (discord_bot/follow_up.py)."""
    import re as _re
    norm = lambda s: _re.sub(r"\s+", " ", (s or "")).strip()
    probe = norm(text)[:80]
    if len(probe) < 12:
        return None
    rows = _db.get_connection().execute(
        "SELECT answer, turn_json FROM ask_bot_answers WHERE channel_id = ? "
        "AND answered_at >= datetime('now', ?) ORDER BY id DESC LIMIT 120",
        (int(channel_id), f"-{int(hours)} hour")).fetchall()
    for answer, turn in rows:
        if probe in norm(answer):
            try:
                return json.loads(turn) if turn else None
            except ValueError:
                return None
    return None


def recent_chart(channel_id: int, minutes: int = 30) -> dict | None:
    """The last chart the bot drew in this channel, for "make this same chart
    but ..." asked without a reply (discord_bot/chart_tool.py)."""
    row = _db.get_connection().execute(
        "SELECT turn_json FROM ask_bot_answers WHERE channel_id = ? AND turn_json LIKE '%\"chart\": {%' "
        "AND answered_at >= datetime('now', ?) ORDER BY id DESC LIMIT 1",
        (int(channel_id), f"-{int(minutes)} minute")).fetchone()
    try:
        return (json.loads(row[0]) or {}).get("chart") if row else None
    except ValueError:
        return None


def asker_of_bot_answer(channel_id: int, text: str, hours: int = 48) -> int | None:
    """Who asked the bot answer whose text is `text` (a reply's parent), by
    matching its opening against the bot's recent answers in the channel.
    2026-10-26 audit F1: a reply under the answer about 2Pale's game loaded
    the replier's own league data."""
    import re as _re
    norm = lambda s: _re.sub(r"\s+", " ", (s or "")).strip()
    probe = norm(text)[:80]
    if len(probe) < 20:
        return None
    rows = _db.get_connection().execute(
        "SELECT asker_user_id, answer FROM ask_bot_answers WHERE channel_id = ? "
        "AND answered_at >= datetime('now', ?) ORDER BY id DESC LIMIT 60",
        (int(channel_id), f"-{int(hours)} hour")).fetchall()
    for uid, answer in rows:
        if probe in norm(answer):
            return int(uid)
    return None


def record_outcome_read(answer: dict, reading: dict, messages: int) -> None:
    """Store how one /ask answer was received (discord_bot/room_outcome.py).
    `answer` is a row of room_outcome.answers, `reading` a checked reading.
    A second read of the same answer replaces the first."""
    conn = _db.get_connection()
    conn.execute(
        "INSERT OR REPLACE INTO ask_outcome_reads (answer_id, answered_at, channel_id, shape, verdict, "
        "by_asker, messages, evidence_json, note, version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (int(answer["id"]), answer["answered_at"], int(answer["channel_id"]), answer.get("shape"),
         reading["verdict"], int(bool(reading.get("by_asker"))), int(messages),
         json.dumps({"ids": reading.get("evidence") or [], "unbacked": bool(reading.get("unbacked")),
                     "said": reading.get("said"), "model": reading.get("model")}),
         (reading.get("note") or "")[:160], int(reading.get("v") or 0)))
    conn.commit()


def outcome_reads(days: float = 30.0) -> list[dict]:
    """The stored readings of the last `days`, oldest first, each with the
    answer's question and text for the report."""
    rows = _db.get_connection().execute(
        "SELECT r.answer_id, r.answered_at, r.channel_id, r.shape, r.verdict, r.by_asker, r.messages, "
        "r.evidence_json, r.note, r.version, a.question, a.answer FROM ask_outcome_reads r "
        "LEFT JOIN ask_bot_answers a ON a.id = r.answer_id WHERE r.answered_at >= datetime('now', ?) "
        "ORDER BY r.answered_at", (f"-{float(days)} days",)).fetchall()
    keys = ("answer_id", "answered_at", "channel_id", "shape", "verdict", "by_asker", "messages",
            "evidence_json", "note", "version", "question", "answer")
    return [dict(zip(keys, r)) for r in rows]
