"""The ticker snapshot /ask hands the model for any single-stock question.

2026-09-30, owner's swing-trader triage: what the stock is and what drives
it, the next binary event, liquidity, range, float and short interest, and
for a cash-burning company its cash and recent offering registrations.
Every figure is narrated with its date. Nothing here grades a figure
(owner: "this is all discretionary so don't dictate any thresholds just
narrate the data"), so there is no "low float" or "liquid" flag anywhere.

Source is Yahoo through yfinance (quote summary, daily history, and the SEC
filings list Yahoo mirrors, which spares an EDGAR client and its required
contact header). The next earnings date stays with `lookup_earnings_date`,
which the router prefetches beside this.
"""
from __future__ import annotations

import logging
import math
import time
from datetime import date, datetime, timedelta, timezone

log = logging.getLogger(__name__)

CACHE_TTL_S = 15 * 60
_CACHE: dict[str, tuple[float, dict]] = {}

# Registration forms that put new shares or a shelf on file. 424B2 is left
# out: banks file it for every structured note and it is not equity supply.
OFFERING_FORMS = {"S-1", "S-1/A", "S-3", "S-3/A", "S-3ASR", "F-1", "F-3", "F-3ASR", "424B4", "424B5"}
FILINGS_LOOKBACK_DAYS = 365
MAX_FILINGS = 5
SUMMARY_CHARS = 360
ATR_DAYS = 14
GROWTH_BUDGET_S = 5.0   # start the growth reads only if the base fetch took less
ADV_DAYS = 30


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def _first_sentences(text: str, limit: int = SUMMARY_CHARS) -> str:
    """Whole sentences of the business summary up to `limit` characters."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    out = ""
    for part in text.split(". "):
        nxt = (out + ". " if out else "") + part
        if len(nxt) > limit:
            break
        out = nxt
    return (out.rstrip(".") + ".") if out else text[:limit].rsplit(" ", 1)[0] + "..."


def history_stats(rows: list[dict]) -> dict:
    """ATR, average volume and dollar volume from daily bars (oldest first),
    each bar {high, low, close, volume}. The last bar is the current
    session, which counts toward relative volume, not the averages."""
    out: dict = {}
    bars = [b for b in rows if _num(b.get("close")) is not None]
    # Before the open Yahoo can end the series with today's row at zero
    # volume; that is not a session yet.
    while bars and not _num(bars[-1].get("volume")):
        bars.pop()
    if len(bars) < 2:
        return out
    trs = []
    for prev, cur in zip(bars, bars[1:]):
        h, l, pc = _num(cur.get("high")), _num(cur.get("low")), _num(prev.get("close"))
        if h is None or l is None or pc is None:
            continue
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if trs:
        window = trs[-ATR_DAYS:]
        atr = sum(window) / len(window)
        last = _num(bars[-1]["close"])
        out["atr_days"] = len(window)
        out["atr"] = round(atr, 2)
        if last:
            out["atr_pct"] = round(atr / last * 100, 2)
    done = bars[:-1][-ADV_DAYS:]
    vols = [_num(b.get("volume")) for b in done]
    vols = [v for v in vols if v is not None]
    if vols:
        out["adv_days"] = len(vols)
        out["adv_shares"] = round(sum(vols) / len(vols))
        dollar = [(_num(b.get("close")) or 0) * (_num(b.get("volume")) or 0) for b in done]
        out["adv_dollars"] = round(sum(dollar) / len(dollar))
        today = _num(bars[-1].get("volume"))
        if today is not None and out["adv_shares"]:
            out["today_volume"] = round(today)
            out["relative_volume"] = round(today / out["adv_shares"], 2)
    return out


def offering_filings(filings: list[dict], today: date | None = None) -> list[dict]:
    """Offering registrations in the last year, newest first."""
    today = today or datetime.now(timezone.utc).date()
    since = today - timedelta(days=FILINGS_LOOKBACK_DAYS)
    out = []
    for f in filings or []:
        form = (f.get("type") or "").strip().upper()
        d = f.get("date")
        if isinstance(d, datetime):
            d = d.date()
        elif isinstance(d, str):
            try:
                d = date.fromisoformat(d[:10])
            except ValueError:
                continue
        if form in OFFERING_FORMS and isinstance(d, date) and d >= since:
            out.append({"date": d.isoformat(), "form": form})
    out.sort(key=lambda x: x["date"], reverse=True)
    return out[:MAX_FILINGS]


def cashflow_ttm(df) -> dict:
    """Operating cash flow and capital spending for the four quarters to the
    newest period in Yahoo's trailing series (`Ticker.ttm_cashflow`), and
    their difference, with the period end.

    Yahoo's quote-summary `freeCashflow` is not this. It is Yahoo's own
    levered estimate, and on 2026-10-29 it read +$3.2B for Amazon while
    Amazon's trailing figure through June was -$7.6B (audit A8, Monsoon:
    "Not so accurate on Amazon"). The quote-summary `operatingCashflow`
    also lagged a quarter. Capital spending here is gross, so a company
    that nets out asset sales and incentives reports a smaller outflow
    (Amazon through September: -$42.4B reported, -$46.9B here)."""
    try:
        cols = sorted(df.columns, reverse=True)
        if not cols or "Operating Cash Flow" not in df.index:
            return {}
        col = cols[0]
        ocf = _num(df.loc["Operating Cash Flow", col])
        capex = (_num(df.loc["Capital Expenditure", col])
                 if "Capital Expenditure" in df.index else None)
    except Exception:
        return {}
    if ocf is None:
        return {}
    out = {"operating_cashflow_ttm": ocf, "cashflow_period_end": str(col)[:10]}
    if capex is not None:
        out["capex_ttm"] = abs(capex)
        out["ocf_minus_capex_ttm"] = ocf - abs(capex)
    return out


def build(symbol: str, info: dict, history: list[dict], filings: list[dict],
          today: date | None = None, cashflow: dict | None = None) -> dict:
    """Assemble the snapshot from already-fetched Yahoo data. Pure, so it is
    tested without the network. `cashflow` is cashflow_ttm's result; without
    it the snapshot carries the quote summary's operating cash flow and no
    free cash flow figure."""
    sym = (symbol or "").upper()
    qt = (info.get("quoteType") or "").upper()
    if qt and qt != "EQUITY":
        return {"status": "not_a_stock", "symbol": sym, "quote_type": qt,
                "name": info.get("longName") or info.get("shortName")}
    # Yahoo answers an unknown symbol ("APPLE" guessed from "why is apple
    # down") with a near-empty dict rather than an error.
    if not (qt or info.get("longName") or info.get("shortName")) and not history:
        return {"status": "no_data", "symbol": sym}
    price = _num(info.get("currentPrice")) or _num(info.get("regularMarketPrice"))
    hi, lo = _num(info.get("fiftyTwoWeekHigh")), _num(info.get("fiftyTwoWeekLow"))
    snap: dict = {
        "status": "ok", "symbol": sym,
        "name": info.get("longName") or info.get("shortName"),
        "sector": info.get("sector"), "industry": info.get("industry"),
        "business": _first_sentences(info.get("longBusinessSummary") or ""),
        "market_cap": _num(info.get("marketCap")),
        "price": price, "beta": _num(info.get("beta")),
        "week52_high": hi, "week52_low": lo,
    }
    if price and hi:
        snap["pct_below_52w_high"] = round((hi - price) / hi * 100, 1)
    if price and lo:
        snap["pct_above_52w_low"] = round((price - lo) / lo * 100, 1)
    snap.update(history_stats(history))
    snap.update({
        "float_shares": _num(info.get("floatShares")),
        "shares_outstanding": _num(info.get("sharesOutstanding")),
        "short_pct_float": (round(_num(info.get("shortPercentOfFloat")) * 100, 1)
                            if _num(info.get("shortPercentOfFloat")) is not None else None),
        "days_to_cover": _num(info.get("shortRatio")),
        "total_cash": _num(info.get("totalCash")),
        "total_debt": _num(info.get("totalDebt")),
        "operating_cashflow_ttm": _num(info.get("operatingCashflow")),
        "offering_filings_12m": offering_filings(filings, today),
    })
    snap.update(cashflow or {})
    # Yahoo's analyst price targets (2026-12-09, audit run 16 A3: "what is its
    # price target" was answered with the quote, and the model's own searched
    # figure was thrown away by the posted lines).
    target = _num(info.get("targetMeanPrice"))
    if target:
        analysts = _num(info.get("numberOfAnalystOpinions"))
        snap.update({"analyst_target_mean": target,
                     "analyst_target_low": _num(info.get("targetLowPrice")),
                     "analyst_target_high": _num(info.get("targetHighPrice")),
                     "analyst_count": int(analysts) if analysts else None})
    si = _num(info.get("dateShortInterest"))
    if si:
        snap["short_interest_as_of"] = datetime.fromtimestamp(si, timezone.utc).date().isoformat()
    snap["as_of"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    # Drop absent fields; an empty filings list stays, it is itself a fact.
    return {k: v for k, v in snap.items()
            if k == "offering_filings_12m" or (v is not None and v != "")}


def _pct(v) -> float | None:
    f = _num(v)
    return None if f is None else round(f * 100, 1)


def _recent(date_iso: str, today: date | None = None, days: int = 10) -> bool:
    """A date within the last `days` (and not in the future)."""
    try:
        q = date.fromisoformat(str(date_iso)[:10])
    except ValueError:
        return False
    return 0 <= ((today or datetime.now(timezone.utc).date()) - q).days <= days


def _session(ts) -> str:
    """'before the open' / 'during the session' / 'after the close' from a
    report timestamp in New York time."""
    try:
        mins = ts.hour * 60 + ts.minute
    except AttributeError:
        return ""
    # 9:00 is still before the 9:30 open
    return "before the open" if mins < 570 else "after the close" if mins >= 960 else "during the session"


REPORT_LAG_DAYS = 95     # a quarter is reported within this many days of its end


def _days_before(report_iso: str, other_iso: str) -> int | None:
    try:
        return (date.fromisoformat(str(report_iso)[:10]) - date.fromisoformat(str(other_iso)[:10])).days
    except ValueError:
        return None


def year_ago_eps(eps_history: list[dict], report_iso: str,
                 basis_check: float | None = None) -> float | None:
    """The EPS reported for the same quarter a year before `report_iso`:
    the report 10 to 14 months earlier in Yahoo's earnings dates.

    `basis_check` is the year-ago EPS Yahoo's estimate table gives for its
    current quarter, which is on today's share count. It must match one of
    the older reports in the earnings dates. When it matches none, the
    dates carry pre-split figures (a 10-for-1 split would read as EPS
    falling 90%) and no year-ago figure is returned."""
    found = None
    older = []
    for h in eps_history or []:
        gap = _days_before(report_iso, h.get("date"))
        act = _num(h.get("epsActual"))
        if gap is None or act is None:
            continue
        if 200 <= gap <= 430:
            older.append(act)
        if found is None and 300 <= gap <= 430:
            found = act
    if found is not None and basis_check and older and not any(
            abs(a - basis_check) <= max(0.01, 0.03 * abs(basis_check)) for a in older):
        return None
    return found


def print_revenue(report_iso: str, revs: list[tuple[str, float]],
                  feed_revenue: float | None = None) -> dict:
    """Revenue of the quarter a report covered, and of the same quarter a
    year before: {revenue, revenue_source, revenue_year_ago}, or {}.

    `revs` is Yahoo's quarterly revenue, newest first. Yahoo adds a quarter
    a day or more after its report (AMAT reported 2026-11-12 and the list
    still ended at July the next morning), so the reported figure may come
    from the calendar feed instead (`feed_revenue`, Finnhub's
    revenueActual). A quarter is the report's own when it ended within
    REPORT_LAG_DAYS before the report, and the year-ago quarter is the one
    that ended a year before that window. The feed's figure is dropped
    when it is not within a factor of three of Yahoo's latest quarter: a
    different currency or unit, not a growth rate."""
    own = year_ago = None
    for q, v in revs or []:
        gap = _days_before(report_iso, q)
        if gap is None or not v:
            continue
        if own is None and 0 < gap <= REPORT_LAG_DAYS:
            own = (q, v)
        if year_ago is None and 365 < gap <= 365 + REPORT_LAG_DAYS:
            year_ago = (q, v)
    out: dict = {}
    if own:
        out = {"revenue": own[1], "revenue_source": "yahoo"}
    elif feed_revenue and feed_revenue > 0:
        # Yahoo's newest quarter must be the one before the report's own.
        # Further back, the list is stale or the report came late, and the
        # "year-ago" quarter picked above would belong to another quarter.
        latest = next(((q, v) for q, v in revs or [] if v), None)
        if latest:
            gap = _days_before(report_iso, latest[0])
            if gap is None or gap > 2 * REPORT_LAG_DAYS:
                return {}
            if not (latest[1] / 3 <= feed_revenue <= latest[1] * 3):
                return {}
        out = {"revenue": float(feed_revenue), "revenue_source": "calendar"}
    else:
        return {}
    if year_ago and year_ago[1] > 0:
        out["revenue_year_ago"] = year_ago[1]
    return out


def growth_block(rev_est: dict, eps_est: dict, eps_history: list[dict],
                 quarterly_revenue: list[tuple[str, float]], today: date | None = None,
                 feed_revenue: float | None = None) -> dict:
    """Growth, the way a trader reads a print (owner, 2026-10-01: "instead
    of absolute dollars ... better to also show YoY growth"). Computed here,
    not by the model.

    rev_est / eps_est: Yahoo's estimate tables keyed by period ('0q' is the
    quarter to be reported next, '0y' the current fiscal year), each row
    {avg, yearAgoRevenue|yearAgoEps, growth, numberOfAnalysts}.
    eps_history: [{date, session, epsActual, epsEstimate, surprisePercent}],
    one row per report (date = report date, session = 'before the open' /
    'after the close'); a row without epsActual is a scheduled report.
    quarterly_revenue: [(quarter_end_iso, revenue)], any order.
    feed_revenue: the calendar feed's reported revenue for the newest
    report, used while Yahoo's quarterly list does not carry that quarter.

    `last_report` is the newest report with what a result line needs
    (discord_bot/print_block.py, 2026-11-13): the EPS of the same quarter a
    year before, the quarter's revenue and its year-ago revenue, and the
    revenue consensus while Yahoo still lists the reported quarter."""
    out: dict = {}
    revs = sorted(((str(q)[:10], _num(v)) for q, v in (quarterly_revenue or []) if _num(v)),
                  reverse=True)
    # "+1y" is next fiscal year, which a forward P/E is usually quoted on
    # (2026-10-26 audit A12: no forward P/E existed, the bot invented one)
    for period, key in (("0q", "next_quarter"), ("0y", "fiscal_year"), ("+1y", "next_fiscal_year")):
        r, e = (rev_est or {}).get(period) or {}, (eps_est or {}).get(period) or {}
        row = {
            "revenue": _num(r.get("avg")), "revenue_year_ago": _num(r.get("yearAgoRevenue")),
            "revenue_growth_pct": _pct(r.get("growth")),
            "eps": _num(e.get("avg")), "eps_year_ago": _num(e.get("yearAgoEps")),
            "eps_growth_pct": _pct(e.get("growth")),
            "analysts": _num(r.get("numberOfAnalysts") or e.get("numberOfAnalysts")),
        }
        if row["eps_year_ago"] is not None and row["eps_year_ago"] <= 0:
            # Growth from a loss or from zero is not a growth rate: -$0.10
            # to $0.20 printed as "-300%". The two figures carry it.
            row["eps_growth_pct"] = None
        row = {k: v for k, v in row.items() if v is not None}
        if row.get("revenue") is not None or row.get("eps") is not None:
            out[key] = row
    reports, upcoming = [], []
    for h in sorted(eps_history or [], key=lambda x: str(x.get("date")), reverse=True):
        act, est = _num(h.get("epsActual")), _num(h.get("epsEstimate"))
        row = {"date": str(h.get("date"))[:10], "session": h.get("session") or "",
               "actual": act, "estimate": est, "surprise_pct": _pct(h.get("surprisePercent"))}
        if act is None:
            upcoming.append(row)
        elif len(reports) < 4:
            reports.append(row)
    if upcoming:
        # the nearest scheduled report: the list is newest first
        nxt = upcoming[-1]
        out["next_report"] = {k: nxt[k] for k in ("date", "session", "estimate") if nxt.get(k)}
    if reports:
        out["eps_reports"] = reports
        newest = reports[0]
        last = dict(newest)
        ago = year_ago_eps(eps_history, newest["date"],
                           basis_check=_num(((eps_est or {}).get("0q") or {}).get("yearAgoEps")))
        if ago is not None:
            last["eps_year_ago"] = ago
        last.update(print_revenue(newest["date"], revs, feed_revenue))
        out["last_report"] = last
        nq = out.get("next_quarter") or {}
        # Hours after a print Yahoo can still list the reported quarter as
        # "0q". Its consensus then matches the newest report's estimate;
        # calling it the quarter "to be reported next" previews a print
        # that already happened.
        if (nq.get("eps") is not None and newest.get("estimate")
                and abs(nq["eps"] - newest["estimate"]) <= 0.01 * abs(newest["estimate"])
                and _recent(newest["date"], today, days=10)):
            stale = out.pop("next_quarter", None) or {}
            # that row is the reported quarter's consensus: the one place
            # its revenue estimate and year-ago revenue come from one source
            if stale.get("revenue") is not None:
                last["revenue_estimate"] = stale["revenue"]
                if stale.get("revenue_year_ago") and "revenue_year_ago" not in last:
                    last["revenue_year_ago"] = stale["revenue_year_ago"]
    rev_reports = []
    for i, (q, v) in enumerate(revs[:2]):
        if i + 4 < len(revs) and revs[i + 4][1]:
            rev_reports.append({"quarter": q, "revenue": v,
                                "yoy_pct": round((v / revs[i + 4][1] - 1) * 100, 1)})
    if rev_reports:
        out["revenue_reports"] = rev_reports
    return out


def valuation(price: float | None, market_cap: float | None, trailing_eps: float | None,
              growth: dict) -> dict:
    """Price over earnings and sales, computed here so the model never
    supplies a multiple (2026-10-26 audit A12/A13: "N/A" twice, then an
    invented 68-72x against negative EPS). A loss has no P/E: the row says
    so instead of carrying a negative multiple."""
    out: dict = {}
    if not price:
        return out
    for key, eps in (("trailing", trailing_eps),
                     ("this_fiscal_year", (growth.get("fiscal_year") or {}).get("eps")),
                     ("next_fiscal_year", (growth.get("next_fiscal_year") or {}).get("eps"))):
        if eps is None:
            continue
        out[f"pe_{key}"] = round(price / eps, 1) if eps > 0 else f"none (EPS -${abs(eps):,.2f}, a loss)"
    if market_cap:
        for key in ("fiscal_year", "next_fiscal_year"):
            rev = (growth.get(key) or {}).get("revenue")
            if rev and rev > 0:
                out[f"price_to_sales_{'this_fiscal_year' if key == 'fiscal_year' else key}"] = (
                    round(market_cap / rev, 1))
    return out


def render_valuation(v: dict) -> str | None:
    if not v:
        return None
    labels = (("pe_trailing", "P/E on the last 12 months' EPS"),
              ("pe_this_fiscal_year", "P/E on this fiscal year's consensus EPS"),
              ("pe_next_fiscal_year", "forward P/E on next fiscal year's consensus EPS"),
              ("price_to_sales_this_fiscal_year", "price to this fiscal year's consensus sales"),
              ("price_to_sales_next_fiscal_year", "price to next fiscal year's consensus sales"))
    bits = [f"{label} {v[k]}x" if isinstance(v[k], (int, float)) else f"{label}: {v[k]}"
            for k, label in labels if k in v]
    return "valuation (computed from the price and consensus): " + ", ".join(bits)


def _earnings_history(t, limit: int = 8) -> list[dict]:
    """Report dates with actual vs estimate. Unlike earnings_history (keyed
    by quarter end) this says WHEN the print came out, which is what tells
    a fresh result from an old one."""
    out = []
    for idx, row in t.get_earnings_dates(limit=limit).iterrows():
        sp = _num(row.get("Surprise(%)"))
        out.append({"date": str(idx)[:10], "session": _session(idx),
                    "epsActual": _num(row.get("Reported EPS")),
                    "epsEstimate": _num(row.get("EPS Estimate")),
                    "surprisePercent": None if sp is None else sp / 100})
    return out


def earnings_rows(symbol: str, limit: int = 8) -> list[dict]:
    """A stock's report dates, newest first, with session and EPS against
    the estimate (discord_bot/event_returns.py). Raises on a Yahoo failure."""
    import yfinance as yf
    return _earnings_history(yf.Ticker((symbol or "").strip().upper()), limit)


FEED_TIMEOUT_S = 3.0     # the one calendar-feed read, inside the executor's 12 s
FEED_START_BY_S = 8.0    # not started later than this into the fetch


def _feed_print_revenue(sym: str, history: list[dict], qrev: list[tuple[str, float]],
                        info: dict, started: float | None = None) -> float | None:
    """The calendar feed's reported revenue for a report of the last few
    days, when Yahoo's quarterly list does not carry that quarter yet. One
    Finnhub call, made only then and only with time left. Dollar reporters
    only: the feed and Yahoo do not agree on the currency of a foreign
    filer's figures."""
    if started is not None and time.monotonic() - started > FEED_START_BY_S:
        return None
    done = sorted((h for h in history or [] if _num(h.get("epsActual")) is not None),
                  key=lambda h: str(h.get("date")), reverse=True)
    if not done or not _recent(done[0]["date"], days=5):
        return None
    if (info.get("financialCurrency") or "USD").upper() != "USD":
        return None
    report = str(done[0]["date"])[:10]
    if any(0 < (_days_before(report, q) or 0) <= REPORT_LAG_DAYS for q, v in qrev if _num(v)):
        return None
    try:
        from report.news_data import fetch_earnings_date_for_symbol
        row = (fetch_earnings_date_for_symbol(sym, timeout=FEED_TIMEOUT_S) or {}).get("last") or {}
    except Exception as e:
        log.info(f"snapshot {sym}: calendar revenue failed ({e})")
        return None
    gap = _days_before(report, row.get("date") or "")
    if gap is None or abs(gap) > 1:
        return None
    return _num(row.get("revenue_actual"))


def _fetch_growth(t, sym: str, info: dict | None = None, started: float | None = None) -> dict:
    """The four Yahoo reads behind growth_block; any one may fail alone."""
    rev_est = eps_est = {}
    history: list[dict] = []
    qrev: list[tuple[str, float]] = []
    try:
        rev_est = _table(t.revenue_estimate)
    except Exception as e:
        log.info(f"snapshot {sym}: revenue estimate failed ({e})")
    try:
        eps_est = _table(t.earnings_estimate)
    except Exception as e:
        log.info(f"snapshot {sym}: eps estimate failed ({e})")
    try:
        history = _earnings_history(t)
    except Exception as e:
        log.info(f"snapshot {sym}: earnings dates failed ({e})")
    try:
        qis = t.quarterly_income_stmt
        if "Total Revenue" in qis.index:
            qrev = [(str(c)[:10], v) for c, v in qis.loc["Total Revenue"].items()]
    except Exception as e:
        log.info(f"snapshot {sym}: quarterly revenue failed ({e})")
    return growth_block(rev_est, eps_est, history, qrev,
                        feed_revenue=_feed_print_revenue(sym, history, qrev, info or {}, started))


def _table(df) -> dict:
    """A yfinance estimate DataFrame as {period: {column: value}}."""
    try:
        return {str(idx): {str(k): v for k, v in row.items()} for idx, row in df.iterrows()}
    except Exception:
        return {}


def fetch(symbol: str) -> dict:
    """Network fetch plus build, cached 15 minutes per symbol."""
    sym = (symbol or "").strip().upper()
    if not sym:
        return {"status": "error", "error": "No symbol provided."}
    hit = _CACHE.get(sym)
    if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1]
    import yfinance as yf
    t0 = started = time.monotonic()
    t = yf.Ticker(sym)
    try:
        info = t.info or {}
    except Exception as e:
        log.info(f"snapshot {sym}: info failed ({e})")
        info = {}
    rows: list[dict] = []
    try:
        h = t.history(period="3mo", interval="1d", auto_adjust=False)
        for _, r in h.iterrows():
            rows.append({"high": r.get("High"), "low": r.get("Low"),
                         "close": r.get("Close"), "volume": r.get("Volume")})
    except Exception as e:
        log.info(f"snapshot {sym}: history failed ({e})")
    filings: list[dict] = []
    if (info.get("quoteType") or "EQUITY").upper() == "EQUITY":
        try:
            filings = list(t.sec_filings or [])
        except Exception as e:
            log.info(f"snapshot {sym}: filings failed ({e})")
    cashflow: dict = {}
    # The cash flow read (0.2 to 0.9 s) runs only with time to spare and is
    # not counted against the growth reads' budget below: it must not cost
    # the growth lines, the figure the owner wants first.
    if ((info.get("quoteType") or "EQUITY").upper() == "EQUITY"
            and time.monotonic() - t0 < GROWTH_BUDGET_S):
        t_cf = time.monotonic()
        try:
            cashflow = cashflow_ttm(t.ttm_cashflow)
        except Exception as e:
            log.info(f"snapshot {sym}: trailing cash flow failed ({e})")
        t0 += time.monotonic() - t_cf
    snap = build(sym, info, rows, filings, cashflow=cashflow)
    # The four growth reads come last and only with time to spare: the
    # executor gives the whole fetch 12 s, and a slow estimate table must
    # cost the growth lines, not the business, float and filings above.
    if snap.get("status") == "ok" and time.monotonic() - t0 < GROWTH_BUDGET_S:
        snap["growth"] = _fetch_growth(t, sym, info, started)
        if (snap["growth"].get("last_report") or {}).get("revenue_source") == "calendar":
            # the Data footer names the feed a figure came from
            snap["feed"] = "company and trading data (Yahoo), reported revenue (Finnhub)"
    if snap.get("status") == "ok":
        val = valuation(snap.get("price"), snap.get("market_cap"),
                        _num(info.get("trailingEps")), snap.get("growth") or {})
        if val:
            snap["valuation"] = val
    # Cache only a complete read: a snapshot built after the quote summary
    # failed has no business line, float or filings, and serving it for
    # 15 minutes turns one Yahoo hiccup into a quarter hour of thin answers.
    if info and snap.get("status") in ("ok", "not_a_stock"):
        now = time.monotonic()
        for k, (t0, _) in list(_CACHE.items()):     # copied: executor threads write too
            if now - t0 < CACHE_TTL_S:
                continue
            _CACHE.pop(k, None)
        _CACHE[sym] = (now, snap)
    return snap


# ------------------------------------------------------------- rendering

def _money(v: float | None) -> str:
    if v is None:
        return "n/a"
    a = abs(v)
    sign = "-" if v < 0 else ""
    for div, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div:
            return f"{sign}${a / div:.1f}{unit}"
    return f"{sign}${a:,.0f}"


def _count(v: float | None) -> str:
    if v is None:
        return "n/a"
    for div, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= div:
            return f"{v / div:.1f}{unit}"
    return f"{v:,.0f}"


def _signed(p: float | None) -> str:
    return "n/a" if p is None else f"{p:+.1f}%"


def _eps(v: float | None) -> str:
    return "n/a" if v is None else f"${v:,.2f}"


def render_growth(g: dict) -> list[str]:
    """Growth first, the dollar figure beside it."""
    lines = []
    for key, label in (("next_quarter", "quarter to be reported next"),
                       ("fiscal_year", "this fiscal year"),
                       ("next_fiscal_year", "next fiscal year")):
        row = g.get(key)
        if not row:
            continue
        bits = []
        if row.get("revenue") is not None:
            bits.append(f"revenue {_signed(row.get('revenue_growth_pct'))} y/y "
                        f"({_money(row['revenue'])} vs {_money(row.get('revenue_year_ago'))})")
        if row.get("eps") is not None:
            bits.append(f"EPS {_signed(row.get('eps_growth_pct'))} y/y "
                        f"({_eps(row['eps'])} vs {_eps(row.get('eps_year_ago'))})")
        n = f", {int(row['analysts'])} analysts" if row.get("analysts") else ""
        lines.append(f"consensus, {label}{n}: " + ", ".join(bits))
    if g.get("next_report"):
        n = g["next_report"]
        est = f", EPS estimate {_eps(n['estimate'])}" if n.get("estimate") is not None else ""
        lines.append(f"next report: {n['date']} {n.get('session', '')}".rstrip() + est)
    if g.get("eps_reports"):
        lines.append("EPS reports, actual vs estimate (newest first): " + "; ".join(
            f"reported {r['date']} {r.get('session', '')}".rstrip()
            + f": {_eps(r['actual'])} vs {_eps(r.get('estimate'))} ({_signed(r.get('surprise_pct'))})"
            for r in g["eps_reports"]))
    if g.get("revenue_reports"):
        lines.append("reported revenue: " + "; ".join(
            f"quarter ended {r['quarter']}: {_money(r['revenue'])} ({_signed(r['yoy_pct'])} y/y)"
            for r in g["revenue_reports"]))
    return lines


def _market_open(now: datetime | None = None) -> bool:
    """Regular US session, 9:30 to 16:00 ET on a weekday that is not a
    market holiday."""
    from zoneinfo import ZoneInfo
    et = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    if et.weekday() >= 5:
        return False
    try:
        from world_context import is_us_market_holiday
        if is_us_market_holiday(et.date().isoformat()):
            return False
    except Exception:
        pass
    mins = et.hour * 60 + et.minute
    return 9 * 60 + 30 <= mins < 16 * 60


def market_cap_text(s: dict, at_price: float | None = None) -> str:
    """The market cap as the feed supports it, in words that say which.

    2026-11-18 (audit run 13, A7): Yahoo listed no market cap and no count
    of shares outstanding for a delisted stock, the snapshot carried only
    its float, and "what is the market cap" was answered as price times
    float ($1.13M, the float being about 73% of the shares). A field the
    feed lacks is said to be missing here, in the line every reader of the
    snapshot gets, and the float's value is given under its own name.

    `at_price` is a price the asker stated ("at 2 cents a share"): the
    figure is then that price times the share count.
    """
    price = at_price if at_price is not None else s.get("price")
    shares, flt = s.get("shares_outstanding"), s.get("float_shares")
    listed = _money(s["market_cap"]) if s.get("market_cap") else ""
    if listed and at_price is None:
        return listed
    if price and shares:
        why = "" if at_price is not None else ", Yahoo lists no market cap"
        return (f"{_money(price * shares)} ({price_text(price)} a share times Yahoo's count of "
                f"{_count(shares)} shares outstanding{why})")
    if listed:
        # a stated price with no share count to multiply: the listed figure
        return f"{listed} at the current price. Yahoo lists no share count to reprice it with"
    if price and flt:
        return (f"not listed by Yahoo, which has no count of shares outstanding for {s.get('symbol')}. "
                f"The float of {_count(flt)} shares is worth {_money(price * flt)} at {price_text(price)}. "
                "The float leaves out shares insiders hold, so the market cap is larger")
    if s.get("symbol"):
        return f"not listed by Yahoo for {s['symbol']}"
    return ""


def price_text(price: float) -> str:
    """A price in dollars. Below a dollar it keeps its fractions of a cent
    to three significant digits: $0.0201, $0.50, $0.0000123."""
    import math
    if price >= 1 or price <= 0 or round(price, 2) == round(price, 8):
        return f"${price:,.2f}"
    digits = max(4, 2 - math.floor(math.log10(price)))
    return f"${price:.{digits}f}".rstrip("0")


def render_targets(s: dict) -> str | None:
    """Yahoo's analyst price targets as one labelled line, None when it
    lists none. The distance from the price is computed here."""
    mean = s.get("analyst_target_mean")
    if not mean:
        return None
    out = f"mean {price_text(mean)}"
    low, high = s.get("analyst_target_low"), s.get("analyst_target_high")
    if low and high:
        out += f", low {price_text(low)}, high {price_text(high)}"
    n = s.get("analyst_count")
    out += f" ({n} analysts, per Yahoo)" if n else " (per Yahoo)"
    if s.get("price"):
        out += f", the mean is {(mean / s['price'] - 1) * 100:+.1f}% from the price"
    return "analyst price targets: " + out


def render(snap: dict) -> str:
    """The snapshot as a few labelled lines for the model to read."""
    s = snap
    lines = []
    head = f"{s['symbol']}: {s.get('name') or ''}".rstrip(": ")
    what = " / ".join(x for x in (s.get("sector"), s.get("industry")) if x)
    if what:
        head += f" ({what})"
    lines.append(head)
    if s.get("business"):
        lines.append(f"business: {s['business']}")
    cap = market_cap_text(s)
    if cap:
        lines.append(f"market cap: {cap}")
    rng = []
    if s.get("week52_low") is not None and s.get("week52_high") is not None:
        rng.append(f"52-week range ${s['week52_low']:,.2f} to ${s['week52_high']:,.2f}")
    if s.get("pct_below_52w_high") is not None:
        rng.append(f"{s['pct_below_52w_high']}% below the high")
    if s.get("pct_above_52w_low") is not None:
        rng.append(f"{s['pct_above_52w_low']}% above the low")
    if rng:
        lines.append("range: " + ", ".join(rng))
    mv = []
    if s.get("atr") is not None:
        mv.append(f"{s['atr_days']}-day average true range ${s['atr']:,.2f} ({s.get('atr_pct')}% of price)")
    if s.get("beta") is not None:
        mv.append(f"beta {s['beta']:.2f} vs the S&P 500")
    if mv:
        lines.append("movement: " + ", ".join(mv))
    if s.get("adv_shares"):
        liq = (f"{s['adv_days']}-day average volume {_count(s['adv_shares'])} shares "
               f"({_money(s.get('adv_dollars'))} a day)")
        if s.get("today_volume") is not None:
            liq += f", latest session {_count(s['today_volume'])} ({s['relative_volume']}x the average"
            liq += "; the session is still open, so this is partial)" if _market_open() else ")"
        lines.append("volume: " + liq)
    fl = []
    if s.get("float_shares"):
        fl.append(f"float {_count(s['float_shares'])} shares")
    if s.get("shares_outstanding"):
        fl.append(f"{_count(s['shares_outstanding'])} outstanding")
    elif s.get("float_shares"):
        fl.append("no count of shares outstanding listed by Yahoo")
    if s.get("short_pct_float") is not None:
        sp = f"short interest {s['short_pct_float']}% of float"
        if s.get("days_to_cover") is not None:
            sp += f", {s['days_to_cover']:.1f} days to cover"
        if s.get("short_interest_as_of"):
            sp += f" (exchange-reported as of {s['short_interest_as_of']})"
        fl.append(sp)
    if fl:
        lines.append("shares: " + ", ".join(fl))
    bs = []
    # Yahoo's totalCash is cash, equivalents AND short-term investments
    # (2026-11-05 audit: Qualcomm's $8.3B was called "cash and equivalents";
    # cash alone was $4.53B).
    for key, label in (("total_cash", "cash and short-term investments"), ("total_debt", "debt")):
        if s.get(key) is not None:
            bs.append(f"{label} {_money(s[key])}")
    if s.get("operating_cashflow_ttm") is not None:
        end = s.get("cashflow_period_end")
        span = f"four quarters to {end}" if end else "trailing 12 months"
        cf = f"operating cash flow {_money(s['operating_cashflow_ttm'])}"
        if s.get("capex_ttm") is not None:
            cf += (f", capital spending {_money(s['capex_ttm'])}, operating cash flow minus "
                   f"capital spending {_money(s['ocf_minus_capex_ttm'])}")
        bs.append(f"{cf} ({span})")
    if bs:
        lines.append("balance sheet: " + ", ".join(bs))
    lines += render_growth(s.get("growth") or {})
    vline = render_valuation(s.get("valuation") or {})
    if vline:
        lines.append(vline)
    tline = render_targets(s)
    if tline:
        lines.append(tline)
    offs = s.get("offering_filings_12m") or []
    if offs:
        lines.append("offering registrations filed in the last 12 months: "
                     + ", ".join(f"{o['form']} on {o['date']}" for o in offs))
    else:
        lines.append("offering registrations filed in the last 12 months: none")
    lines.append(f"(Yahoo, {s.get('as_of', '')})")
    return "\n".join(lines)
