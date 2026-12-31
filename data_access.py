"""What one /ask turn may read, enforced in code (2026-12-15, owner).

The model writes its own SQL through `query_data`. It ran on a read-only
connection with the whole database behind it, so any member's question
could reach stored profiles' private columns, what other members asked the
bot, and every channel's messages whoever was asking. The prompt said which
tables to use, and nothing enforced it.

Two limits:

- **Tables.** `open_limited(path)` opens the connection the model's SQL
  runs on. A statement may read the tables the tool documents
  (`OPEN_TABLES`) and nothing else, `user_profiles` only in its
  documented columns, and the trade log without its results.
- **Channels.** `set_for(guild, member)` records, for the turn, the
  channels Discord shows the asker. `chat_clause()` goes into every
  query that returns other people's message text, and the SQL tool reads
  `chat_messages` through a view with the same filter. On 2026-12-15 every
  stored channel was visible to every verified member, so for them nothing
  changes. An unverified member can still type in two open channels.

The turn's limit lives in a context variable, which asyncio carries into
tasks and threads. Jobs outside a turn have none and read everything.
"""
from __future__ import annotations

import contextvars
import logging
import re
import secrets
import sqlite3

log = logging.getLogger(__name__)

# None: not a member's turn (a job, a test), everything is readable.
# An empty set: the asker could not be placed, and no stored chat is.
_visible: contextvars.ContextVar[frozenset[int] | None] = contextvars.ContextVar("visible_channels", default=None)

OPEN_TABLES = frozenset({
    # documented in the tool's description
    "chat_messages", "analyst_trades", "analyst_trades_real", "race_tags",
    "latest_pdf_analyses", "pdf_analyses", "pdf_files", "pdf_entities", "daily_reports", "user_profiles",
    # the bot's own copies of public data
    "report_consensus", "calendar_posts", "ticker_primers", "symbol_market_cap", "sleeper_players",
})
PROFILE_COLUMNS = ("user_id", "username", "display_name", "trader_score", "message_count_at_update", "updated_at")
# The trade log for history and holdings: who logged what, when. The
# columns a result can be worked out from are left out (2026-12-31, owner:
# performance questions cannot bypass the one tally through the model's own
# SQL). In 192 days of logs most of the SQL over these tables was a win
# rate or an average gain counted from raw rows, and wrong. An entry's
# price is offered as `entry_price`. Results come from lookup_trade_log.
TRADE_TABLES = ("analyst_trades", "analyst_trades_real")
TRADE_COLUMNS = ("id", "posted_at", "author", "author_id", "caller", "tracking_mode", "is_trade", "action",
                 "ticker", "contract_type", "strike", "expiry")
TRADE_RESULT_RE = re.compile(
    r"\b(?:trade_scoreboard|gain_pct|inferred_status|expiry_close|gemini_json|price)\b", re.I)
TRADE_RESULT_ERROR = (
    "analyst_trades here has no gains, exit prices or results: SQL over its rows cannot count wins. "
    "Call lookup_trade_log for any win rate, record, average gain or biggest win (scope 'room' lists "
    "every member, `username` or `caller` one person, kind 'biggest'). Columns for history and holdings: "
    + ", ".join(TRADE_COLUMNS) + ", entry_price (opens and adds)")


def trade_result_error(sql: str) -> str | None:
    """The message for SQL that asked the trade tables for a result, or None."""
    low = (sql or "").lower()
    if "trade_scoreboard" in low or ("analyst_trades" in low and TRADE_RESULT_RE.search(low)):
        return TRADE_RESULT_ERROR
    return None


def visible_channels(guild, member) -> frozenset[int]:
    """The server's channels and threads this member can see. Empty when
    the member or the server is unknown (a direct message, an empty
    cache)."""
    if not hasattr(member, "guild_permissions"):
        return frozenset()
    out = set()
    for ch in list(getattr(guild, "channels", None) or []) + list(getattr(guild, "threads", None) or []):
        try:
            if ch.permissions_for(member).view_channel:
                out.add(int(ch.id))
        except Exception:
            continue            # a channel that cannot be judged is not shown
    return frozenset(out)


def set_for(guild, member) -> None:
    """Record what this turn's asker may see. Never raises: a failure shows
    no stored chat. A channel Discord no longer lists (deleted, an archived
    thread) is not in the set, since nothing says who could read it."""
    try:
        visible = visible_channels(guild, member)
    except Exception as e:
        log.warning(f"channel access could not be worked out, hiding stored chat: {type(e).__name__}: {e}")
        visible = frozenset()
    _visible.set(visible)


def chat_clause(column: str = "channel_id") -> str:
    """The extra condition for a query over chat messages, starting with
    " AND ", or "" outside a member's turn."""
    visible = _visible.get()
    if visible is None:
        return ""
    return f" AND {column} IN ({','.join(str(int(c)) for c in sorted(visible))})"


def open_limited(db_path: str, timeout: float = 3.0) -> sqlite3.Connection:
    """A connection that can read what this turn may read and nothing else.

    The database file is attached under a name drawn for this connection,
    and every open table is offered as a view of the plain name. The model
    cannot write the attached name, so it cannot go around a view (a first
    version left `main.chat_messages` reachable through a WITH clause of the
    same name). The authorizer then refuses every table that is not open,
    an unqualified one included."""
    from urllib.parse import quote
    conn = sqlite3.connect(":memory:", uri=True, timeout=timeout)
    schema = "s_" + secrets.token_hex(8)
    conn.execute(f"ATTACH DATABASE ? AS {schema}", (f"file:{quote(db_path)}?mode=ro",))
    real = {r[0].lower() for r in conn.execute(
        f"SELECT name FROM {schema}.sqlite_master WHERE type IN ('table', 'view')")}
    for t in sorted(OPEN_TABLES & real):
        cols, cond = "*", ""
        if t == "chat_messages":
            have = {r[1] for r in conn.execute(f"PRAGMA {schema}.table_info({t})")}
            cond = chat_clause() if "channel_id" in have else (" AND 0" if _visible.get() is not None else "")
        elif t == "user_profiles":
            have = {r[1] for r in conn.execute(f"PRAGMA {schema}.table_info({t})")}
            cols = ", ".join(c for c in PROFILE_COLUMNS if c in have)
        elif t in TRADE_TABLES:
            have = {r[1] for r in conn.execute(f"PRAGMA {schema}.table_info({t})")}
            cols = ", ".join(c for c in TRADE_COLUMNS if c in have)
            if "price" in have:
                cols += ", CASE WHEN action IN ('open', 'add') THEN price END AS entry_price"
        conn.execute(f"CREATE TEMP VIEW {t} AS SELECT {cols} FROM {schema}.{t} WHERE 1{cond}")
    closed = real - OPEN_TABLES

    def allow(action, arg1, arg2, where, _source):
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION:
            return sqlite3.SQLITE_DENY if (arg2 or "").lower() == "load_extension" else sqlite3.SQLITE_OK
        if action != sqlite3.SQLITE_READ:
            return sqlite3.SQLITE_DENY
        table = (arg1 or "").lower()
        if where == schema:
            # through one of the views above, or inside a view of the
            # database itself (latest_pdf_analyses reads pdf_analyses)
            return sqlite3.SQLITE_OK if table in OPEN_TABLES else sqlite3.SQLITE_DENY
        if table in closed or table.startswith(("sqlite_", "pragma_")):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK        # a temp view, json_each, or a name the statement defines
    conn.set_authorizer(allow)
    return conn
