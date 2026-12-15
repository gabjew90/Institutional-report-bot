"""One code-built body for a turn about one stock (2026-11-13, owner: option 1).

Until now a single-stock answer was built one of four ways, chosen by the
route: a model opening above code lines (the date lookup), code lines above
model arrows (a print, on four shapes), a model-worded outline (the same
four shapes with no print), or nothing at all ("did AMAT beat", a reply to
an earlier answer). Each gap was a place where the model reworded figures a
feed carries, and each bad rewording got a check: the print guard, the
implied-move guard, the outline's PRICE, RESULT, UPCOMING, OPTIONS and
POSITIONING slots.

Here the lines the feeds carry are rendered for every such turn, chosen by
the stock's state and by what was asked, and posted as written. The model
writes arrows only for what no feed carries: the business line, the news,
an analyst's action, a desk's reason (stock_outline.build_outline). A desk's
rating and price target are fields of its note and are a posted line as well
(discord_bot/desk_line.py, 2026-11-17).

State, from the snapshot's report dates:

- print:   a report in the last three days with its EPS (ask_router.fresh_print).
           Lines: EPS against its estimate and a year earlier, revenue when a
           feed has it, the guidance clauses of the news lines.
- pending: the report's scheduled time has passed and no feed carries the
           result. Lines: when it was due and its consensus (pending_lines).
           Whether it is out is not known here: the model writes a result
           only from a news line that carries one.
- last:    an older report, when a date or reply question asks how it went.
- none:    the next report with its consensus.

What was asked decides the order and the extras: a date or result question
leads with the report and ends with the price, any other leads with the
price. An options question gets the straddle's move. Company data (market
cap, shares and short interest, balance sheet, valuation) is posted only
when the asker's words ask for it (owner, 2026-11-13: positioning only
when asked). A reply to an earlier answer is a narrow question, so it gets
the result lines after a print and otherwise only what its words ask for.

Not here: funds, indices and coins, several stocks in one question, the
price shape (price_block renders it whole) and price history.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

SHAPES = frozenset({"ticker_opinion", "options_chain", "news_event", "company_profile",
                    "earnings_date", "follow_up"})

# A reply asking when the company reports, and one asking how a report
# went. Stricter than the router's own patterns: a reply is routed here by
# what it points back at, so "when will it recover" and "what did you
# mean" must not be read as questions about the report.
_REPLY_DATE_RE = re.compile(
    r"\b(?:when|what\s+(?:time|day|date))\b.{0,40}\b(?:report\w*|earnings|print\w*)\b"
    r"|\bearnings\s+date\b|\bnext\s+(?:earnings|report|print)\b", re.I)
# A date question that asks when, as against how the report went. After a
# print only this one gets the next report's date: "did AMAT beat" the day
# after the report was answered with the February date and its consensus
# under the result (2026-11-13 harness).
_WHEN_RE = re.compile(r"\b(?:when|what\s+(?:time|day|date))\b|\bnext\s+(?:earnings|report|print|quarter)\b", re.I)
_REPLY_FIGURES_RE = re.compile(
    r"\b(?:beat|beats|miss|missed|results?|earnings|eps|revenue|numbers|print(?:ed)?|last\s+quarter)\b", re.I)
_REPLY_GUIDANCE_RE = re.compile(r"\b(?:guid\w*|outlook)\b", re.I)
_REPLY_RESULT_RE = re.compile(_REPLY_FIGURES_RE.pattern + "|" + _REPLY_GUIDANCE_RE.pattern, re.I)


def _ok(result) -> dict | None:
    return result if isinstance(result, dict) and result.get("status") == "ok" else None


def _news_lines(news: dict | None) -> list[str]:
    return [ln for ln in ((_ok(news) or {}).get("digest") or "").splitlines() if ln.strip()]


def price_line(price: dict | None, snapshot: dict | None, symbol: str,
               named: bool = True) -> tuple[str, float | None]:
    """(the quote as a line, the quoted price). The live quote when the
    route fetched one, else the snapshot's price with no move beside it
    (the options shape does not prefetch prices). `named` False is the
    line after others that already name the stock."""
    from discord_bot.price_block import quote_line
    p = _ok(price) or {}
    quotes = [q for q in p.get("quotes") or [] if q.get("price") is not None]
    q = next((q for q in quotes if str(q.get("symbol") or "").upper() == symbol), None)
    if q is None and len(quotes) == 1:
        q = {**quotes[0], "symbol": symbol}     # the feed's own spelling of the symbol
    if q is not None:
        return quote_line(q, str(p.get("session") or ""), with_symbol=named), float(q["price"])
    snap_price = (snapshot or {}).get("price")
    if snap_price is not None:
        who = f"**{symbol}** at" if named else "Trading at"
        return f"→ {who} **${float(snap_price):,.2f}**.", float(snap_price)
    return "", None


def options_line(chain: dict | None) -> str:
    """The straddle's move as one line, '' when the chain priced none and
    said nothing about its quotes."""
    c = _ok(chain)
    if not c:
        return ""
    s = c.get("summary") or {}
    note = c.get("quotes_note") or ""
    if s.get("implied_move_pct") is None:
        return "→ Options are not quoting right now, so there is no implied move to read." if note else ""
    dollars = f" (**${s['implied_move_dollars']:,.2f}**)" if s.get("implied_move_dollars") else ""
    try:
        d = date.fromisoformat(str(s.get("expiration_iso"))[:10])
        by = f" by the {d:%b} {d.day} expiration"
    except ValueError:
        by = ""
    stale = ""
    if not s.get("live_quotes", True) or "last live" in note:
        stale = f", on the last live quotes ({c.get('as_of')})"
    return (f"→ Options are pricing a move of about **{s['implied_move_pct']:.1f}%**{dollars} "
            f"either way{by}, from the at-the-money straddle{stale}.")


def upcoming_lines(symbol: str, edate: dict | None, snapshot: dict | None,
                   today: date | None = None) -> list[str]:
    """The next report, its consensus and the last report, each a line.
    From the earnings feed when the route fetched it (earnings_block: the
    date as the feed words it, the consensus from one source), else from
    the snapshot's own next report."""
    from discord_bot import earnings_block as eb
    if _ok(edate):
        try:
            return eb.block_lines(edate, snapshot)
        except Exception:
            return []
    growth = (snapshot or {}).get("growth") or {}
    nr = growth.get("next_report") or {}
    try:
        d = date.fromisoformat(str(nr.get("date"))[:10])
    except ValueError:
        return []
    today = today or datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York")).date()
    if d < today:
        return []
    session = f", {nr['session']}" if nr.get("session") else ""
    lines = [f"→ **{symbol}** reports {d:%a} {d:%b} {d.day}{session}."]
    c = eb.consensus({"date": nr.get("date")}, growth)
    parts = []
    if c["eps"] is not None:
        parts.append("EPS " + eb._with_growth(eb._eps(float(c["eps"])), c["eps_growth_pct"]))
    if c["revenue"] is not None:
        parts.append("revenue " + eb._with_growth(eb._money(float(c["revenue"])), c["revenue_growth_pct"]))
    if parts:
        lines.append("→ Consensus: " + " on ".join(parts) + ".")
    return lines


def pending_lines(symbol: str, fresh: dict, snapshot: dict | None,
                  today: date | None = None, in_news: bool = False) -> list[str]:
    """A report whose scheduled time has passed and whose result no feed
    carries yet: when it was due and the consensus it is set against.

    Until 2026-11-19 this state posted no report line, and a clock rule
    told the model the results were out from 4:15 PM ET. On 2026-11-17
    "when is nvda earnings" at 4:16 PM, four minutes before the release,
    was answered with the price and a news item about a board committee
    (audit run 13 A2). Both lines stay true before and after the release.
    `in_news`: a news line carries the result, which the model then writes
    in its own arrow, so the line does not say the result is missing."""
    from discord_bot import earnings_block as eb
    try:
        d = date.fromisoformat(str(fresh.get("date"))[:10])
    except ValueError:
        return []
    today = today or datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York")).date()
    day = f"{d:%a} {d:%b} {d.day}"
    rel = {0: f"today ({day})", 1: f"yesterday ({day})"}.get((today - d).days, day)
    session = f", {fresh['session']}" if fresh.get("session") else ""
    lines = [f"→ **{symbol}** was due to report {rel}{session}."
             + ("" if in_news else " The result is not in the data feeds yet.")]
    growth = (snapshot or {}).get("growth") or {}
    c = eb.consensus({"date": fresh.get("date"), "eps_estimate": fresh.get("estimate")}, growth)
    parts = []
    if c["eps"] is not None:
        parts.append("EPS " + eb._with_growth(eb._eps(float(c["eps"])), c["eps_growth_pct"]))
    if c["revenue"] is not None:
        parts.append("revenue " + eb._with_growth(eb._money(float(c["revenue"])), c["revenue_growth_pct"]))
    if parts:
        lines.append("→ Consensus: " + " on ".join(parts) + ".")
    return lines


def company_lines(snapshot: dict | None, asked: str) -> list[str]:
    """The snapshot lines the asker's words ask for, as price_block reads
    them: market cap, shares and short interest, balance sheet, valuation."""
    from discord_bot import price_block as pb
    from discord_bot.ask_router import _VALUATION
    snap = _ok(snapshot)
    if not snap or not asked:
        return []
    want = [label for rx, label in pb._FIELDS if rx.search(asked)]
    if re.search(_VALUATION, asked, re.I):
        want.append("valuation")
    if pb._FUNDAMENTALS_RE.search(asked):
        want = ["market cap", "shares", "balance sheet", "valuation"]
    if not want:
        return []
    # a field the feed lacks gets a line saying so (price_block.field_lines)
    return pb.field_lines(snap, want, asked)


def _unnamed(line: str, symbol: str) -> str:
    """The line without the symbol it opens with, for a line that follows
    one already naming the stock."""
    for old, new in ((f"→ **{symbol}** reports ", "→ Reports "),
                     (f"→ **{symbol}** was due to report ", "→ Was due to report "),
                     (f"→ **{symbol}** is expected to report ", "→ Expected to report "),
                     (f"→ **{symbol}** reported ", "→ Reported ")):
        if line.startswith(old):
            return new + line[len(old):]
    return line


def _opening(line: str, symbol: str, kind: str) -> str:
    """The line naming the stock, for one that used to follow a line that
    did."""
    if kind == "company":
        from discord_bot.price_block import named
        return named(line, symbol)
    for new, old in (("→ Reports ", "reports "), ("→ Was due to report ", "was due to report "),
                     ("→ Expected to report ", "is expected to report "), ("→ Reported ", "reported ")):
        if line.startswith(new):
            return f"→ **{symbol}** {old}{line[len(new):]}"
    return line.replace("→ ", f"→ **{symbol}**: ", 1)


def build(shape: str, symbol: str, results: dict, fresh: dict | None = None,
          asked: str = "", today: date | None = None, facts: list[str] | None = None) -> dict | None:
    """The posted lines for one stock turn, or None when the turn is not
    one (another shape, a fund or a coin) or there is nothing to post.
    `results` maps a prefetched tool name to its result. `asked` is the
    asker's own words (ask_router.asker_text). `facts` is what the reading
    says was asked: a line whose fact was not asked is left out, except on
    a date question, whose lines are one answer (discord_bot/deliverable.py).
    Plain data: the ask log serializes _ask_meta."""
    from discord_bot import ask_router as R
    from discord_bot import print_block as pb
    symbol = (symbol or "").upper()
    if shape not in SHAPES or not symbol or not R.is_stock(symbol):
        return None
    snap = _ok(results.get(R.T_SNAPSHOT))
    news_lines = _news_lines(results.get(R.T_NEWS))
    asked = asked or ""
    date_q = shape == "earnings_date"
    narrow = shape == "follow_up"
    result_q = bool((_REPLY_RESULT_RE if narrow else R._RESULT_Q_RE).search(asked))

    last = ((snap or {}).get("growth") or {}).get("last_report") or {}
    printed, state = None, "none"
    if fresh and fresh.get("actual") is not None and fresh.get("estimate") is not None:
        printed, state = fresh, "print"
    elif fresh:
        state = "pending"
    elif ((date_q or narrow) and result_q
          and last.get("actual") is not None and last.get("estimate") is not None):
        printed, state = {**last, "symbol": symbol}, "last"

    quote, quoted = price_line(results.get(R.T_PRICE), snap, symbol)
    sections: list[tuple[str, str]] = []      # (kind, line)

    def add(kind: str, lines) -> None:
        sections.extend((kind, ln) for ln in lines if ln)

    # A clock time asked of the report or its call leads the turn: the time
    # a code-run search found and the feeds' report date bears out, or a
    # line saying none was found (discord_bot/asked_fact.py, 2026-11-21).
    fact, fact_found = results.get(R.T_FACT), False
    if fact is not None:
        from discord_bot import asked_fact as af
        ed = _ok(results.get(R.T_EDATE)) or {}
        growth = (snap or {}).get("growth") or {}
        rows = [(fresh or {}), {"date": (ed.get("next") or {}).get("date"),
                                "session": (ed.get("next") or {}).get("timing")},
                {"date": (ed.get("last") or {}).get("date"), "session": (ed.get("last") or {}).get("timing")},
                growth.get("next_report") or {}, last]
        fact_lines, fact_found = af.lines(fact, [(str(r["date"]), str(r.get("session") or ""))
                                                 for r in rows if r.get("date")], symbol, today)
        add("fact", fact_lines)

    if quote and not date_q and not narrow:
        add("price", [quote])
    if printed and narrow:
        # A reply follows an answer that, after a print, already gave the
        # result. Posting the price, the EPS and the revenue again above the
        # reply's own answer made "did they raise guidance?" five arrows of
        # which one was new (2026-11-13 harness). So: the guidance lines
        # when that is what it asks, the result lines when it asks for the
        # figures, and otherwise the EPS line alone, which keeps a reply
        # from being answered out of notes written before the report.
        guide = (pb.guidance_lines(news_lines, since=str(printed.get("date") or ""))
                 if state == "print" else [])
        figures = bool(_REPLY_FIGURES_RE.search(asked))
        if guide and not figures and _REPLY_GUIDANCE_RE.search(asked):
            add("guidance", guide)
        else:
            add("eps", [pb.eps_line(printed, symbol)])
            if figures:
                if printed.get("revenue"):
                    add("revenue", [pb.revenue_line(printed, news_lines)])
                add("guidance", guide)
    elif printed:
        add("eps", [pb.eps_line(printed, "" if sections else symbol)])
        if printed.get("revenue"):
            add("revenue", [pb.revenue_line(printed, news_lines)])
        if state == "print":
            add("guidance", pb.guidance_lines(news_lines, since=str(printed.get("date") or "")))
    # The next report: always on a date question, on a view of a stock with
    # no print out, and on a reply only when its words ask when.
    want_upcoming = ((date_q and (state != "print" or bool(_WHEN_RE.search(asked))))
                     or (not narrow and state == "none")
                     or (narrow and state == "none" and bool(_REPLY_DATE_RE.search(asked))))
    if state == "pending":
        # not on a reply: it follows an answer that already gave the status
        want_upcoming = not narrow
    if want_upcoming:
        if state == "pending":
            from discord_bot import stock_outline as _so
            # read as the outline reads it, so the line and the RESULT slot agree
            in_news = bool(_so.result_clauses(news_lines, str(fresh.get("date") or ""),
                                              cut_moves=bool(quote))[0])
            up = pending_lines(symbol, fresh, snap, today, in_news=in_news)
        else:
            up = upcoming_lines(symbol, results.get(R.T_EDATE), snap, today)
        if printed:
            up = [ln for ln in up if not ln.startswith("→ Last report")]
        if not date_q:
            # one line beside a view: the date with its consensus
            up = [ln for ln in up if not ln.startswith("→ Last report")]
            if len(up) >= 2:
                up = [up[0] + " " + up[1][2:]]
        if sections:
            up = [_unnamed(ln, symbol) for ln in up]
        add("upcoming", up)
    if shape == "options_chain":
        add("options", [options_line(results.get(R.T_CHAIN))])
    company = company_lines(snap, asked)
    if company and not sections:
        # No line above names the stock, so the first of these does. Cava's
        # multiples were posted as "Valuation:" under a question about
        # another company (2026-12-14, audit run 18 A1).
        from discord_bot import price_block as _named
        company[0] = _named.named(company[0], symbol)
    add("company", company)
    if date_q and quote:
        # last on a date question. Alone when the feeds have no line for the
        # report (out but not filled, or no date listed): the outline then
        # asks the model for the rest from the news and the earnings block.
        add("price", [price_line(results.get(R.T_PRICE), snap, symbol, named=not sections)[0]])
    # A desk's rating and price target are fields of its note, so they are a
    # line too (discord_bot/desk_line.py). Kept apart from `lines`: compose
    # puts each beside the model's arrow on that desk's reason.
    desks = []
    if sections and not narrow:
        from discord_bot import desk_line
        from discord_bot import stock_outline as so
        for note, preview in so.desk_notes(results.get(R.T_RESEARCH), fresh, asked):
            ln = desk_line.line(note, preview=preview)
            if ln:
                # `who` is the broker the line credits: a roundup's source
                # relays another broker's call
                desks.append({"bank": str(note.get("source") or ""), "line": ln,
                              "who": desk_line.fields(note)["holder"]})
    # A clock-time question is answered by the time and the report's day
    # (after a print, the result lines too: a print that happened leads).
    # The consensus, the last report and the price were not asked for
    # (2026-11-21 harness: "what time does dell report" was six arrows).
    fact_only = False
    if fact is not None and (date_q or narrow):
        from discord_bot import asked_fact as af
        fact_only = af.only_time(asked)
    if fact_only:
        kept, day_given = [], False
        for kind, ln in sections:
            if kind == "price" or (kind == "upcoming" and day_given):
                continue
            day_given = day_given or kind == "upcoming"
            kept.append((kind, ln))
        sections, desks = kept, []
    if facts and not date_q:
        from discord_bot import deliverable
        sections = [(k, ln) for k, ln in sections if deliverable.keep(k, facts)]
        desks = desks if deliverable.keep("desks", facts) else []
        if desks and not sections:
            sections, desks = [("desks", d["line"]) for d in desks], []
        if sections and f"**{symbol}" not in sections[0][1]:
            sections[0] = (sections[0][0], _opening(sections[0][1], symbol, sections[0][0]))
    if not sections:
        # No feed gave a line. The turn then runs without a body, as before,
        # and the checks that stand down for a body stay on.
        return None
    return {"lines": [ln for _, ln in sections], "kinds": sorted({k for k, _ in sections}),
            "desks": desks,
            # a clock time was asked and searched; whether the search came back
            "fact": fact is not None, "fact_found": fact_found, "fact_only": fact_only,
            "fact_failed": isinstance(fact, dict) and fact.get("status") in ("timeout", "error"),
            "state": state, "symbol": symbol, "shape": shape,
            "has_price": any(k == "price" for k, _ in sections),
            "price": quoted if any(k == "price" for k, _ in sections) else None,
            "eps": float(printed["actual"]) if printed else None,
            "revenue": float(printed["revenue"]) if printed and printed.get("revenue") else None,
            "revenue_source": (printed or {}).get("revenue_source") or ""}


def _restates(part: str, body: dict, body_text: str) -> bool:
    """The arrow carries a headline figure the lines already give (the
    printed EPS, the revenue, the quoted price) and no figure of its own."""
    from discord_bot import print_block as pb
    from discord_bot.figure_provenance import unsourced_figures
    headline = any(body.get(k) is not None and pb._has_figure(part, body[k]) for k in ("eps", "price"))
    if not headline and body.get("revenue"):
        headline = pb._money(body["revenue"]) in part
    if not headline:
        return False
    _, missing = unsourced_figures(part, body_text)
    return not missing


def arrows(answer: str, body: dict, grounded: bool = False) -> tuple[list[str], int]:
    """(the model's arrows worth posting under the lines, how many were
    dropped). An arrow is dropped when it only restates the lines: it
    repeats a headline figure with none of its own, or it says nothing the
    lines do not. On a turn that asked a report's clock time, an arrow
    giving a time the posted line does not carry is dropped too ("numbers
    typically cross the wire between 4:05 and 4:15 PM ET"), unless the
    system's search did not come back and the reply has Google sources
    (`grounded`)."""
    from discord_bot.answer_block import _NOT_A_LEAD, adds_nothing
    from discord_bot.data_footer import strip_model_sources
    from discord_bot.figure_provenance import _lines
    from discord_bot.asked_fact import unposted_clock
    text = "\n\n".join([*body["lines"], *(d["line"] for d in body.get("desks") or [])])
    own_times = body.get("fact") and not (grounded and body.get("fact_failed"))
    kept, dropped = [], 0
    for part in _lines(strip_model_sources(answer or "").strip()):
        part = part.strip()
        if not part or part.startswith(_NOT_A_LEAD):
            continue
        if _restates(part, body, text) or adds_nothing(part, text, ""):
            dropped += 1
            continue
        # a clock-time question is answered by its lines: nothing is added
        if own_times and (body.get("fact_only") or unposted_clock(part, text)):
            dropped += 1
            continue
        # the posted lines end with a full stop, and the model's arrows
        # often do not ("... (Investing.com, MarketBeat)")
        if part[-1].isalnum() or part[-1] in ")*%":
            part += "."
        kept.append(part)
    return kept, dropped


def compose(answer: str, body: dict, grounded: bool = False) -> tuple[str, int]:
    """(the posted lines followed by the model's arrows, how many of its
    arrows were dropped, see `arrows`)."""
    from discord_bot import desk_line
    desks = list(body.get("desks") or [])
    kept, dropped = arrows(answer, body, grounded)
    # A desk's line goes in front of the first arrow that names the desk
    # (the model's reason for it). One no arrow names stays with the lines.
    placed: set[str] = set()
    out: list[str] = []
    for part in kept:
        for d in desks:
            if d["bank"] not in placed and (desk_line.names(part, d.get("who") or d["bank"])
                                            or desk_line.names(part, d["bank"])):
                out.append(d["line"])
                placed.add(d["bank"])
        out.append(part)
    top = [*body["lines"], *(d["line"] for d in desks if d["bank"] not in placed)]
    return "\n\n".join([*top, *out]), dropped
