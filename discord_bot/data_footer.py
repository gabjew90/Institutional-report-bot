"""The "Data:" footer for /ask answers built from the bot's own feeds.

A grounded answer ends with a numbered Sources list. An answer whose
figures came from a data tool (a price, an earnings date, a Sleeper
score) ended with nothing, so it read as uncited (owner, 2026-09-30:
"some don't have citations"). This names the feeds behind the tools
that returned data on the turn. Rendered from the tool trace in code,
so the model cannot omit or invent it.
"""
from __future__ import annotations

import re

# tool name -> who supplied the data, by the shortest name a reader knows.
# Until 2026-11-26 each entry was a kind with its providers in brackets
# ("live prices (Finnhub, Binance.US, CoinGecko, Yahoo)"), every price
# answer named all four feeds whichever one served the quote, and a stock
# answer ended "company background (Google) · earnings calendar (Finnhub,
# Nasdaq) · live prices (Finnhub, Binance.US, CoinGecko, Yahoo) · company
# and trading data (Yahoo) · news search (Google)" (owner: the Sources
# list is clean and short, the Data line is cluttered). The same answer
# now ends "Google search · Finnhub · Nasdaq · Yahoo".
FEEDS: dict[str, tuple[str, ...]] = {
    # narrowed to the quotes' own sources when the trace recorded them (SRC)
    "lookup_market_price": ("live prices",),
    "lookup_earnings_date": ("Finnhub", "Nasdaq"),
    "lookup_earnings_slate": ("Finnhub", "Nasdaq"),
    "lookup_options_chain": ("Yahoo",),
    "lookup_price_history": ("Yahoo",),
    "lookup_economic_calendar": ("economic calendar",),      # narrowed likewise
    "lookup_fantasy_league": ("Sleeper league",),
    "lookup_user_profile": ("room trade ledger",),
    "lookup_trade_log": ("room trade ledger",),
    "lookup_room_positions": ("room trade ledger",),
    "lookup_research": ("bank research notes",),
    "lookup_ticker_snapshot": ("Yahoo",),
    "lookup_treasury_auctions": ("TreasuryDirect",),
    "margin_math": ("live prices",),
    "event_returns": ("Google search", "Yahoo"),
    "price_stats": ("Yahoo",),
    "asked_fact": ("Google search",),
    "event_search": ("Google search",),
    "spy_holdings": ("Yahoo",),
    "ticker_news": ("Google search",),
    "ticker_primer": ("Google search",),
    "query_data": ("research database",),
}
# A payload row's own `source` -> the provider's name. A tool listed here
# is cited by the providers that served this turn's rows.
SRC = {"finnhub": "Finnhub", "yahoo": "Yahoo", "yahoo_extended_hours": "Yahoo", "binance": "Binance.US",
       "coingecko": "CoinGecko", "forexfactory": "ForexFactory", "fred": "FRED"}
_SRC_TOOLS = frozenset({"lookup_market_price", "lookup_economic_calendar", "margin_math"})
# Providers a payload's own `feed` text may name ("company and trading data
# (Yahoo), reported revenue (Finnhub)").
_KNOWN = (("Yahoo", "Yahoo"), ("Finnhub", "Finnhub"), ("Nasdaq", "Nasdaq"), ("Google", "Google search"),
          ("TreasuryDirect", "TreasuryDirect"), ("ForexFactory", "ForexFactory"), ("CoinGecko", "CoinGecko"),
          ("Binance.US", "Binance.US"), ("Sleeper", "Sleeper league"))


def payload_sources(result) -> list[str]:
    """The `source` of each row in a payload's lists (a quote, a calendar
    event), in first-seen order. Kept on the trace entry as `src`."""
    out: list[str] = []
    if not isinstance(result, dict):
        return out
    for v in result.values():
        if not isinstance(v, list):
            continue
        for row in v[:80]:
            src = row.get("source") if isinstance(row, dict) else None
            if isinstance(src, str) and src and src not in out:
                out.append(src)
    return out[:12]


# Tools whose data is the room's own conversation. The reader is in the
# room, so "Data: room chat" told them nothing (owner, 2026-09-30).
NOT_CITED = frozenset({"search_chat_messages", "chat_recap", "room_said"})

# Statuses that mean the call produced nothing (mirrors bot._FAILED_TOOL_STATUSES).
_FAILED = frozenset({"no_data", "error", "empty", "not_found", "timeout", "not_a_stock", "building",
                     "metric_not_asked"})


def _names(entry: dict) -> list[str]:
    """Who supplied one trace entry's data. The profile tool's racism
    ranking comes from the chat tags, not the trade ledger (2026-10-01:
    a racism board was footed 'room trade ledger'), and a lookup by
    username returns both ranks."""
    tool = str(entry.get("tool") or "")
    if entry.get("feed"):
        # a payload that names the feed it actually used (event_returns,
        # the snapshot with Finnhub's reported revenue)
        feed = str(entry["feed"])
        found = sorted((feed.find(k), name) for k, name in _KNOWN if k in feed)
        return [name for _, name in found] or [feed]
    if tool == "lookup_user_profile":
        args = entry.get("args") or {}
        metric = str(args.get("metric") or "").lower() if isinstance(args, dict) else ""
        if metric == "racism":
            return ["room chat tags"]
        if metric != "trader":
            return ["room trade ledger and chat tags"]
    if tool == "query_data":
        # SQL is cited by the tables it read: a trade-log query was footed
        # "research database" under an answer about who held a stock
        # (2026-11-30, audit run 15 A2)
        args = entry.get("args") or {}
        sql = str(args.get("sql") or "").lower() if isinstance(args, dict) else ""
        named = []
        if re.search(r"\banalyst_trades(?:_real)?\b", sql):
            named.append("room trade ledger")
        if re.search(r"\b(?:latest_pdf_analyses|pdf_analyses|pdf_entities|pdf_files|daily_reports)\b", sql):
            named.append("research database")
        if named:
            return named
    if tool in _SRC_TOOLS:
        served = [SRC[x] for x in entry.get("src") or [] if x in SRC]
        if served:
            return list(dict.fromkeys(served))
    return list(FEEDS.get(tool) or ())


# Feeds whose contribution is figures: cited only when one of the
# payload's numbers is in the answer (2026-10-08 audit: "live prices" on an
# answer whose figures all came from a member's quoted post, "Sleeper
# league" on an answer built from chat). Research, news and the primer
# carry words as much as numbers and stay cited when they ran.
# The earnings slate is names, not numbers: an answer that lists who
# reports uses it with no figure in common (2026-10-18 audit A29, the
# "next week" answer had no Data line).
NUMERIC_TOOLS = frozenset({
    "lookup_market_price", "lookup_earnings_date",
    "lookup_options_chain", "lookup_price_history", "lookup_economic_calendar",
    "lookup_fantasy_league", "lookup_ticker_snapshot", "lookup_trade_log",
    "lookup_room_positions", "lookup_treasury_auctions", "spy_holdings", "margin_math",
    "event_returns", "price_stats"})


def _loose(cores) -> set[str]:
    """Numbers with their whole-number part as well: an answer rounds
    $405.42 to $405."""
    out = set(cores)
    out |= {c.split(".")[0] for c in cores if len(c.split(".")[0]) >= 2}
    return out


def _rounded(cores) -> set[str]:
    """How an answer writes a payload number: rounded to one or two places
    (0.2912 as 0.29) or scaled to thousands, millions or billions (76904704
    as 76.9M). 2026-10-18 audit A29: the snapshot and price feeds behind
    "76.9M shares" and "$0.29" went uncited."""
    out = set()
    for c in cores:
        try:
            v = float(c)
        except ValueError:
            continue
        for x in (v, v / 1e3, v / 1e6, v / 1e9, v / 1e12):
            if x >= 1 or x == v:
                out |= {f"{x:.1f}", f"{x:.2f}"}
    return out


_RECORD_RE = re.compile(r"\b\d{1,2}-\d{1,2}(?:-\d{1,2})?\b")


def payload_figs(text: str) -> set[str]:
    """What a payload contributes: its figures and its win-loss records
    ("1-3" is the whole answer to "how is his team doing")."""
    return numeric_cores(text) | set(_RECORD_RE.findall(text or ""))


def _used(entry: dict, answer: str | None) -> bool:
    if answer is None or str(entry.get("tool") or "") not in NUMERIC_TOOLS:
        return True
    if entry.get("figs") is None:            # no payload numbers recorded for this entry
        return True
    return carries_a_figure(entry, answer)


def carries_a_figure(entry: dict, answer: str) -> bool:
    """Whether the answer uses a number of this entry's payload."""
    figs = entry.get("figs") or ()
    return bool((_loose(figs) | _rounded(figs)) & _loose(payload_figs(answer)))


def footer(tool_trace: list[dict] | None, answer: str | None = None) -> str:
    """'\\n\\nData: a · b' for the providers behind the tools that returned
    data this turn, in first-use order, each once. Empty when no tool did."""
    seen: list[str] = []
    for entry in tool_trace or []:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("status") or "ok") in _FAILED:
            continue
        if not _used(entry, answer):
            continue
        args = entry.get("args") or {}
        if (entry.get("tool") == "query_data" and isinstance(args, dict)
                and "chat_messages" in str(args.get("sql") or "")):
            continue            # the room's own chat, like search_chat_messages
        if (entry.get("tool") == "query_data" and isinstance(args, dict)
                and not re.search(r"\bfrom\b", str(args.get("sql") or ""), re.I)):
            continue            # "SELECT 1" reads no table (2026-10-11 audit)
        for name in _names(entry):
            if name not in seen:
                seen.append(name)
    if not seen:
        return ""
    return "\n\nData: " + " · ".join(seen)


_FIGURE_RE = re.compile(r"\$?\d[\d,]*(?:\.\d+)?\s?(?:%|[BMKT]\b|bn\b)?")


def figures(text: str) -> set[str]:
    """Figures worth matching: a currency or percent, or a number with a
    decimal or at least three digits. Bare small integers ("3 notes",
    "Q4") match everything."""
    out = set()
    for m in _FIGURE_RE.finditer(text or ""):
        f = m.group(0).replace(",", "").replace(" ", "")
        digits = sum(c.isdigit() for c in f)
        if f.isdigit() and len(f) == 4 and f[:2] in ("19", "20"):
            continue                                    # a year, in every dated line
        if f.startswith("$") or f.endswith("%") or "." in f or digits >= 3:
            out.add(f.rstrip("."))
    return out


def numeric_cores(text: str) -> set[str]:
    """The numbers in `figures(text)` without their formatting: '$18.2B',
    '$18.2 billion' and '18.2' all give '18.2'. For checking that a
    rewrite kept every figure when it may spell out units."""
    out = set()
    for f in figures(text):
        m = re.search(r"\d[\d.]*", f)
        if m:
            out.add(m.group(0).rstrip("."))
    return out


# The bot's own no-answer lines (bot.py phase 9 fallbacks).
_FALLBACK_PREFIXES = ("→ No response came back", "→ Thought myself in circles")


MAX_NEWS_LINKS = 2


def _named_first(links: list[dict], answer: str) -> list[dict]:
    """The links whose site the answer names as a publisher come first
    ("(Bloomberg)" and bloomberg.com), the rest in the order given."""
    text = re.sub(r"[^a-z0-9]", "", (answer or "").lower())

    def _named(s: dict) -> bool:
        site = re.sub(r"[^a-z0-9.]", "", (s.get("title") or "").lower()).split(".")[0]
        return len(site) >= 4 and site in text
    return sorted(links, key=lambda s: not _named(s))


def compose(grounding_footer: str, answer: str, news: dict | None,
            tool_trace: list[dict] | None, cite_news: bool = False) -> str:
    """The answer's citation block.

    Google grounding on the answer wins outright, as before. Otherwise:
    the news prefetch's links, but only when the answer carries a figure
    from the news digest (a link cited for a headline the answer never
    used says nothing about where its numbers came from), then the Data
    line naming the bot's own feeds, which includes the news search.
    `cite_news`: the answer's cause was written from the news lines
    (discord_bot/move_cause.py), which often carry no figure, so the links
    are cited without that test, the publishers the answer names first."""
    if (answer or "").lstrip().startswith(_FALLBACK_PREFIXES):
        return ""   # nothing was answered, so nothing was sourced (audit A29)
    if grounding_footer:
        # Google sources plus the bot's own feeds: a grounding footer used
        # to replace the Data line, so a Yahoo price or calendar row went
        # uncited on a grounded answer (2026-10-08 audit, 9 answers).
        data = footer(tool_trace, answer)
        return grounding_footer + ("\n" + data.lstrip("\n") if data else "")
    out = ""
    news = news or {}
    links = news.get("sources") or []
    if links and (cite_news or figures(answer) & figures(news.get("digest") or "")):
        if cite_news:
            links = _named_first(links, answer)
        out = "\n\nSources:\n" + "\n".join(
            f"[{i + 1}] [{(s.get('title') or s['url'])[:80]}](<{s['url']}>)"
            for i, s in enumerate(links[:MAX_NEWS_LINKS]))
    data = footer(tool_trace, answer)
    if data:
        out = out + "\n" + data.lstrip("\n") if out else data
    return out


# A "Sources:" block the model wrote at the end of its answer: a header line
# then only link lines.
_MODEL_SOURCES_RE = re.compile(
    r"\n+[ \t]*\**Sources?:?\**[ \t]*\n(?:[ \t]*(?:\[\d+\][ \t]*)?\[[^\]\n]+\]\(<?https?://[^\n]*\n?)+\s*$")


# A "Data: ..." line the model wrote itself (2026-10-26 audit A32: a post
# with two Data footers).
_MODEL_DATA_RE = re.compile(r"\n+[ \t]*(?:→[ \t]*)?\**Data:\**[ \t]+[^\n]*\s*$")


def strip_model_data(answer: str) -> str:
    """Drop the model's own trailing Data line: its feeds are named by the
    system (2026-10-29 audit A20, written as an arrow line)."""
    return _MODEL_DATA_RE.sub("", answer or "").rstrip()


def strip_model_sources(answer: str) -> str:
    """Drop the model's own trailing Sources block and Data line; the
    system appends the real ones (2026-10-18 audit F7, a post with two)."""
    out = answer or ""
    while True:
        cut = _MODEL_DATA_RE.sub("", _MODEL_SOURCES_RE.sub("", out))
        if cut == out:
            return out.rstrip()
        out = cut
