"""The answer body for a price or company-data question, written in code (2026-11-05).

Audit run 8 (2026-11-05) found the price shape stating figures the turn's
data held, under the wrong label: "Total cash and equivalents $8.3B" for
Qualcomm, where $8.3B is Yahoo's totalCash (cash, equivalents and
marketable securities; cash alone was $4.53B). The model wrote the label,
and no check can tell a right number under a wrong name from a right one.

So, as for the earnings date (discord_bot/earnings_block.py), the lines
are rendered here and the model writes only the opening:

1. one line per quote, in the session's own terms (live, after hours,
   pre-market, last close, or 24 hours for a coin);
2. for one stock, the company-data lines the question asks for (market
   cap, shares and short interest, cash and debt with cash flow,
   valuation), taken from the snapshot's own labelled lines, or a market
   cap and 52-week line when it asks for none. A field the feed has
   nothing of gets a line saying so (`field_lines`, 2026-11-20), and a
   market cap "at 2 cents a share" is that price times the share count.

A quote that failed, a volume question, or a second ask in the question
gets no block: the model's answer covers what these lines cannot.
"""
from __future__ import annotations

import re

_CRYPTO_SOURCES = ("binance", "coingecko")
# Yahoo's caret symbols under the names the room uses
_INDEX_NAMES = {"^GSPC": "SPX", "^NDX": "NDX", "^VIX": "VIX", "^DJI": "Dow", "^RUT": "Russell 2000",
                "^IXIC": "Nasdaq Composite", "^TNX": "10-year Treasury yield",
                "^FVX": "5-year Treasury yield", "^TYX": "30-year Treasury yield",
                "^IRX": "3-month Treasury yield"}

# question words -> the snapshot render() line that answers them
_FIELDS = (
    (re.compile(r"\bmarket\s+cap|\bmcap\b|\bmkt\s+cap", re.I), "market cap"),
    (re.compile(r"\bshares\s+outstanding|\bshare\s+count|\bfloat\b|\bshort\s+interest|\bhow\s+many\s+shares",
                re.I), "shares"),
    (re.compile(r"\bcash\b|\bdebts?\b|\bfcf\b|\bcapex\b|\bcapital\s+(?:spending|expenditures?)|\bbalance\s+sheet",
                re.I), "balance sheet"),
    (re.compile(r"\bprice\s+targets?\b|\btarget\s+price\b|\banalysts?\s+targets?\b", re.I),
     "analyst price targets"),
)
_TARGET_RE = _FIELDS[-1][0]
MAX_DESK_TARGETS = 3


def asks_target(question: str) -> bool:
    return bool(_TARGET_RE.search(question or ""))


def desk_target_lines(notes: list[dict] | None) -> list[str]:
    """The banks' own targets from the research notes, one posted line a
    bank, in the notes' order (discord_bot/desk_line.py decides what a note
    may be credited with). [] when no note carries a target."""
    from discord_bot import desk_line
    out, seen = [], set()
    for note in notes or []:
        f = desk_line.fields(note)
        if not f.get("target") or f.get("holder") in seen:
            continue
        ln = desk_line.line(note)
        if ln:
            seen.add(f.get("holder"))
            out.append(ln)
        if len(out) >= MAX_DESK_TARGETS:
            break
    return out
_FUNDAMENTALS_RE = re.compile(r"\bfundamentals?\b", re.I)
_FORWARD_PE_RE = re.compile(r"\bforward\s+(?:p\s*/\s*e|pe|earnings\s+multiple)\b|\bfwd\s+p\s*/?\s*e\b", re.I)


def _d(price: float) -> str:
    """Dollars. A sub-dollar price keeps its fractions of a cent."""
    from report.ticker_snapshot import price_text
    return price_text(float(price))


def quote_line(q: dict, session: str = "", with_symbol: bool = True) -> str:
    """One quote as a line, '' when it carries no price. On the day of a
    stock split the line says the last close is restated for it."""
    line = _quote_line(q, session, with_symbol)
    if line and q.get("split_adjusted"):
        line += f" The last close is restated for the {q['split_adjusted']}."
    return line


def _quote_line(q: dict, session: str = "", with_symbol: bool = True) -> str:
    if q.get("price") is None:
        return ""
    p, chg = float(q["price"]), q.get("change_pct")
    sym = str(q.get("symbol") or "")
    who = f"**{_INDEX_NAMES.get(sym, sym)}** " if with_symbol else ""
    fresh = q.get("data_freshness") or ""
    if q.get("yield_pct") is not None:
        bps = q.get("change_bps")
        return f"→ {who}at **{float(q['yield_pct']):.2f}%**" + (f", {bps:+.1f} bps" if bps is not None else "") + "."
    if sym.startswith("^"):
        # An index level is points, not dollars. The cash index does not
        # trade outside the session: after the close, before the open and
        # at a weekend its last print is the close, not "today". The VIX is
        # computed overnight: a print from after the session is the level
        # now, and its move is from the last close (ask_tools.mark_live_index).
        if fresh == "live_outside_session":
            return (f"→ {who}at **{p:,.2f}** now"
                    + (f", {chg:+.1f}% from the last close" if chg is not None else "") + ".")
        if session == "AFTER-HOURS":
            lead = f"{who}closed" if who else "Closed"
            return f"→ {lead} at **{p:,.2f}**" + (f", {chg:+.1f}% on the day" if chg is not None else "") + "."
        if session in ("PRE-MARKET", "WEEKEND-CLOSED"):
            lead = f"{who}last close" if who else "Last close"
            return f"→ {lead} **{p:,.2f}**" + (f" ({chg:+.1f}% that session)" if chg is not None else "") + "."
        return f"→ {who}at **{p:,.2f}**" + (f", {chg:+.1f}% today" if chg is not None else "") + "."
    if q.get("source") in _CRYPTO_SOURCES:
        return f"→ {who}**{_d(p)}**" + (f", {chg:+.1f}% over 24 hours" if chg is not None else "") + "."
    if fresh == "live_extended_hours":
        if session == "PRE-MARKET":
            return (f"→ {who}**{_d(p)}** pre-market"
                    + (f", {chg:+.1f}% from the last close" if chg is not None else "") + ".")
        close, ext = q.get("regular_session_close"), q.get("extended_hours_change_pct")
        if close is not None:
            day = f" ({chg:+.1f}% on the day)" if chg is not None else ""
            ah = f", {ext:+.1f}%" if ext is not None else ""
            lead = f"{who}closed" if who else "Closed"
            return f"→ {lead} at **{_d(float(close))}**{day}, **{_d(p)}** after hours{ah}."
    if fresh == "last_trade" and q.get("last_trade_date"):
        # no trade in the latest session: the day the price is from is named
        # (2026-11-29 audit run 14 A6)
        from datetime import date as _date
        day = _date.fromisoformat(q["last_trade_date"])
        old = q.get("change_on_last_trade_day_pct")
        lead = f"{who}last traded" if who else "Last traded"
        return (f"→ {lead} **{day:%a %b} {day.day}** at **{_d(p)}**"
                + (f" ({old:+.1f}% that day)" if old is not None else "") + ", with no trade since.")
    if fresh in ("regular_session_close", "last_print"):
        lead = f"{who}last close" if who else "Last close"
        return f"→ {lead} **{_d(p)}**" + (f" ({chg:+.1f}% that session)" if chg is not None else "") + "."
    lead = f"{who}at" if who else "Trading at"
    return f"→ {lead} **{_d(p)}**" + (f", {chg:+.1f}% today" if chg is not None else "") + "."


def _snapshot_lines(snapshot: dict) -> dict:
    """The snapshot's labelled render() lines, keyed by label."""
    from report.ticker_snapshot import render
    out = {}
    for ln in render(snapshot).split("\n"):
        label, sep, rest = ln.partition(": ")
        if sep:
            out[re.sub(r"\s*\(.*\)$", "", label).strip()] = rest.strip()
    return out


def _as_line(label: str, rest: str) -> str:
    return f"→ **{label[:1].upper() + label[1:]}:** {rest}" + ("" if rest.endswith(".") else ".")


# What the feed has nothing of, said in the answer (2026-11-20, audit run
# 13 A7). Until then an asked field the snapshot lacked meant no posted
# lines at all, and the model filled the gap: a market cap from the float.
_MISSING = {
    "shares": "Yahoo lists no share count, float or short interest for {sym}",
    "balance sheet": "Yahoo lists no cash, debt or cash flow for {sym}",
    "valuation": "Yahoo lists no valuation figures for {sym}",
    "analyst price targets": "Yahoo lists no analyst price target for {sym}",
}
# "at 2 cents a share", "at $5 per share": a price the asker states
_AT_PRICE_RE = re.compile(
    r"\bat\s+\$?(\d+(?:\.\d+)?)\s*(cents?|¢|dollars?|bucks)?\s*(?:a|per|/)\s*share\b", re.I)


def stated_price(question: str) -> float | None:
    m = _AT_PRICE_RE.search(question or "")
    if not m:
        return None
    v = float(m.group(1))
    return v / 100 if (m.group(2) or "").lower().startswith(("cent", "¢")) else v


def field_lines(snap: dict, asked: list[str], question: str = "") -> list[str]:
    """One line per company-data field asked for: the snapshot's own line,
    or a line saying the feed has none. A market cap at a price the asker
    stated is that price times the share count."""
    from report.ticker_snapshot import market_cap_text, price_text
    have = _snapshot_lines(snap)
    sym = snap.get("symbol") or "it"
    at = stated_price(question)
    out = []
    for a in asked:
        if a == "valuation" and _FORWARD_PE_RE.search(question or "") and snap.get("valuation"):
            # the forward multiples asked for, not all five
            from report.ticker_snapshot import render_valuation
            fwd = {k: v for k, v in snap["valuation"].items() if k in ("pe_this_fiscal_year", "pe_next_fiscal_year")}
            line = render_valuation(fwd) if fwd else None
            if line:
                out.append(_as_line("forward P/E", line.split(": ", 1)[1]))
                continue
        if a == "market cap" and at:
            out.append(_as_line(f"market cap at {price_text(at)} a share",
                                market_cap_text(snap, at_price=at)))
        elif a in have:
            out.append(_as_line(a, have[a]))
        elif a in _MISSING:
            out.append(_as_line(a, _MISSING[a].format(sym=sym)))
    return out


def several_lines(quotes: list[dict], session: str, snapshots: dict, asked: list[str],
                  question: str = "") -> list[str]:
    """A field asked of several stocks ("forward P/E of SPCX vs TSLA"):
    each stock's quote, then its own line for every field asked. [] when a
    quoted stock has no snapshot, so no stock is silently left out."""
    out = []
    for x in quotes:
        sym = str(x.get("symbol") or "").upper()
        snap = snapshots.get(sym)
        if not snap or snap.get("status") != "ok":
            return []
        out.append(quote_line(x, session))
        for ln in field_lines(snap, asked, question):
            # "→ **Valuation:** ..." names its stock when there are several
            out.append(named(ln, sym))
    return out


def named(line: str, sym: str) -> str:
    """"→ **Valuation:** ..." as "→ **CAVA valuation:** ...": a company line
    that says whose figures it carries."""
    return line.replace("→ **", f"→ **{sym} ", 1).replace(
        f"**{sym} " + line[4:5], f"**{sym} " + line[4:5].lower(), 1)


def profile_lines(price: dict, snapshots: dict) -> list[str]:
    """What each of several companies does, from the feed: one line a
    company. [] when a quoted company has no description."""
    out = []
    for x in (price or {}).get("quotes") or []:
        sym = str(x.get("symbol") or "").upper()
        snap = snapshots.get(sym) or {}
        if snap.get("status") != "ok" or not snap.get("business"):
            return []
        what = " / ".join(v for v in (snap.get("sector"), snap.get("industry")) if v)
        name = snap.get("name") or sym
        out.append(f"→ **{sym}** · {name}" + (f" ({what})" if what else "") + f": {_what_it_does(snap['business'])}")
    return out if len(out) > 1 else []


# Yahoo's description closes its first sentence with the list of regions the
# company sells in ("... in the United States, Taiwan, Mainland China, other
# Asia Pacific countries, Japan, Europe, and internationally.").
_REGIONS_RE = re.compile(
    r"\s+(?:in|across|throughout)\s+(?:the\s+)?(?:United\s+States|U\.S\.|Americas|North\s+America)\b[^.]*\."
    r"|\s+(?:worldwide|internationally|globally)\.", re.I)


def _what_it_does(business: str) -> str:
    """The first sentence of the company's description, without its list
    of regions."""
    first = re.split(r"(?<=[a-z0-9)])\.\s+(?=[A-Z])", (business or "").strip(), maxsplit=1)[0]
    if not first.endswith("."):
        first += "."
    return _REGIONS_RE.sub(".", first, count=1)


def block_lines(price: dict, snapshot: dict | None = None, question: str = "",
                snapshots: dict | None = None, notes: list[dict] | None = None) -> list[str]:
    """The lines for a price or company-data question, [] when the model
    should answer it instead. `snapshots`: every stock's snapshot by symbol,
    when the route fetched more than one. `notes`: the stock's research
    notes, when the question asks for a price target."""
    from discord_bot.earnings_block import _SECOND_ASK_RE
    q = question or ""
    if _SECOND_ASK_RE.search(q):
        return []
    quotes = (price or {}).get("quotes") or []
    if not quotes or any(x.get("price") is None for x in quotes) or any("volume" in x for x in quotes):
        return []
    session = str(price.get("session") or "")
    lines = [quote_line(x, session) for x in quotes]
    if any(not ln for ln in lines):
        return []
    from discord_bot.ask_router import _VALUATION
    asked = [label for rx, label in _FIELDS if rx.search(q)]
    if re.search(_VALUATION, q, re.I):
        asked.append("valuation")
    if _FUNDAMENTALS_RE.search(q):
        asked = ["market cap", "shares", "balance sheet", "valuation"]
    snap = snapshot if (snapshot or {}).get("status") == "ok" else None
    if len(quotes) > 1 and asked and snapshots:
        return several_lines(quotes, session, snapshots, asked, q)
    if len(quotes) != 1 or not snap:
        # with no snapshot for each stock the comparison is the model's
        return [] if asked else lines
    if asked:
        out = lines + field_lines(snap, asked, q)
        if "analyst price targets" in asked:
            # the desks' own targets from the research notes, after Yahoo's
            out += desk_target_lines(notes)
        return out
    # a plain price question: where it sits, beside what it is worth
    have = _snapshot_lines(snap)
    ctx = []
    if snap.get("market_cap"):
        ctx.append(f"market cap {have.get('market cap', '')}".strip())
    hi, live = snap.get("week52_high"), quotes[0].get("price")
    if hi and live is not None and float(live) <= hi:
        # from the live quote above, not the snapshot's cached price
        ctx.append(f"{(hi - float(live)) / hi * 100:.1f}% below its 52-week high of ${hi:,.2f}")
    if ctx:
        lines.append("→ " + (", ".join(ctx))[:1].upper() + (", ".join(ctx))[1:] + ".")
    return lines
