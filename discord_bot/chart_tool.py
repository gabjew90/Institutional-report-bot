"""`draw_chart`: the model says what to chart, code fetches the data, computes
the statistics and draws it (2026-12-30).

Until this date the model drew every chart itself: it retyped the fetched
series into Python and styled it from scratch. In the ten chart turns of
2026-12-29 and 12-30 that gave one turn that ran out of output with 368 price
bars waiting to be retyped, one chart with S&P 500 closes made up (July
6,910.5, the close was 7,489.72) and a correlation worked out from them (0.14,
the real figures give 0.40), and a room count that changed from 155 to 926
because the next question counted something else.

Here a series is named, not typed: a ticker, a query over the bot's database,
or values that must be in what the turn already saw. Values made up for a joke
are welcome and the image says they are. The spec and the plotted figures are
stored with the answer (follow_up.record), so a reply that changes the range
runs the same query over the new dates.

A title may carry only figures the chart has. One that does not is replaced by
a plain one and the model is told, so a bad title never costs the chart.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from report import chart_render as cr

log = logging.getLogger(__name__)

TOOL = "draw_chart"
MAX_CALLS = 5
MAX_SERIES = 4
_MAX_PANELS = 3             # series in different units get one each
_MAX_POINTS = 400           # drawn
_MAX_BARS = 45              # categories a bar chart can label
_TOLD_POINTS = 60           # listed back to the model and stored for a reply
_CARRIED = ("data", "labels", "start", "end", "by", "kind", "invented", "trend", "log", "correlate",
            "source", "subtitle", "title", "notes")
_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
FAILED_LINE = "→ The chart face-planted on the way out. Say \"chart it\" and I'll take another swing."
INVENTED = "Numbers invented for the bit"
UNVERIFIED = "Omnibeta estimate, no source verified"


@dataclass
class Turn:
    """One /ask turn's chart."""
    wanted: bool = False            # the asker asked for a chart or changed one
    question: str = ""              # the asker's own words
    prior: dict | None = None       # {"spec", "figures"} of the chart being changed
    loose: bool = False             # the prior is only the channel's last chart, nobody replied to it
    evidence: object = None         # callable: everything the turn has seen, as text
    spec: dict | None = None
    figures: dict | None = None
    png: bytes | None = None
    chat_ok: bool = True            # this turn may read the room's messages
    calls: int = 0
    forced: bool = False
    failed: str = ""                # why the last call drew nothing
    known: set = field(default_factory=set)    # data whose figures the model has been handed
    unproven: list = field(default_factory=list)  # replies about an unverified chart: it is no source for itself
    cache: dict = field(default_factory=dict)
    sandbox: list = field(default_factory=list)  # an image the model's own Python drew
    chart: object = None            # the cr.Chart that was drawn, to redraw without a false title
    both: bool = False              # told once that invented and source do not go together
    honest: str = ""                # what code adds to the subtitle when a value is invented
    plain: str = ""                 # the title code writes from the figures
    said: list = field(default_factory=list)     # `reading` of the drawn figures
    dropped: list = field(default_factory=list)  # words chart_words took out


# ---------------------------------------------------------------- dates

def _today() -> date:
    import pytz
    from config import settings
    return datetime.now(pytz.timezone(settings.timezone)).date()


def _iso(v) -> str:
    s = str(v or "").strip()[:10]
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        return ""


def period(label, by: str) -> str | None:
    """The key a row and a price bar share: "2026-07" for a month, the Monday
    for a week, the date for a day. None when the label is no date."""
    s = str(label or "").strip()
    try:
        if by == "year":
            return s[:4] if re.fullmatch(r"\d{4}(-\d{2}(-\d{2}.*)?)?", s) else None
        if by == "month":
            m = re.match(r"^(\d{4})-(\d{2})(?:-|$)", s)
            return f"{m[1]}-{m[2]}" if m and 1 <= int(m[2]) <= 12 else None
        if by == "week":
            if re.fullmatch(r"\d{4}-W?\d{1,2}", s):
                y, w = re.split(r"-W?", s)
                d = datetime.strptime(f"{y}-{int(w)}-1", "%Y-%W-%w").date()
            else:
                d = date.fromisoformat(s[:10])
            return (d - timedelta(days=d.weekday())).isoformat()
        return date.fromisoformat(s[:10]).isoformat() if _ISO_RE.match(s) else None
    except ValueError:
        return None


def guess_by(labels) -> str:
    """How the rows are bucketed, from their labels, or "" for categories."""
    ls = [str(x or "").strip() for x in labels]
    if not ls:
        return ""
    if all(re.fullmatch(r"(?:19|20)\d{2}", x) for x in ls):
        return "year"
    if all(re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", x) for x in ls):
        return "month"
    if all(re.fullmatch(r"\d{4}-W?\d{2}", x) for x in ls):
        return "week"
    if all(_ISO_RE.match(x) for x in ls):
        ds = sorted(date.fromisoformat(x[:10]) for x in ls)
        gaps = {(b - a).days for a, b in zip(ds, ds[1:])}
        if len(ds) > 2 and gaps and min(gaps) >= 28:
            return "month"
        return "week" if len(ds) > 2 and gaps and min(gaps) >= 7 else "day"
    return ""


def next_period(key: str, by: str) -> str:
    if by == "year":
        return str(int(key) + 1)
    if by == "month":
        y, m = map(int, key.split("-"))
        return f"{y + m // 12}-{m % 12 + 1:02d}"
    return (date.fromisoformat(key) + timedelta(days=7 if by == "week" else 1)).isoformat()


def _first_day(key: str) -> date:
    return date.fromisoformat((key + "-01-01"[len(key) - 4:])[:10])


def short_bars(keys: list, by: str, start: str, end: str, today: date, from_start: bool) -> dict:
    """{period: why} for the first and last bars of a count that cover only
    part of their week, month, year or day. Such a bar is no low, starts no
    trend and is left out of a correlation. One that covers nine tenths of
    its period counts as whole."""
    if not by or not keys:
        return {}
    out: dict = {}
    days = lambda k: (_first_day(next_period(k, by)) - _first_day(k)).days
    first = period(start, by) if start and from_start else None
    if first in keys:
        missed = (date.fromisoformat(start) - _first_day(first)).days
        if missed > days(first) * 0.1:
            out[first] = f"is short: it is counted only from {start}"
    last = date.fromisoformat(end) if end else today
    had = (last - _first_day(keys[-1])).days + (1 if end else 0)     # today itself is not over
    if had < days(keys[-1]) * 0.9:
        out[keys[-1]] = f"is short: it is counted only to {end}" if end else "is not over: it runs through today"
    return out


def shown(key: str, by: str, years: bool) -> str:
    """A period as the axis writes it."""
    if by == "month":
        d = date.fromisoformat(key + "-01")
        return d.strftime("%b '%y" if years else "%b")
    if by in ("week", "day"):
        d = date.fromisoformat(key)
        return f"{d:%b} {d.day}" + (f" '{d:%y}" if years else "")
    return key


def coarser(start: str, today: date) -> str:
    """The bar that keeps a price line readable over this long a stretch."""
    days = (today - date.fromisoformat(start)).days
    return "day" if days <= 200 else "week" if days <= 1200 else "month"


# ---------------------------------------------------------------- series


class ChartError(Exception):
    """Told to the model, which can fix the call."""


class NoData(ChartError):
    """The series does not exist for that window: the reply says so itself."""


# Yahoo lists other things under BTC (a trust) and TON-USD (another token)
_COINS = {c: f"{c}-USD" for c in ("BTC", "ETH", "SOL", "DOGE", "ADA", "AVAX", "XRP", "BNB", "LINK", "LTC", "DOT", "TRX",
                                  "NEAR", "OP")} | {"SUI": "SUI20947-USD", "TON": "TON11419-USD", "ARB": "ARB11841-USD",
                                                    "APT": "APT21794-USD"}


def _coin(symbol: str) -> str:
    """Yahoo's symbol for a coin, or ""."""
    s = (symbol or "").strip().lstrip("$").upper()
    return _COINS.get(s.removesuffix("-USD")) or (s if s.endswith("-USD") else "")


_YIELDS = {"^IRX": "3-month yield", "^FVX": "5-year yield", "^TNX": "10-year yield", "^TYX": "30-year yield"}


def _is_level(symbol: str) -> bool:
    return symbol in _YIELDS or symbol.startswith("^VIX")


def _display(symbol: str) -> str:
    from discord_bot import price_stats
    coin = next((c for c, s in _COINS.items() if s == symbol), "")
    return _YIELDS.get(symbol) or price_stats._DISPLAY.get(symbol) or coin


async def _price(symbol: str, start: str, end: str, by: str) -> dict:
    """{"key": {open, high, low, close, volume}} by period, and the last close
    before the window as the base."""
    from discord_bot.ask_tools import _index_alias
    from report import market_data
    symbol = _index_alias(symbol.strip().lstrip("$").upper())
    symbol = _coin(symbol) or symbol
    interval = {"day": "1d", "week": "1wk"}.get(by, "1mo")
    lead = {"day": 10, "week": 21}.get(by, 62)
    first = (date.fromisoformat(start) - timedelta(days=lead)).isoformat()
    # Yahoo leaves the end date out
    stop = (date.fromisoformat(end) + timedelta(days=1)).isoformat() if end else None
    # closes as printed: adjusted for splits, not for dividends
    calls = [asyncio.to_thread(market_data.fetch_price_history, symbol, first, stop, interval, False)]
    if by != "day" and not end:
        # Yahoo serves the week or month still open a day behind about one time in two
        calls.append(asyncio.to_thread(market_data.fetch_price_history, symbol,
                                       (_today() - timedelta(days=10)).isoformat(), None, "1d", False))
    begins = period(start, by if by != "year" else "month")
    midway = begins != start if by == "week" else by != "day" and start[8:10] != "01"
    if midway:
        # the bar holding the start opened before it: the week of Jan 1 begins in
        # December, and its previous bar is no base for a year-to-date change
        lead_in = (market_data.fetch_price_history, symbol,
                   (date.fromisoformat(start) - timedelta(days=10)).isoformat(), start, "1d", False)
        calls.append(asyncio.to_thread(*lead_in))
    bars, *recent = await asyncio.gather(*calls)
    before = []
    if midway:
        near = recent.pop() or await asyncio.to_thread(*lead_in)
        before = [b for b in near or [] if b["date"][:10] < start]
    if bars and recent and recent[0]:
        now = recent[0][-1]
        if period(now["date"], "month" if by == "year" else by) == period(bars[-1]["date"], "month" if by == "year" else by):
            bars = bars[:-1] + [{**bars[-1], "close": now["close"], "high": max(bars[-1]["high"], now["high"]),
                                 "low": min(bars[-1]["low"], now["low"])}]
    if not bars:
        raise NoData(f"no price history for {symbol} over that window. Say so, never fill it from memory")
    out, base = {}, None
    for b in bars:
        k = period(b["date"], by if by != "year" else "month")
        if k is None:
            continue
        if k < begins:
            base = b["close"]
            continue
        if by == "year":
            k = k[:4]
        if k in out:                      # Yahoo adds today's bar to an open week or month
            o = out[k]
            o.update(high=max(o["high"], b["high"]), low=min(o["low"], b["low"]), close=b["close"],
                     volume=max(o.get("volume") or 0, b.get("volume") or 0))
        else:
            out[k] = dict(b)
    if not out:
        raise NoData(f"no price history for {symbol} over that window. Say so, never fill it from memory")
    return {"symbol": symbol, "bars": out, "base": before[-1]["close"] if before else base,
            "rough": bool(midway and base and not before)}


_TYPED_BOUND_RE = re.compile(r"posted_at(?:[^()<>=]*\))?\s*(?:[<>]=?|between(?:\s+\S+\s+and)?)\s*'20\d\d-", re.I)


async def _query(sql: str, start: str, end: str) -> tuple[list, list]:
    """(labels, [(column, values)]) from a query whose first column is the
    label and whose other columns are numbers."""
    from discord_bot.ask_tools import _execute_query_data
    low = sql
    if _TYPED_BOUND_RE.search(re.sub(r"\bcase\b.*?\bend\b", "", low, flags=re.I | re.S)):
        raise ChartError("the query has its own dates typed in: set `start` and `end` to the dates you want and write "
                         ":start and :end in the query")
    for word, val in (("start", start), ("end", end)):
        if re.search(rf":{word}\b", low):
            if not val:
                raise ChartError(f"the query uses :{word}, so give `{word}` as a date")
            low = re.sub(rf"(['\"]?):{word}\b\1", f"'{val}'", low)
    res = await _execute_query_data({"sql": low})
    if res.get("status") != "ok":
        wrong = str(res.get("error") or "the query failed")
        raise ChartError(wrong + (". Prices are in no table: send the ticker as `symbol`" if "lookup_" in wrong else ""))
    rows, cols = res.get("rows") or [], res.get("columns") or []
    if not rows:
        raise NoData("the query returned no rows for that window")
    if res.get("truncated"):
        raise ChartError("the query returned more rows than are read at once: group by week or month, or add a LIMIT")
    if len(cols) < 2:
        raise ChartError("the query must return the label first and at least one number after it")
    out = []
    for c in cols[1:]:
        vals = [_number(r.get(c)) for r in rows]
        if any(v is not None for v in vals):
            out.append((c, vals))
    if not out:
        raise ChartError("the columns after the first must be numbers")
    return [r.get(cols[0]) for r in rows], out


def _number(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(str(v).replace(",", "").replace("$", "").rstrip("%"))
    except ValueError:
        return None
    return f if f == f and abs(f) != float("inf") else None


_MARKET_WORD_RE = re.compile(
    r"\b(?:s\s?&\s?p|spx|spy|nasdaq|ndx|qqq|dow|russell|vix|treasur\w+|yields?|bitcoin|btc|eth|gold|oil|brent|wti|"
    r"(?:share|stock|closing|close)\s+prices?|closes?|index\s+level)\b", re.I)


_PRICE_WORD_RE = re.compile(r"\b(?:prices?|clos(?:e|es|ing)|index\s+level)\b", re.I)
# "S&P 500 during earnings season", "Bitcoin price vs ETF demand": what the
# series is comes before the preposition
_CUT_RE = re.compile(r"\s*(?:[,(:]|\b(?:during|around|after|before|on|vs\.?|versus|into|through|since|per|by|for)\b).*$", re.I | re.S)
_FUNDAMENTAL_RE = re.compile(
    r"\b(?:revenues?|sales|eps|earnings|profits?|income|margins?|cash|capex|debt|costs?|cogs|expenses?|spending|orders|"
    r"units?|users?|subscribers?|customers?|headcount|employees|dividends?|buybacks?|shares\s+out\w*|short\s+interest|"
    r"holdings|bid[\s-]to[\s-]cover|auctions?|production|reserves|demand|supply|imports?|exports?|inventor\w+|"
    r"mentions?|messages?|posts?|trades|alerts|wins?|loss(?:es)?|estimates?|forecasts?|targets?|guidance)\b", re.I)


def is_market_history(name: str, labels) -> bool:
    """A market series over dates: it is fetched, never made up or recalled."""
    dated = bool(guess_by(labels)) or sum(bool(re.match(
        r"^(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?(?:\s+['\d]+)?$|^(?:19|20)\d\d$",
        str(x).strip(), re.I)) for x in labels) >= max(2, len(labels) * 0.6)
    if not dated:
        return False
    if any(int(y) > _today().year for x in labels for y in re.findall(r"\b(20\d\d)\b", str(x))):
        return False                 # a projection, not history
    name = name or ""
    head = _CUT_RE.sub("", name) or name
    if not _MARKET_WORD_RE.search(head) and not _FUNDAMENTAL_RE.search(head):
        head = name
    if _FUNDAMENTAL_RE.search(head) and not _PRICE_WORD_RE.search(head):
        return False                 # a company's or a room's figure that names a ticker
    if _MARKET_WORD_RE.search(head):
        return True
    from discord_bot import listed_symbols
    return any(listed_symbols.is_listed(t.lstrip("$")) for t in re.findall(r"\$[A-Za-z]{1,5}\b|\b[A-Z]{3,5}\b", head)
               if t.lstrip("$").upper() not in ("CEO", "IQ", "GDP", "CPI", "ROI"))


def _check_typed(name: str, labels, values, invented: bool, evidence: str, source: str = "") -> bool:
    """True when every value is in what the turn saw. False when the model
    names who published them and the turn cannot show it: the API often
    returns no trace of a search it ran, so the image calls them an estimate
    and credits nobody (a yearly series from memory had gone out as ASPS's)."""
    if is_market_history(name, labels):
        raise ChartError(f"'{name}' is a market series over dates: give its ticker as `symbol` and it is "
                         "fetched. Typed values are not accepted for it, invented or not")
    if invented:
        return True
    from discord_bot.figure_provenance import evidence_values
    seen = evidence_values(evidence or "")
    bad = [v for v in values if v is not None and not any(
        abs(abs(v) * k - s) <= max(abs(s) * 0.006, 0.0051) for s in seen for k in (1, 1e3, 1e6, 1e9, 100))]
    if bad and source:
        return False
    if bad:
        # the values are not repeated here: this text is evidence for the next call
        raise ChartError(f"{len(bad)} of the {len(values)} values of '{name}' are in nothing this turn has read. Look them up "
                         "first (a data tool, `sql`, `symbol`, or Google with who published them as "
                         "`source`). If the chart is a joke "
                           "or a hypothetical, pass invented=true and the image says the numbers are made up")
    return True


_RANK = {"day": 0, "week": 1, "month": 2, "year": 3}


def _select_list(sql: str) -> list[str]:
    """What the outer query selects, one item a column. Inner queries and the
    bodies of a WITH are in brackets and are passed over."""
    depth, start, items = 0, None, []
    for m in re.finditer(r"[(),]|\b(?:select|from)\b", sql, re.I):
        t = m.group(0).lower()
        depth += (t == "(") - (t == ")")
        if depth or t in "()":
            continue
        if t == "select":
            start = m.end()
        elif start is not None:
            items.append(sql[start:m.start()].strip())
            start = m.end()
            if t == "from":
                break
    return items


def _label_expr(sql: str) -> str:
    """The query's own expression for its label, or the whole query when the
    label is an alias of an inner one."""
    first = (_select_list(sql) or [""])[0]
    return sql if first and "(" not in first else first


def _own_bucket(labels: list, sql: str = "") -> str:
    """What one row stands for: a day, a week, a month, a year, or "" for a
    category. The label's own expression decides where the labels could be
    read two ways ("2026-07" is July, or week 7). Date words elsewhere in the
    query ("since the start of the month") say nothing about the rows."""
    first = _label_expr(sql)
    by = guess_by(labels)
    if not by:
        return ""
    if re.fullmatch(r"\d{4}-W?\d{2}", str(labels[0]).strip()):
        return "week" if re.search(r"%[WVU]", sql) else by
    if by != "year" and sql:
        if re.search(r"'weekday\s", first, re.I):
            return "week"
        if re.search(r"%Y-%m-01|start\s+of\s+month", first, re.I):
            return "month"
        return "day"
    return by


def _by_posting(sql: str) -> bool:
    """The label is the day something was posted or filed (posted_at,
    uploaded_at), not an expiry."""
    first = _label_expr(sql)
    return bool(re.search(r"\w_at\b", first, re.I)) and not (first == sql and re.search(r"\bselect\s+(?:\w+\.)?expiry\b", sql, re.I))


def _counts(sql: str) -> bool:
    """The query's number is a plain count or sum: a missing month is a zero,
    and two rows of one month add up. A rate or an average is neither."""
    code = re.sub(r"'[^']*'", "''", sql)
    ranks = r"\b(?:row_number|rank|dense_rank|ntile|lag|lead|first_value|last_value)\s*\([^()]*\)\s*over\b"
    if re.search(r"\)\s*over\b", re.sub(ranks, "", code, flags=re.I), re.I):
        return False                             # a running total has no zeros
    return bool(re.search(r"\b(?:count|sum|total)\s*\(", code, re.I)) and not re.search(r"/|\bavg\s*\(", code, re.I)


def _adds(sql: str) -> bool:
    """Two rows of one period may be summed. Not when each counts people once."""
    return _counts(sql) and not re.search(r"\bcount\s*\(\s*distinct\b", sql, re.I)


async def _rows(spec: dict, data: list, start: str, end: str, evidence: str, today: date, chat_ok: bool) -> tuple:
    """The queried and typed series as {name, unit, scale, labels, values,
    counts, own}, and where they came from."""
    out, sources = [], []
    for i, d in enumerate(data):
        name = str(d.get("name") or "").strip()
        if d.get("sql"):
            sql = str(d["sql"])
            if not chat_ok and "chat_messages" in sql.lower():
                raise ChartError("the room's messages are not a source for this question")
            # a message is stored with its time in UTC: the last day counts whole
            through = end or (today + timedelta(days=1)).isoformat()
            labels, cols = await _query(sql, start, f"{through}T23:59:59")
            own, counts = _own_bucket([x for x in labels if x is not None], sql), _counts(sql) and _unit(d) != "%"
            for col, vals in cols:
                out.append({"at": i, "name": name if name and len(cols) == 1 else str(col).replace("_", " "),
                            "unit": _unit(d), "scale": "count" if counts and not _unit(d) else f"sql{i}", "labels": labels, "values": vals,
                            "counts": counts, "adds": counts and _adds(sql), "own": own,
                            "from_start": ":start" in sql, "to_end": ":end" in sql, "posted": _by_posting(sql),
                            # a list cut to its top N says nothing about the periods it leaves out
                            "zeros": counts and not re.search(r"\bhaving\b", sql, re.I)
                            and not re.search(rf"\blimit\s+{len(labels)}\b", sql, re.I)})
            low = sql.lower()
            sources.append("Room trade log" if "trade" in low else "Bank research notes" if "pdf_" in low
                           else "Room chat log")
        elif d.get("values"):
            labels = [str(x) for x in (spec.get("labels") or [])]
            vals = [_number(v) for v in d["values"]]
            if len(labels) != len(vals):
                raise ChartError(f"'{name}' has {len(vals)} values for {len(labels)} labels")
            src = str(spec.get("source") or "").strip()[:40]
            known = _check_typed(name, labels, vals, bool(spec.get("invented")), evidence, src)
            out.append({"at": i, "name": name, "unit": _unit(d), "scale": "typed", "labels": labels, "values": vals,
                        "counts": False, "own": _own_bucket(labels)})
            if not spec.get("invented"):
                sources.append((src or "Figures from this chat") if known else UNVERIFIED)
        elif not d.get("symbol"):
            raise ChartError("each series needs one of symbol, sql or values")
    return out, sources


def _bucketed(row: dict, by: str) -> dict:
    """{period: value} for one series, its rows read as what they are."""
    out: dict = {}
    for lab, v in zip(row["labels"], row["values"]):
        if lab is None:
            continue
        k = str(lab).strip()
        if by:
            k = period(k, row["own"]) or k
            if row["own"] != by:
                k = period(k, by) or k
        if k in out and not row.get("adds"):
            if by == "week" and row["own"] == "week":     # %W splits the week of New Year's Day in two
                raise ChartError(f"'{row['name']}' has two rows for the week of {k}, which %W splits at New Year: "
                                 "label each week by its Monday, date(posted_at, 'weekday 0', '-6 days')")
            raise ChartError(f"'{row['name']}' has several rows for {k}" + (f": group the query by {by}" if by else ""))
        out[k] = (out[k] or 0) + (v or 0) if k in out else v
    return out


def _range_bars(start: str, end: str, today: date, by: str, every_day: bool = False) -> str:
    """The bar for a price: the one asked for, unless it is too many bars."""
    first, last = date.fromisoformat(start), date.fromisoformat(end) if end else today
    by = by or coarser(start, last)
    if period(start, by) == period(last.isoformat(), by):
        by = coarser(start, last)                # December "by month" is one bar: show its days
    days = (last - first).days
    if by == "day" and days * (1 if every_day else 0.7) > _MAX_POINTS:
        by = "week"
    if by == "week" and days / 7 > _MAX_POINTS:
        by = "month"
    if by == "month" and days / 30.4 > _MAX_POINTS:
        by = "year"
    return by


async def resolve(spec: dict, evidence: str, today: date, chat_ok: bool = True) -> dict:
    """The spec with its data: {"labels", "keys", "by", "series", "candles",
    "sources", "partial"}. Raises ChartError."""
    data = [d for d in (spec.get("data") or []) if isinstance(d, dict)]
    if not data:
        raise ChartError("`data` is empty: name at least one series with symbol, sql or values")
    start, end = _iso(spec.get("start")), _iso(spec.get("end"))
    if start and end and start > end:
        raise ChartError("`start` is after `end`")
    if end and end >= today.isoformat():
        end = ""                                 # through now
    by = str(spec.get("by") or "").strip().lower().rstrip("s")
    by = {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year", "1d": "day", "1wk": "week",
          "1mo": "month"}.get(by, by)
    by = by if by in _RANK else ""
    kind = _kind(spec)
    # the queries and typed values first: their rows decide the price bars
    rows, sources = await _rows(spec, data, start, end, evidence, today, chat_ok)
    symbols = [(i, d) for i, d in enumerate(data) if d.get("symbol") and not d.get("sql") and not d.get("values")]
    if len(rows) + len(symbols) > MAX_SERIES:
        raise ChartError(f"at most {MAX_SERIES} series fit one chart, this has {len(rows) + len(symbols)}: "
                         "leave some out and say which in the reply")
    owns = {r["own"] for r in rows}
    if "" in owns:
        if symbols:
            raise ChartError("a price series can only join rows labelled by date (YYYY-MM or YYYY-MM-DD)")
        if len(owns) > 1:
            raise ChartError("one series is labelled by date and another is not: give both the same labels")
        by = ""                                  # people or things: there is no period
    elif owns:
        most = max(owns, key=_RANK.get)
        if by and _RANK[by] < _RANK[most]:
            raise ChartError(f"the rows are by {most}, so they cannot be shown by {by}: send `data` again with the "
                             f"query grouped by {by}")
        by = by or most
    found: list = [(r["at"], r, _bucketed(r, by)) for r in rows]
    for _, r, got in found:
        if not by or not r.get("posted"):
            continue                             # typed values and expiries have the dates they were given
        now, next_day = (period((today + timedelta(days=n)).isoformat(), by) for n in (0, 1))
        if next_day != now and next_day in got:
            # messages are stored in UTC, so an evening in New York has some of tomorrow's
            v = got.pop(next_day)
            if r["adds"]:
                got[now] = (got.get(now) or 0) + (v or 0)
        for k in [k for k in got if start and k < period(start, by) or end and k > period(end, by)]:
            got.pop(k)                           # the query has dates of its own, and the chart another window
        if not got:
            raise NoData("the query returned no rows for that window")
        if r["zeros"] and r["from_start"]:
            got.setdefault(period(end, by) if end else now, 0)     # gone quiet is a zero, not an earlier end
    keys0 = sorted({k for _, _, got in found for k in got}) if by else []
    candles: dict = {}
    rough: list = []
    if symbols:
        if not start:
            start = ((keys0[0] + "-01-01"[len(keys0[0]) - 4:])[:10] if keys0
                     else (today - timedelta(days=183)).isoformat())
        by = by if rows else _range_bars(
            start, end, today, by, any(_coin(str(d["symbol"])) for _, d in symbols))
        prices = await asyncio.gather(*[_price(str(d["symbol"]), start, end, by) for _, d in symbols])
        # a volatility index or a yield is read as a level, in a panel of its own, while there is room for panels
        level = {g["symbol"] for g in prices if _is_level(g["symbol"])}
        if len(rows) + len(symbols) > _MAX_PANELS and not all(g["symbol"] in _YIELDS for g in prices):
            level = set()
        many = sum(g["symbol"] not in level for g in prices) > 1
        for (i, d), g in zip(symbols, prices):
            usual = "change" if many and kind != "scatter" and g["symbol"] not in level else "level"
            change = not (kind == "candles" and len(symbols) == 1 and not rows) and str(d.get("show") or usual).lower().startswith("change")
            closes = {k: b["close"] for k, b in g["bars"].items()}
            if len(closes) < 2 and not keys0:
                raise NoData(f"the feed has a single price for {_display(g['symbol']) or g['symbol']} in that window, not a history. Say so")
            base = g["base"] or next(iter(closes.values()))
            # rows that begin later than `start` trim the price, so its zero moves with them
            earlier = [v for k, v in closes.items() if keys0 and k < keys0[0]]
            if earlier:
                base = earlier[-1]
            elif change and g.get("rough"):
                rough.append(g["symbol"])
            got = {k: round((v / base - 1) * 100, 2) for k, v in closes.items()} if change else closes
            if keys0:                                 # only the periods the rows cover
                # (a count's empty month is a zero, so there the stretch decides)
                whole = any(r.get("zeros") for r in rows)
                got = {k: v for k, v in got.items() if (keys0[0] <= k <= keys0[-1] if whole else k in keys0)}
                if not got:
                    raise NoData(f"{g['symbol']} has no bar in the periods of the other series")
            elif len(symbols) == 1:
                candles = g["bars"]
            unit = "%" if change or g["symbol"] in _YIELDS else ("" if g["symbol"].startswith("^") else "$")
            found.append((i, {"name": str(d.get("name") or "").strip() or _display(g["symbol"]) or g["symbol"].lstrip("^"),
                              "unit": unit, "scale": "change" if change else "yield" if g["symbol"] in _YIELDS else g["symbol"], "counts": False,
                              "price": True}, got))
            sources.append("Yahoo Finance")
    found.sort(key=lambda t: t[0])                    # the order the model gave
    if by:
        keys = sorted({k for _, _, got in found for k in got})
        if any(r.get("zeros") for r in rows) and not (by == "day" and symbols):
            k, full = keys[0], []
            while k <= keys[-1] and len(full) <= _MAX_POINTS:
                full.append(k)
                k = next_period(k, by)
            keys = full
    else:
        keys = list(dict.fromkeys(k for _, _, got in found for k in got))
    if len(keys) > _MAX_POINTS:
        raise ChartError(f"that is over {_MAX_POINTS} points: group the query by {'month' if by == 'week' else 'week'}"
                         if by else f"that is over {_MAX_POINTS} rows: add a LIMIT")
    years = by != "year" and bool(by) and len({k[:4] for k in keys}) > 1
    # no messages is a zero, before the first day counted there is nothing
    empty = lambda r, k: 0 if r.get("zeros") and not (by and start and r["from_start"] and k < (period(start, by) or "")) else None
    series = [cr.Series(r["name"], [got.get(k, empty(r, k)) for k in keys], r["unit"], r["scale"],
                        joined=bool(r.get("price"))) for _, r, got in found]
    scales = {(s.unit, s.scale) for s in series}
    if len(scales) > 1 and len(series) > _MAX_PANELS:
        raise ChartError(f"series in different units get a panel each, and one image holds {_MAX_PANELS} panels, not "
                         f"{len(series)}: leave some out, or give prices show='change' so they share one scale")
    asked = [r for r in rows if r["counts"] and r.get("posted")]
    short = short_bars(keys, by, start, end if any(r["to_end"] for r in asked) else "", today,
                       any(r["from_start"] for r in asked)) if asked and (keys or [""])[-1] <= period(
        end or today.isoformat(), by or "day") else {}
    partial = ""
    if by in ("month", "week", "year") and not end and keys and period(today.isoformat(), by) == keys[-1]:
        partial = keys[-1]
    if len(series) == 1 and (kind == "ranked" or not by and kind != "line" and len(keys) > _MAX_BARS):
        order = sorted((i for i, v in enumerate(series[0].values) if v is not None),
                       key=lambda i: -series[0].values[i])
        keys = [keys[i] for i in order]
        series[0].values = [series[0].values[i] for i in order]
        labels, by = [shown(k, by, years) if by else k for k in keys], ""    # best first is no time order
    else:
        labels = [shown(k, by, years) if by else k for k in keys]
    return {"labels": labels, "keys": keys, "by": by, "series": series,
            "candles": [candles[k] for k in keys if k in candles] if kind == "candles" else [],
            "sources": list(dict.fromkeys(sources)), "partial": partial, "rough": rough,
            "counted": [bool(r["counts"]) for _, r, _ in found],
            "short": short if by else {}, "open": bool(not end and by and keys and keys[-1] >= period((today - timedelta(days=4 if by == "day" else 0)).isoformat(), by))}


def _unit(d: dict) -> str:
    u = str(d.get("unit") or "").strip().lower()
    return "$" if u in ("$", "usd", "dollars") else "%" if u in ("%", "percent", "pct") else ""


# ---------------------------------------------------------------- figures

def pearson(a, b) -> tuple[float, int] | None:
    pts = [(float(x), float(y)) for x, y in zip(a, b) if x is not None and y is not None]
    n = len(pts)
    if n < 3:
        return None
    mx, my = sum(x for x, _ in pts) / n, sum(y for _, y in pts) / n
    sxx, syy = sum((x - mx) ** 2 for x, _ in pts), sum((y - my) ** 2 for _, y in pts)
    if not sxx or not syy:
        return None
    return sum((x - mx) * (y - my) for x, y in pts) / (sxx * syy) ** 0.5, n


def figures(res: dict) -> dict:
    """What the chart shows, for the model's words and for a later reply."""
    out: dict = {"by": res["by"] or "category", "series": []}
    labels = res["labels"]
    short = {res["keys"].index(k) for k in res.get("short") or {}}
    for s, counted in zip(res["series"], res.get("counted") or [False] * len(res["series"])):
        pts = [(i, v) for i, v in enumerate(s.values) if v is not None]
        if not pts:
            continue
        full = [p for p in pts if p[0] not in short] if counted else pts
        full = full if len(full) > 1 else pts
        hi, lo = max(pts, key=lambda t: t[1]), min(full, key=lambda t: t[1])
        row = {"name": s.name, "unit": s.unit, "highest": [labels[hi[0]], hi[1]], "lowest": [labels[lo[0]], lo[1]],
               "average": round(sum(v for _, v in full) / len(full), 2)}
        if s.scale == "change":
            row["measured_from"] = "0% at the start"
        if s.scale == "count" and all(float(v).is_integer() for _, v in pts):
            row["total"] = sum(int(v) for _, v in pts)
            top = hi[1] / row["total"] * 100 if row["total"] else 0
            row["highest_share_pct"] = round(top, 1)
        if res["by"]:
            row["first"], row["last"] = [labels[pts[0][0]], pts[0][1]], [labels[pts[-1][0]], pts[-1][1]]
            if len(full) < len(pts):
                row["first_full"], row["last_full"] = [[labels[p[0]], p[1]] for p in (full[0], full[-1])]
            if s.unit != "%":
                pc = lambda a, b: round((b / a - 1) * 100, 1) if a else None
                if len(full) < len(pts):
                    row["change_first_full_to_last_full_pct"] = pc(full[0][1], full[-1][1])
                    if hi[0] <= full[-1][0]:
                        row["change_high_to_last_full_pct"] = pc(hi[1], full[-1][1])
                else:
                    row["change_first_to_last_pct"] = pc(pts[0][1], pts[-1][1])
                    row["change_high_to_last_pct"] = pc(hi[1], pts[-1][1])
                    row["change_low_to_last_pct"] = pc(lo[1], pts[-1][1])
        step = max(1, -(-len(pts) // _TOLD_POINTS))
        keep = pts[::-1][::step][::-1]
        row["points"] = [[labels[i], v] for i, v in keep]
        if step > 1:
            row["points_shown"] = f"every {step}th"
        out["series"].append(row)
    if len(res["series"]) == 2:
        r = pearson(*[[v for i, v in enumerate(s.values) if i not in short] for s in res["series"]])
        if r:
            out["correlation"] = {"r": round(r[0], 2), "n": r[1]}
    if res["candles"]:
        hi, lo = max(b["high"] for b in res["candles"]), min(b["low"] for b in res["candles"])
        out["intraday_high_low"] = [round(hi, 2), round(lo, 2)]
        out["wicks"] = [labels[next(i for i, b in enumerate(res["candles"]) if b[k] == v)] for k, v in (("high", hi), ("low", lo))]
    for k, why in (res.get("short") or {}).items():
        out["last_period" if k == res["keys"][-1] else "first_period"] = f"{labels[res['keys'].index(k)]} {why}"
    if any(UNVERIFIED == src for src in res["sources"]):
        out["estimate"] = True
    if res["partial"]:
        out["last_period"] = f"{labels[res['keys'].index(res['partial'])]} is not over: it runs through today"
    return out


def reading(res: dict, figs: dict) -> list[str]:
    """What the figures say, worked out here so the words need not guess:
    0.64 over six months had been titled "track closely", and two peaks two
    months apart "peaking together"."""
    out, rows = [], figs["series"]
    if not res["by"]:
        return out
    if res.get("rough"):
        out.append(f"the change is measured from the {res['by']} before the start, because the feed did not give the day "
                   "before it: say the percentages are approximate")
    for row in rows:
        a, b = row.get("first_full", row["first"])[1], row.get("last_full", row["last"])[1]
        end = b if row.get("measured_from") else b - a
        out.append(f"{row['name']} ends {'higher than' if end > 0 else 'lower than' if end < 0 else 'level with'} where it starts"
                   + (f" ({row['first_full'][0]} to {row['last_full'][0]}, the full {res['by']}s)" if row.get("first_full") else ""))
    corr = figs.get("correlation")
    if 1 < len(rows) and len({row["highest"][0] for row in rows}) > 1 and not (corr and corr["r"] < 0):
        out.append("they do not peak together: " + ", ".join(f"{row['name']} on {row['highest'][0]}" for row in rows))
    if corr:
        size = abs(corr["r"])
        word = "strong" if size >= 0.7 else "moderate" if size >= 0.5 else "weak" if size >= 0.3 else "next to none"
        out.append(f"the correlation is {word}" + (f", but {corr['n']} points prove nothing" if corr["n"] < 12 else ""))
    return out


def _unsourced(text: str, evidence: str) -> list[str]:
    from discord_bot import figure_provenance as fp
    rep = fp.check(text, evidence)
    return [f.token.strip() for f in rep.unsourced]


def _quotable(res: dict, figs: dict) -> str:
    """The numbers a title or a note may quote. The date labels are left out:
    the 3 of "Sep 3" would vouch for "up 300%"."""
    vals: list = [len(res["labels"])]
    for s in res["series"]:
        vals += [v for v in s.values if v is not None]
    for row in figs["series"]:
        vals += [row[k] for k in row if k.startswith(("change_", "average", "total", "highest_share")) and row[k] is not None]
        hi, lo = row["highest"][1], row["lowest"][1]
        if row.get("last") and row["unit"] != "%":
            vals += [round(b / a, 2) for a, b in ((row["first"][1], row["last"][1]), (lo, hi), (lo, row["last"][1])) if a]
        elif lo:
            vals.append(round(hi / lo, 2))
    vals += figs.get("intraday_high_low") or []
    if figs.get("correlation"):
        vals += [figs["correlation"]["r"], figs["correlation"]["n"]]
    text = " ".join(f"{v:g}" if abs(v) < 1e5 else str(v) for v in (round(float(v), 4) for v in vals))
    return text if res["by"] else text + "\n" + " ".join(res["labels"])


def plain_title(res: dict, spec: dict, figs: dict | None = None) -> str:
    """A title from the figures alone, for a chart whose own was missing or
    said something the figures do not."""
    rows = (figs or {}).get("series") or []
    # the last bar is the present only when the window runs through today and the bar is whole
    now = lambda v, u: f", now {cr.num(v, u)}" if res.get("open") and "last_period" not in (figs or {}) else ""
    cap = lambda t: t[:1].upper() + t[1:]
    if rows and res["candles"]:
        i = max(range(len(res["candles"])), key=lambda j: res["candles"][j]["high"])
        u, last = rows[0]["unit"], res["candles"][-1]["close"]
        return cap(f"{rows[0]['name']} peaked at {cr.num(res['candles'][i]['high'], u)} ({res['labels'][i]})" + (
            f", now {cr.num(last, u)}" if res.get("open") else ""))
    pct = lambda v: f"{'up' if v >= 0 else 'down'} {abs(v):.1f}%"
    if rows and res["by"] and all(r.get("measured_from") for r in rows) and len(rows) < 4:
        return cap(", ".join(f"{r['name']} {pct(r['last'][1])}" for r in rows))
    if len(rows) == 1:
        r = rows[0]
        top, u = cr.num(r["highest"][1], r["unit"]), r["unit"]
        if not res["by"]:
            return cap(f"{r['highest'][0]} leads at {top}")
        if r["highest"][0] == r["last"][0]:
            return cap(f"{r['name']} ends at its high, {top}")
        return cap(f"{r['name']} peaked at {top} in {r['highest'][0]}" if res["by"] in ("month", "year") else
                   f"{r['name']} peaked at {top} ({r['highest'][0]})" + now(r["last"][1], u))
    names = [s.name for s in res["series"]]
    head = " and ".join(names) if len(names) < 3 else ", ".join(names)
    head = head[:1].upper() + head[1:]
    if res["by"] and len(res["labels"]) > 1:
        return f"{head}, {res['labels'][0]} to {res['labels'][-1]}"
    return head


# ---------------------------------------------------------------- the call

def merged(args: dict, base: dict | None, loose: bool = False) -> dict:
    """The call laid over the chart it changes. What the call leaves out is
    kept. New dates or data leave the old title, notes and subtitle behind."""
    args = {k: v for k, v in (args or {}).items() if v not in (None, "", [])}
    add = args.pop("add", None)
    if not base:
        return args
    out = {k: base[k] for k in _CARRIED if base.get(k) not in (None, "", [])}
    if add and args.get("data") and out.get("data"):
        args["data"] = list(out["data"]) + [d for d in args["data"] if d not in out["data"]]
    if any(k in args and args[k] != base.get(k) for k in ("data", "labels", "start", "end", "by")):
        for k in ("title", "subtitle", "notes"):
            out.pop(k, None)
    if "data" in args and not add:
        # a new subject keeps the dates and drops what described the old one
        for k in ("invented", "source", "kind", "labels", "correlate", "by") + (("start", "end") if loose else ()):
            out.pop(k, None)
    out.update(args)
    if "start" in args and "end" not in args and out.get("end") and str(args["start"]) > str(out["end"]):
        out.pop("end")
    return out


def _data_key(spec: dict) -> str:
    return json.dumps({k: spec.get(k) for k in ("data", "labels", "start", "end", "by", "invented")}
                      | {"kind": _kind(spec)},
                      sort_keys=True, default=str)


def _what_key(spec: dict) -> str:
    """The data alone: a bar and a line of it have the same figures."""
    return json.dumps({k: spec.get(k) for k in ("data", "labels", "start", "end", "by")}, sort_keys=True, default=str)


def all_invented(spec: dict | None) -> bool:
    """Nothing on the chart is real, so its words claim nothing."""
    data = (spec or {}).get("data") or []
    return bool((spec or {}).get("invented")) and all(d.get("values") for d in data if isinstance(d, dict))


async def redraw_without(turn: Turn, gone: set) -> None:
    """The same chart without the words in `gone`, (what, text) pairs. The
    title gives way to the one built from the figures."""
    c = turn.chart
    texts = {what.split()[0]: text for what, text in gone}
    if "title" in texts:
        c.title = turn.plain
        turn.spec.pop("title", None)
    if "subtitle" in texts:
        c.subtitle = turn.honest                 # what is invented stays said
        turn.spec.pop("subtitle", None)
    if "note" in texts:
        bad = {text for what, text in gone if what.startswith("note")}
        turn.spec["notes"] = [n for n in turn.spec.get("notes") or [] if isinstance(n, dict)]
        c.notes = [n for n in c.notes if n[1] not in bad]
        turn.spec["notes"] = [n for n in turn.spec.get("notes") or [] if str(n.get("text") or "").strip()[:44] not in bad]
    try:
        turn.png = await asyncio.to_thread(cr.render, c)
    except Exception as e:                       # the drawn one, false words and all, is not posted
        log.warning(f"chart redraw failed: {e}")
        turn.png, turn.failed = None, "render"


_SAYS_ROUGH_RE = re.compile(r"\b(?:(?:rough|my|best|wild|ballpark|unverified|unsourced)\s+(?:own\s+)?(?:estimat\w*|guess\w*|"
                            r"numbers?|figures?|math)|guesstimat\w*|ballpark|no\s+(?:verified\s+)?source|unverified)\b", re.I)


def own_up(answer: str, turn: Turn | None) -> str:
    """The words under values nobody could vouch for say so."""
    if not turn or not turn.png or not (turn.figures or {}).get("estimate") or _SAYS_ROUGH_RE.search(answer or ""):
        return answer
    return (answer or "").rstrip() + "\n\n→ Those numbers are my rough estimate, no source verified."


def settle(answer: str, turn: Turn, evidence: str) -> tuple[str, str]:
    """(text, label): the words under a drawn chart. A line with a figure the
    turn never saw goes, and when every line has one, code writes the caption.
    A chart whose numbers are invented says so, and its joke stays whole."""
    if not turn.png or not (answer or "").strip() or (turn.spec or {}).get("invented"):
        return answer, ""
    from discord_bot import figure_provenance as fp
    rep = fp.check(answer, evidence, turn.question)
    if rep.action == "stripped":
        return rep.answer, f"chart-text:stripped:{len(rep.stripped_lines)}"
    if rep.action == "all-unsourced":
        return caption(turn), "chart-text:caption"
    return answer, ""


def _kind(spec: dict) -> str:
    kind = str(spec.get("kind") or "").lower().strip()
    return {"bars": "bar", "column": "bar", "columns": "bar", "candle": "candles", "candlestick": "candles",
            "candlesticks": "candles", "ranking": "ranked", "leaderboard": "ranked", "lines": "line"}.get(kind, kind)


def pick_kind(spec: dict, res: dict) -> str:
    """The form asked for when the data can take it."""
    kind = _kind(spec)
    n = len(res["labels"])
    if kind == "scatter" and len(res["series"]) != 2 or kind == "ranked" and len(res["series"]) != 1 \
            or kind == "candles" and not res["candles"] or kind not in cr.KINDS:
        kind = "line" if res["by"] and n > 16 else "bar"
    if kind == "line" and n == 1:
        kind = "bar"
    if kind == "bar" and not res["by"] and len(res["series"]) == 1 and n <= cr.MAX_RANKED and not cr.names_fit(res["labels"]):
        kind = "ranked"                          # every bar keeps its name
    if kind == "bar" and (n > _MAX_BARS or n * len(res["series"]) > 60):
        kind = "line" if res["by"] else "ranked" if len(res["series"]) == 1 else "bar"
    return kind


_EXTREME_RE = re.compile(r"\b(?:highs?|lows?|peak(?:ed)?|top|bottom(?:ed)?|trough|ath|max|min)\b", re.I)
_BAR_WORD_RE = re.compile(r"\b(?:hourly|daily|weekly|monthly|yearly|annual)(?=\s+(?:candle\w*|bars)\b)", re.I)


def _true_bars(text: str, res: dict) -> str:
    """The bar size a price chart is said to have is the one drawn: a year of
    weekly bars had gone out as "Daily candles"."""
    word = {"day": "daily", "week": "weekly", "month": "monthly", "year": "yearly"}.get(res["by"])
    if not word or res["sources"] != ["Yahoo Finance"]:
        return text
    return _BAR_WORD_RE.sub(lambda m: word.capitalize() if m.group(0)[0].isupper() else word, text)


def _notes(spec: dict, res: dict, evidence: str) -> tuple[list, list]:
    out, bad = [], []
    for n in (spec.get("notes") or [])[:3]:
        if not isinstance(n, dict):
            continue
        at, text = str(n.get("at") or "").strip(), str(n.get("text") or "").strip()
        key = period(at, res["by"]) if res["by"] else None
        spot = [(v, i) for i, v in enumerate(res["series"][0].values) if v is not None]
        i = {"max": max(spot)[1], "min": min(spot)[1], "last": spot[-1][1]}.get(at.lower()) if spot else None
        i = i if i is not None else next((i for i, (k, lab) in enumerate(zip(res["keys"], res["labels"]))
                  if at.lower() in (str(k).lower(), str(lab).lower()) or (key and key == k)), None)
        if i is None or not text:
            continue
        if res["candles"] and _EXTREME_RE.search(text):
            continue                             # the high and the low are printed already, from the wicks
        wrong = [] if spec.get("invented") else _unsourced(text, evidence)
        if wrong:
            bad += wrong
        else:
            out.append((i, text[:44]))
    return out, bad


def footer(res: dict, today: date) -> str:
    src = ", ".join(res["sources"]) or "Omnibeta Research, a serious institution"
    return f"{src}. {'Through ' if res['partial'] else ''}{today:%b} {today.day}, {today.year}"


async def execute(args: dict, turn: Turn, today: date | None = None) -> dict:
    """Run one draw_chart call. Never raises."""
    turn.calls += 1
    if turn.calls > MAX_CALLS:
        return {"status": "ok" if turn.png else "error",
                "next": "No more drawing this turn. Write the reply."}
    today = today or _today()
    try:
        return await _execute(args, turn, today)
    except NoData as e:
        turn.failed = "data"
        return {"status": "error", "error": str(e)}
    except ChartError as e:
        turn.failed = "call"
        return {"status": "error", "error": str(e)}
    except Exception as e:
        log.warning(f"draw_chart failed: {e}", exc_info=True)
        turn.failed = "render"
        return {"status": "error", "error": "the chart could not be drawn from that call. Try a plainer one."}


_BAR_ASKED_RE = re.compile(r"\b(dai|week|month)ly\b|\b(?:by|per|each|every)\s+(day|week|month)\b", re.I)


def _bar_asked(question: str) -> str:
    """The one bar size the asker's words name, or nothing."""
    got = {{"dai": "day"}.get(w, w) for m in _BAR_ASKED_RE.finditer(question or "") for w in [(m[1] or m[2]).lower()]}
    return got.pop() if len(got) == 1 else ""


def _sourced(spec: dict, prior: dict | None) -> dict:
    """The spec with typed-out series put back to what they are a copy of: a
    row of the earlier chart (its query), an index or a coin by its name (its
    ticker). Code fetches those, so a copy is no reason to refuse the call."""
    from discord_bot import price_stats
    rows = (((prior or {}).get("figures") or {}).get("series") or [])
    old = (((prior or {}).get("spec") or {}).get("data") or [])
    known = {}
    for d in old if len(old) == len(rows) else []:
        row = rows[old.index(d)]
        if (d.get("sql") or d.get("symbol")) and not row.get("points_shown"):
            known[tuple(p[1] for p in row.get("points") or [])] = d
    start = spec.get("start") or ((prior or {}).get("spec") or {}).get("start")
    data, swapped = [], False
    for d in spec.get("data") or []:
        if isinstance(d, dict) and d.get("values") and not d.get("sql") and not d.get("symbol"):
            vals, name = tuple(_number(v) for v in d["values"]), str(d.get("name") or "")
            sym = next((s for rx, s, _ in price_stats._NAME_RES if rx.search(name)), "")
            if len(vals) > 1 and vals in known:
                d, swapped = dict(known[vals]), True
            elif sym and start and is_market_history(name, spec.get("labels") or ["2026-01", "2026-02"]):
                d, swapped = {"symbol": sym}, True
        data.append(d)
    if not swapped:
        return spec
    spec = {**spec, "data": data, "start": start or ""}
    if not any(isinstance(d, dict) and d.get("values") for d in data):
        spec.pop("labels", None)
        for k in ("invented", "source"):
            spec.pop(k, None)
    return spec


async def _execute(args: dict, turn: Turn, today: date) -> dict:
    spec = merged(args, turn.spec or (turn.prior or {}).get("spec"), loose=turn.loose and not turn.spec)
    spec = _sourced(spec, turn.prior)
    asked_bar = _bar_asked(turn.question)
    if asked_bar and (not spec.get("by") or not any(isinstance(d, dict) and d.get("sql") for d in spec.get("data") or [])):
        spec["by"] = asked_bar                   # "since october, weekly" was drawn by the day
    if spec.get("invented") and spec.get("source"):
        # ten years of real prices from memory were marked invented to get past
        # the source check, and the reply gave them as fact
        if not turn.both:
            turn.both = True
            raise ChartError("`invented` and `source` do not go together. If this is a real thing whose real figures you "
                             "are recalling, send it without `invented` and the image calls it an estimate. If it is a "
                             "joke, send it without `source`")
        spec.pop("source")
    seen = turn.evidence() if callable(turn.evidence) else ""
    for own in turn.unproven:
        seen = seen.replace(own, "")
    if turn.prior:
        # figures made up for the last chart's joke are no source for this one
        seen = seen.replace(earlier_note(turn.prior, turn.loose), "")
        if (turn.prior.get("figures") or {}).get("source_seen") or not any(
                (turn.prior.get("spec") or {}).get(k) for k in ("invented", "source")):
            seen += "\n" + json.dumps(turn.prior.get("figures") or {}, default=str)
    key = _data_key(spec)
    fresh = key not in turn.cache
    if fresh:
        turn.cache[key] = await resolve(spec, seen, today, turn.chat_ok)
    res = turn.cache[key]
    figs = figures(res)
    if spec.get("source") and not spec.get("invented") and UNVERIFIED not in res["sources"]:
        figs["source_seen"] = True               # a reply that redraws these values may keep crediting it
    kind = pick_kind(spec, res)
    evidence = _quotable(res, figs) + "\n" + (turn.question or "")
    notes, wrong_note = _notes(spec, res, evidence)
    bad = ["a note"] if wrong_note else []
    what, prior = _what_key(spec), (turn.prior or {}).get("spec")
    blind = what not in turn.known and not (prior and what == _what_key(prior))
    turn.known.add(what)
    if blind and args.get("title") and any(not d.get("values") for d in spec["data"]):
        # written before anyone saw the data: "equities grind higher" went over a falling SPY
        spec.pop("title")
    title, sub = str(spec.get("title") or "").strip(), str(spec.get("subtitle") or "").strip()
    title, sub = _true_bars(title, res), _true_bars(sub, res)
    if not spec.get("invented"):
        for part in ("title", "subtitle"):
            text = title if part == "title" else sub
            wrong = _unsourced(text, evidence) if text else []
            if wrong:
                bad.insert(0, f"the {part}")
                title, sub = ("", sub) if part == "title" else (title, "")
    if spec.get("invented"):
        made = [str(d.get("name") or "") for d in spec["data"] if d.get("values")]
        say = INVENTED if len(made) == len(spec["data"]) else f"{' and '.join(made)}: invented for the bit"
        sub = f"{sub.rstrip('.')}. {say}" if sub and "invent" not in sub.lower() else sub or say
    corr = figs.get("correlation")
    stat = f"Top {cr.MAX_RANKED} of {len(res['labels'])}" if kind == "ranked" and len(res["labels"]) > cr.MAX_RANKED else ""
    if corr and (spec.get("correlate") or kind == "scatter"):
        unit = {"day": "days", "week": "weeks", "month": "months", "year": "years"}.get(res["by"], "points")
        stat = f"r = {corr['r']:.2f} across {corr['n']} {unit}"
    plain = plain_title(res, spec, figs)
    chart = cr.Chart(kind=kind, title=title or plain, subtitle=sub, labels=res["labels"],
                     series=res["series"], notes=notes, stat=stat, footer=footer(res, today),
                     trend=bool(spec.get("trend")), log=bool(spec.get("log")), candles=res["candles"],
                     every=not res["by"], short={res["keys"].index(k) for k in res["short"]})
    turn.png = await asyncio.to_thread(cr.render, chart)
    turn.chart, turn.plain, turn.honest = chart, plain, say if spec.get("invented") else ""
    turn.failed = ""
    turn.spec = {k: spec[k] for k in _CARRIED if spec.get(k) not in (None, "", [])}
    # the form asked for: "ranked" would sort the weekdays when the title comes
    turn.spec["kind"] = "bar" if kind == "ranked" and _kind(spec) != "ranked" else kind
    for part, text in (("title", title), ("subtitle", sub)):
        if not text:
            turn.spec.pop(part, None)            # it is not on the image
    turn.figures = figs
    out = {"status": "ok", "drawn": kind, "figures": figs, "sources": res["sources"]}
    said = reading(res, figs) if not spec.get("invented") else []
    turn.said = list(said)
    if UNVERIFIED in res["sources"]:
        said.append("nothing this turn read carries these values: call them a rough estimate in the reply and credit no publisher")
    if said:
        out["reading"] = said
    if bad:
        out["left_off"] = (" and ".join(bad) + " quoted a number the figures above do not carry, so it was left off. "
                           "Call again with only a corrected title, subtitle or notes")
    elif not title:
        out["next"] = ("Now call draw_chart once more with only `title` (the finding or the punchline, under 60 "
                       "characters), `subtitle` (what is measured, the dates, the sample) and at most two `notes`.")
    if spec.get("invented"):
        out["made_up"] = "every invented value is a joke: the reply plays it as one and gives none of them as a real figure"
    if "next" not in out and not bad:
        out["next"] = ("The chart is attached above your text. Write 1 to 3 sentences in the room's voice: the "
                       "finding, then the punchline. Quote only these figures. Do not describe the chart.")
    if UNVERIFIED in res["sources"]:
        turn.unproven.append(str(out))
    return out


# ---------------------------------------------------------------- the turn

DIRECTIVE = (
    "\n\n---\n\n"
    "[CHART REQUEST]\n"
    "Deliver a chart. Call `draw_chart`: name each series (ticker, SQL or values) and the system fetches, computes "
    "and draws it in the house style, so do not fetch prices first and do not plot in Python. Python is only for a "
    "form draw_chart lacks. Chart what the conversation is about: add no benchmark nobody mentioned. When the subject "
    "is a joke, chart the joke with a straight face: room counts if the room has them, else values with "
    "invented=true. If a real series does not exist, say so and chart the closest one that does. Read the returned "
    "figures, then set a title that states the finding or the punchline. The reply is 1 to 3 sentences with the "
    "punchline last. Never ask whether to make a chart and never apologize for one."
)


def earlier_note(prior: dict | None, loose: bool = False) -> str:
    """The chart a reply is about: what it plotted, and how to change it."""
    if not prior:
        return ""
    head = ("[LAST CHART IN THIS CHANNEL. Use it only if the message means it; otherwise pass your own `data`]"
            if loose else "[EARLIER CHART, the one this message is about]")
    spec = {k: v for k, v in (prior.get("spec") or {}).items() if k not in ("notes",)}
    return (head + "\n"
            f"draw_chart call: {json.dumps(spec, default=str)[:3000]}\n"
            f"figures it showed: {json.dumps(prior.get('figures') or {}, default=str)[:3500]}\n"
            "If the message asks for no change to the chart, answer it from these figures and draw nothing. "
            "To change its dates or its form, call draw_chart with only what changes: everything left out stays the "
            "same, so the count keeps the same words and the same filter. To put another series beside it, pass that "
            "series in `data` with add=true. Its figures are true only for the dates they carry.")


def stored(turn: Turn | None) -> dict | None:
    """What the answer's row keeps so a reply can change this chart."""
    if not turn or not turn.spec or not turn.png:
        return None
    figs = json.loads(json.dumps(turn.figures or {}, default=str))
    return {"spec": turn.spec, "figures": figs}


def kept(turn: Turn | None) -> dict | None:
    """The chart an answer's row carries: its own, or the one it replied to."""
    return stored(turn) or (turn.prior if turn and turn.prior and not turn.loose else None)


def shown_text(turn: Turn | None) -> str:
    """The words on the drawn chart."""
    if not turn or not turn.png or not turn.spec:
        return ""
    s = turn.spec
    return " / ".join(x for x in [str(s.get("title") or ""), str(s.get("subtitle") or ""),
                                  *[str(n.get("text") or "") for n in s.get("notes") or [] if isinstance(n, dict)],
                                  *[str(d.get("name") or "") for d in s.get("data") or [] if isinstance(d, dict)]] if x)


def _drawn(row: dict) -> str:
    """One series' figures for the log: every point of a short one, else its
    ends and extremes with their dates."""
    pt = lambda p: f"{p[0]} {p[1]:g}" if abs(p[1]) < 1e5 else f"{p[0]} {p[1]}"
    pts = [p for p in row["points"] if p[1] is not None]
    if len(pts) <= 12:
        text = ", ".join(pt(p) for p in pts)
    else:
        text = ", ".join(f"{k} {pt(row[k])}" for k in ("first", "last", "highest", "lowest") if row.get(k))
    if row.get("total") is not None:
        text += f", total {row['total']}"
    unit = f" ({row['unit']})" if row.get("unit") else ""
    thinned = f" kept, {row['points_shown']}" if row.get("points_shown") else ""
    return f"{row['name']}{unit}, {len(row['points'])} points{thinned}: {text}"


def log_line(turn: Turn | None) -> str:
    """One line for the ask log: what was drawn, its figures and the queries
    behind it, so the review can check the title and the answer against them."""
    if not turn or not turn.png:
        return ""
    f = turn.figures or {}
    r = f.get("correlation")
    parts = [f"{turn.chart.kind if turn.chart else turn.spec.get('kind')} \"{turn.spec.get('title') or turn.plain}\"",
             *[_drawn(s) for s in f.get("series") or []]]
    if r:
        parts.append(f"r = {r['r']} over {r['n']}")
    if f.get("intraday_high_low"):
        parts.append(f"intraday high and low {f['intraday_high_low']}")
    if turn.spec.get("invented"):
        parts.append("invented")
    parts.append(f"{turn.calls} call(s)")
    parts += [f"dropped {x}" for x in turn.dropped]
    parts += [f"query: {str(d['sql'])[:600]}" for d in turn.spec.get("data") or []
              if isinstance(d, dict) and d.get("sql")]
    return " ".join("; ".join(parts).split())


def caption(turn: Turn | None) -> str:
    """The reply when the chart was drawn and the model wrote nothing."""
    if not turn or not turn.png:
        return ""
    s = (turn.figures or {}).get("series") or []
    if not s:
        return ""
    u = s[0].get("unit") or ""
    if turn.figures.get("wicks"):                # the high and the low the image prints
        s = [{**s[0], "highest": [turn.figures["wicks"][0], turn.figures["intraday_high_low"][0]],
              "lowest": [turn.figures["wicks"][1], turn.figures["intraday_high_low"][1]]}]
    return (f"→ **{s[0]['name']}** peaked at **{cr.num(s[0]['highest'][1], u)}** ({s[0]['highest'][0]}), "
            f"low **{cr.num(s[0]['lowest'][1], u)}** ({s[0]['lowest'][0]}).")


async def force_call(client, model: str, contents: list, turn: Turn, types, safety_settings, **config):
    """The model answered a chart request without a chart: one call that can
    only be a draw_chart call. The response, or None."""
    if not turn.wanted or turn.png or turn.sandbox or turn.forced or turn.calls >= MAX_CALLS:
        return None
    turn.forced = True
    try:
        resp = await client.aio.models.generate_content(
            model=model,
            contents=list(contents) + [types.Content(role="user", parts=[types.Part.from_text(
                text="[CHART MISSING] The asker wants a chart and none was drawn. Call draw_chart now, from the data "
                     "above or by naming the series to fetch.")])],
            config=types.GenerateContentConfig(
                system_instruction=DIRECTIVE.strip("\n -"),
                tools=[build_tool()],
                tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(
                    mode="ANY", allowed_function_names=[TOOL])),
                safety_settings=safety_settings, **config))
        parts = resp.candidates[0].content.parts or []
        return resp if any(getattr(getattr(p, "function_call", None), "name", "") == TOOL for p in parts) else None
    except Exception as e:
        log.warning(f"/ask: forced chart call failed (non-fatal): {e!r}")
        return None


def build_tool():
    """The declaration of draw_chart."""
    from google.genai import types
    from discord_bot.tool_docs import TOOL_DOCS
    t, S = types.Type, types.Schema
    return types.Tool(function_declarations=[types.FunctionDeclaration(
        name=TOOL,
        description=TOOL_DOCS[TOOL],
        parameters=S(type=t.OBJECT, properties={
            "kind": S(type=t.STRING, enum=list(cr.KINDS), description=(
                "bar: amounts by month or by category. line: a series over time, or several compared. ranked: "
                "people or things in order. scatter: whether two series move together, one dot per period. "
                "candles: one ticker's price with volume.")),
            "data": S(type=t.ARRAY, description="One to four series. Leave out to keep the last chart's.", items=S(
                type=t.OBJECT, properties={
                    "name": S(type=t.STRING, description="What the reader sees, e.g. 'Messages saying bigger'."),
                    "symbol": S(type=t.STRING, description="Ticker or index (MU, ^GSPC, ^VIX, BTC-USD). Prices are fetched."),
                    "sql": S(type=t.STRING, description=(
                        "One SELECT over the query_data tables: the label first (a name, or strftime('%Y-%m', "
                        "posted_at) for months, date(posted_at) for days), then the number. Write :start and :end "
                        "for the dates, so the range can change later without touching the filter. Members: "
                        "GROUP BY author_id, label MAX(author_display).")),
                    "values": S(type=t.ARRAY, items=S(type=t.NUMBER), description=(
                        "One per entry of `labels`: figures another tool or a search returned, or invented ones.")),
                    "unit": S(type=t.STRING, enum=["count", "$", "%"]),
                    "show": S(type=t.STRING, enum=["level", "change"], description=(
                        "For a symbol: the price, or the % change since start. Several stocks default to change.")),
                })),
            "labels": S(type=t.ARRAY, items=S(type=t.STRING), description="Only with `values`."),
            "start": S(type=t.STRING, description="YYYY-MM-DD."),
            "end": S(type=t.STRING, description="YYYY-MM-DD, or today. A new chart runs through today without it; a change keeps the last chart's end."),
            "by": S(type=t.STRING, enum=["day", "week", "month", "year"]),
            "add": S(type=t.BOOLEAN, description="Put `data` beside the last chart's series."),
            "title": S(type=t.STRING, description="The finding or the punchline, under 60 characters, set once the figures are back. Figures only from this chart."),
            "subtitle": S(type=t.STRING, description="What is measured, the dates, the sample."),
            "notes": S(type=t.ARRAY, description="At most two short callouts on points worth it.", items=S(
                type=t.OBJECT, properties={"at": S(type=t.STRING, description="The point's label, or max, min or last."),
                                           "text": S(type=t.STRING, description="Under 30 characters.")})),
            "correlate": S(type=t.BOOLEAN, description="Print r and the sample size on a two-series chart."),
            "trend": S(type=t.BOOLEAN, description="A straight trend line."),
            "log": S(type=t.BOOLEAN, description="Log scale, for a line or candles."),
            "invented": S(type=t.BOOLEAN, description="The values are made up for a joke or a what-if. The image says so."),
            "source": S(type=t.STRING, description="Who published typed values, e.g. 'Fed SCF'."),
        }))])
