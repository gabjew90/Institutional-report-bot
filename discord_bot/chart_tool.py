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
_MAX_POINTS = 400           # drawn
_TOLD_POINTS = 60           # listed back to the model and stored for a reply
_CARRIED = ("data", "labels", "start", "end", "by", "kind", "invented", "trend", "log", "correlate",
            "source", "subtitle", "title", "notes")
_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
FAILED_LINE = "→ The chart face-planted on the way out. Say \"chart it\" and I'll take another swing."
INVENTED = "Numbers invented for the bit"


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
    cache: dict = field(default_factory=dict)
    sandbox: list = field(default_factory=list)  # an image the model's own Python drew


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


_YIELDS = {"^IRX": "3-month yield", "^FVX": "5-year yield", "^TNX": "10-year yield", "^TYX": "30-year yield"}


def _display(symbol: str) -> str:
    from discord_bot import price_stats
    return _YIELDS.get(symbol) or price_stats._DISPLAY.get(symbol) or ""


async def _price(symbol: str, start: str, end: str, by: str) -> dict:
    """{"key": {open, high, low, close, volume}} by period, and the last close
    before the window as the base."""
    from discord_bot.ask_tools import _index_alias
    from report import market_data
    symbol = _index_alias(symbol.strip().lstrip("$").upper())
    interval = {"day": "1d", "week": "1wk"}.get(by, "1mo")
    lead = {"day": 10, "week": 21}.get(by, 62)
    first = (date.fromisoformat(start) - timedelta(days=lead)).isoformat()
    # Yahoo leaves the end date out
    stop = (date.fromisoformat(end) + timedelta(days=1)).isoformat() if end else None
    # closes as printed: adjusted for splits, not for dividends
    bars = await asyncio.to_thread(market_data.fetch_price_history, symbol, first, stop, interval, False)
    if not bars:
        raise ChartError(f"no price history for {symbol} over that window. Say so, never fill it from memory")
    out, base = {}, None
    begin = period(start, by if by != "year" else "month")
    for b in bars:
        k = period(b["date"], by if by != "year" else "month")
        if k is None:
            continue
        if k < begin:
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
        raise ChartError(f"no price history for {symbol} over that window. Say so, never fill it from memory")
    return {"symbol": symbol, "bars": out, "base": base}


async def _query(sql: str, start: str, end: str) -> tuple[list, list]:
    """(labels, [(column, values)]) from a query whose first column is the
    label and whose other columns are numbers."""
    from discord_bot.ask_tools import _execute_query_data
    low = sql
    for word, val in (("start", start), ("end", end)):
        if re.search(rf":{word}\b", low):
            if not val:
                raise ChartError(f"the query uses :{word}, so give `{word}` as a date")
            low = re.sub(rf"(['\"]?):{word}\b\1", f"'{val}'", low)
    res = await _execute_query_data({"sql": low})
    if res.get("status") != "ok":
        raise ChartError(str(res.get("error") or "the query failed"))
    rows, cols = res.get("rows") or [], res.get("columns") or []
    if not rows:
        raise ChartError("the query returned no rows for that window")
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


def is_market_history(name: str, labels) -> bool:
    """A market series over dates: it is fetched, never made up or recalled."""
    dated = bool(guess_by(labels)) or sum(bool(re.match(
        r"^(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?(?:\s+['\d]+)?$|^(?:19|20)\d\d$",
        str(x).strip(), re.I)) for x in labels) >= max(2, len(labels) * 0.6)
    if not dated:
        return False
    if any(int(y) > _today().year for x in labels for y in re.findall(r"\b(20\d\d)\b", str(x))):
        return False                 # a projection, not history
    if _MARKET_WORD_RE.search(name or ""):
        return True
    from discord_bot import listed_symbols
    return any(listed_symbols.is_listed(t.lstrip("$")) for t in re.findall(r"\$[A-Za-z]{1,5}\b|\b[A-Z]{3,5}\b", name or "")
               if t.lstrip("$").upper() not in ("CEO", "IQ", "GDP", "CPI", "ROI"))


def _check_typed(name: str, labels, values, invented: bool, evidence: str, source: str = "") -> bool:
    """True when every value is in what the turn saw. False when the model
    names who published them and the turn cannot show it: the API often
    returns no trace of a search it ran, so the image says unchecked."""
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
        raise ChartError("these values are in nothing this turn has read: "
                         + ", ".join(f"{v:g}" for v in bad[:6])
                         + ". Look them up first (a data tool, `sql`, `symbol`, or Google with who published them as "
                         "`source`). If the chart is a joke "
                           "or a hypothetical, pass invented=true and the image says the numbers are made up")
    return True


_COUNTS_RE = re.compile(r"\b(?:count|sum|total)\s*\(", re.I)


async def resolve(spec: dict, evidence: str, today: date, chat_ok: bool = True) -> dict:
    """The spec with its data: {"labels", "keys", "by", "series", "candles",
    "sources", "partial"}. Raises ChartError."""
    data = [d for d in (spec.get("data") or []) if isinstance(d, dict)][:3]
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
    by = by if by in ("day", "week", "month", "year") else ""
    kind = spec.get("kind")
    found, sources = [], []      # found: (name, unit, scale, {key: value}, order)
    # the queries and typed values first: their buckets set the price bars'
    for d in data:
        name = str(d.get("name") or "").strip()
        if d.get("sql"):
            if not chat_ok and "chat_messages" in str(d["sql"]).lower():
                raise ChartError("the room's messages are not a source for this question")
            # a message is stored with its time in UTC: the last day counts whole
            through = end or (today + timedelta(days=1)).isoformat()
            labels, cols = await _query(str(d["sql"]), start, f"{through}T23:59:59")
            got = guess_by(labels) if by not in ("week", "year") or guess_by(labels) in ("", "day") else by
            if got and not by:
                by = got
            keys = [(period(x, by) if by and got else None) or str(x) for x in labels]
            fill = bool(_COUNTS_RE.search(str(d["sql"]))) and not re.search(r"\bavg\s*\(", str(d["sql"]), re.I)
            for col, vals in cols:
                rows: dict = {}
                for k, v in zip(keys, vals):
                    rows[k] = v if k not in rows or not fill else (rows[k] or 0) + (v or 0)
                found.append([name if name and len(cols) == 1 else str(col).replace("_", " "),
                              _unit(d), f"sql{'' if _unit(d) else len(data)}", rows, fill])
            low = str(d["sql"]).lower()
            sources.append("Room trade log" if "trade" in low else "Bank research notes" if "pdf_" in low
                           else "Room chat log")
        elif d.get("values"):
            labels = [str(x) for x in (spec.get("labels") or [])]
            vals = [_number(v) for v in d["values"]]
            if len(labels) != len(vals):
                raise ChartError(f"'{name}' has {len(vals)} values for {len(labels)} labels")
            src = str(spec.get("source") or "").strip()[:40]
            known = _check_typed(name, labels, vals, bool(spec.get("invented")), evidence, src)
            got = guess_by(labels)
            by = by or got
            keys = [(period(x, by) if got else None) or x for x in labels]
            found.append([name, _unit(d), "typed", dict(zip(keys, vals)), False])
            if not spec.get("invented"):
                sources.append((src or "Figures from this chat") + ("" if known else " (web search, unchecked)"))
        elif not d.get("symbol"):
            raise ChartError("each series needs one of symbol, sql or values")
    symbols = [d for d in data if d.get("symbol") and not d.get("sql") and not d.get("values")]
    candles: dict = {}
    if symbols:
        keys0 = sorted({k for f in found for k in f[3]})
        if keys0 and not by:
            raise ChartError("a price series can only join rows labelled by date (YYYY-MM or YYYY-MM-DD)")
        if not start:
            start = ((keys0[0] + "-01-01"[len(keys0[0]) - 4:])[:10] if keys0
                     else (today - timedelta(days=183)).isoformat())
        by = by or coarser(start, today)
        got = await asyncio.gather(*[_price(str(d["symbol"]), start, end, by) for d in symbols])
        many = len(symbols) > 1
        for d, g in zip(symbols, got):
            change = str(d.get("show") or ("change" if many and kind != "scatter" else "level")).lower().startswith("change")
            closes = {k: b["close"] for k, b in g["bars"].items()}
            base = g["base"] or next(iter(closes.values()))
            rows = {k: round((v / base - 1) * 100, 2) for k, v in closes.items()} if change else closes
            unit = "%" if change or g["symbol"] in _YIELDS else ("" if g["symbol"].startswith("^") else "$")
            nm = str(d.get("name") or "").strip() or _display(g["symbol"]) or g["symbol"].lstrip("^")
            if keys0:                                 # only the periods both have
                # (a count's empty month is a zero, so there the stretch decides)
                whole = any(f[4] for f in found)
                rows = {k: v for k, v in rows.items() if (keys0[0] <= k <= keys0[-1] if whole else k in keys0)}
                if not rows:
                    raise ChartError(f"{g['symbol']} has no bar in the periods of the other series")
            found.append([nm, unit, "change" if change else g["symbol"], rows, False])
            if not many and not found[:-1]:
                candles = g["bars"]
            sources.append("Yahoo Finance")
    # the order the model gave
    if symbols and len(symbols) < len(data):
        rank = {id(d): i for i, d in enumerate(data)}
        lead = [d for d in data if d not in symbols] + symbols
        if len(lead) == len(found):
            found = [f for _, f in sorted(zip([rank[id(d)] for d in lead], found), key=lambda t: t[0])]
    found = found[:3]
    if by:
        keys = sorted({k for f in found for k in f[3]})
        # a day or a month with no rows is a zero for a count, a gap otherwise
        if any(f[4] for f in found) and by != "day" or (by == "day" and any(f[4] for f in found) and not symbols):
            k, full = keys[0], []
            while k <= keys[-1] and len(full) <= _MAX_POINTS:
                full.append(k)
                k = next_period(k, by)
            keys = full if keys[-1] in full else keys
    else:
        keys = list(dict.fromkeys(k for f in found for k in f[3]))
    keys = keys[-_MAX_POINTS:]
    years = by != "year" and bool(by) and len({k[:4] for k in keys}) > 1
    series = [cr.Series(n, [rows.get(k, 0 if fill else None) for k in keys], u, sc)
              for n, u, sc, rows, fill in found]
    if kind == "ranked" and len(series) == 1:
        order = sorted((i for i, v in enumerate(series[0].values) if v is not None),
                       key=lambda i: -series[0].values[i])
        keys = [keys[i] for i in order]
        series[0].values = [series[0].values[i] for i in order]
    partial = ""
    if by in ("month", "week", "year") and not end and keys and period(today.isoformat(), by) == keys[-1]:
        partial = keys[-1]
    return {"labels": [shown(k, by, years) if by else k for k in keys], "keys": keys, "by": by, "series": series,
            "candles": [candles[k] for k in keys if k in candles] if kind == "candles" else [],
            "sources": list(dict.fromkeys(sources)), "partial": partial}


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
    for s in res["series"]:
        pts = [(i, v) for i, v in enumerate(s.values) if v is not None]
        if not pts:
            continue
        hi, lo = max(pts, key=lambda t: t[1]), min(pts, key=lambda t: t[1])
        row = {"name": s.name, "unit": s.unit, "highest": [labels[hi[0]], hi[1]], "lowest": [labels[lo[0]], lo[1]],
               "average": round(sum(v for _, v in pts) / len(pts), 2)}
        if s.scale.startswith("sql") and all(float(v).is_integer() for _, v in pts):
            row["total"] = sum(int(v) for _, v in pts)
            top = hi[1] / row["total"] * 100 if row["total"] else 0
            row["highest_share_pct"] = round(top, 1)
        if res["by"]:
            row["first"], row["last"] = [labels[pts[0][0]], pts[0][1]], [labels[pts[-1][0]], pts[-1][1]]
            if s.unit != "%":
                pc = lambda a, b: round((b / a - 1) * 100, 1) if a else None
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
        r = pearson(res["series"][0].values, res["series"][1].values)
        if r:
            out["correlation"] = {"r": round(r[0], 2), "n": r[1]}
    if res["candles"]:
        hi, lo = max(b["high"] for b in res["candles"]), min(b["low"] for b in res["candles"])
        out["intraday_high_low"] = [round(hi, 2), round(lo, 2)]
    if res["partial"]:
        out["last_period"] = f"{labels[-1]} is not over: it runs through today"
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


def plain_title(res: dict, spec: dict) -> str:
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
        args["data"] = (list(out["data"]) + [d for d in args["data"] if d not in out["data"]])[:3]
    if any(k in args and args[k] != base.get(k) for k in ("data", "labels", "start", "end", "by")):
        for k in ("title", "subtitle", "notes"):
            out.pop(k, None)
    if "data" in args and not add:
        # a new subject keeps the dates and drops what described the old one
        for k in ("invented", "source", "kind", "labels", "correlate") + (("start", "end", "by") if loose else ()):
            out.pop(k, None)
    out.update(args)
    return out


def _data_key(spec: dict) -> str:
    return json.dumps({k: spec.get(k) for k in ("data", "labels", "start", "end", "by", "invented")}
                      | {"k": spec.get("kind") in ("ranked", "candles") and spec.get("kind")},
                      sort_keys=True, default=str)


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


def pick_kind(spec: dict, res: dict) -> str:
    """The form asked for when the data can take it."""
    kind = str(spec.get("kind") or "").lower().strip()
    kind = {"bars": "bar", "column": "bar", "columns": "bar", "candle": "candles", "candlestick": "candles",
            "candlesticks": "candles", "ranking": "ranked", "leaderboard": "ranked", "lines": "line"}.get(kind, kind)
    n = len(res["labels"])
    if kind == "scatter" and len(res["series"]) != 2 or kind == "ranked" and len(res["series"]) != 1 \
            or kind == "candles" and not res["candles"] or kind not in cr.KINDS:
        kind = "line" if res["by"] and n > 16 else "bar"
    if kind == "line" and n == 1:
        kind = "bar"
    if kind == "bar" and (n > 45 or n * len(res["series"]) > 60):
        kind = "line" if res["by"] else "ranked" if len(res["series"]) == 1 else "bar"
    return kind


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
    except ChartError as e:
        turn.failed = "data"
        return {"status": "error", "error": str(e)}
    except Exception as e:
        log.warning(f"draw_chart failed: {e}", exc_info=True)
        turn.failed = "render"
        return {"status": "error", "error": "the chart could not be drawn from that call. Try a plainer one."}


async def _execute(args: dict, turn: Turn, today: date) -> dict:
    spec = merged(args, turn.spec or (turn.prior or {}).get("spec"), loose=turn.loose and not turn.spec)
    seen = turn.evidence() if callable(turn.evidence) else ""
    key = _data_key(spec)
    fresh = key not in turn.cache
    if fresh:
        turn.cache[key] = await resolve(spec, seen, today, turn.chat_ok)
    res = turn.cache[key]
    figs = figures(res)
    kind = pick_kind(spec, res)
    evidence = _quotable(res, figs) + "\n" + (turn.question or "")
    notes, bad = _notes(spec, res, evidence)
    title, sub = str(spec.get("title") or "").strip(), str(spec.get("subtitle") or "").strip()
    if not spec.get("invented"):
        for part in ("title", "subtitle"):
            text = title if part == "title" else sub
            wrong = _unsourced(text, evidence) if text else []
            if wrong:
                bad += wrong
                title, sub = ("", sub) if part == "title" else (title, "")
    if spec.get("invented"):
        made = [str(d.get("name") or "") for d in spec["data"] if d.get("values")]
        say = INVENTED if len(made) == len(spec["data"]) else f"{' and '.join(made)}: invented for the bit"
        sub = f"{sub.rstrip('.')}. {say}" if sub and "invent" not in sub.lower() else sub or say
    corr = figs.get("correlation")
    stat = ""
    if corr and (spec.get("correlate") or kind == "scatter"):
        unit = {"day": "days", "week": "weeks", "month": "months", "year": "years"}.get(res["by"], "points")
        stat = f"r = {corr['r']:.2f} across {corr['n']} {unit}"
    chart = cr.Chart(kind=kind, title=title or plain_title(res, spec), subtitle=sub, labels=res["labels"],
                     series=res["series"], notes=notes, stat=stat, footer=footer(res, today),
                     trend=bool(spec.get("trend")), log=bool(spec.get("log")), candles=res["candles"])
    turn.png = await asyncio.to_thread(cr.render, chart)
    turn.failed = ""
    turn.spec = {k: spec[k] for k in _CARRIED if spec.get(k) not in (None, "", [])}
    turn.spec["kind"] = kind
    turn.figures = figs
    out = {"status": "ok", "drawn": kind, "figures": figs, "sources": res["sources"]}
    if bad:
        out["left_off"] = ("the title, subtitle or note quoted " + ", ".join(dict.fromkeys(bad))[:120]
                           + ", which the figures do not carry. Call again with only a corrected title, subtitle or notes")
    elif title and fresh and args.get("title"):
        out["next"] = ("The chart is attached above your text. Its title was written before these figures came back: "
                       "if they say something else or something better, call draw_chart once more with only `title`, "
                       "`subtitle` or `notes`. Then write 1 to 3 sentences in the room's voice: the finding, then the "
                       "punchline. Quote only these figures. Do not describe the chart.")
    elif not title:
        out["next"] = ("Now call draw_chart once more with only `title` (the finding or the punchline, under 60 "
                       "characters), `subtitle` (what is measured, the dates, the sample) and at most two `notes`.")
    if "next" not in out and not bad:
        out["next"] = ("The chart is attached above your text. Write 1 to 3 sentences in the room's voice: the "
                       "finding, then the punchline. Quote only these figures. Do not describe the chart.")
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


def log_line(turn: Turn | None) -> str:
    """One line for the ask log: what was drawn, for the review."""
    if not turn or not turn.png:
        return ""
    f = turn.figures or {}
    names = "; ".join(f"{s['name']} ({len(s['points'])} points)" for s in f.get("series") or [])
    r = f.get("correlation")
    return (f"{turn.spec.get('kind')} \"{turn.spec.get('title') or 'plain title'}\": {names}"
            + (f"; r = {r['r']} over {r['n']}" if r else "")
            + ("; invented" if turn.spec.get("invented") else "") + f"; {turn.calls} call(s)")


def caption(turn: Turn | None) -> str:
    """The reply when the chart was drawn and the model wrote nothing."""
    if not turn or not turn.png:
        return ""
    s = (turn.figures or {}).get("series") or []
    if not s:
        return ""
    u = s[0].get("unit") or ""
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
            "data": S(type=t.ARRAY, description="One to three series. Leave out to keep the last chart's.", items=S(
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
                        "For a symbol: the price, or the % change since start. Several symbols default to change.")),
                })),
            "labels": S(type=t.ARRAY, items=S(type=t.STRING), description="Only with `values`."),
            "start": S(type=t.STRING, description="YYYY-MM-DD."),
            "end": S(type=t.STRING, description="YYYY-MM-DD, leave out for today."),
            "by": S(type=t.STRING, enum=["day", "week", "month", "year"]),
            "add": S(type=t.BOOLEAN, description="Put `data` beside the last chart's series."),
            "title": S(type=t.STRING, description="The finding or the punchline, under 60 characters. Figures only from this chart."),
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
