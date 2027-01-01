"""Fetch live market news, earnings calendar, and economic calendar from Finnhub.

Uses Finnhub's free endpoints. If FINNHUB_API_KEY is not set, all fetchers
return placeholder strings and the synthesizer falls back to research-only context.

Sign up free at https://finnhub.io/register.
"""

import json
import re
import logging
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import pytz

from config import settings

log = logging.getLogger(__name__)

_ET = pytz.timezone("America/New_York")


# The two markers on a released calendar row with no actual: the first
# for a release earlier today, the second for one on an earlier day.
PRINTED_TODAY_MARKER = "PRINTED — actual not ingested yet"
PRINTED_EARLIER_MARKER = "PRINTED EARLIER — actual not in our data"


def _weekday_et(et_display: str) -> str:
    """'2026-12-16 08:30 EST' -> 'Wed Dec 16'."""
    try:
        return datetime.strptime(et_display[:10], "%Y-%m-%d").strftime("%a %b %-d")
    except ValueError:
        return et_display[:10]


def _utc_to_et(utc_iso: str) -> str:
    """Convert a UTC ISO string 'YYYY-MM-DD HH:MM' (space or T) to ET display."""
    if not utc_iso:
        return ""
    try:
        # Accept either space or T separator, strip tz suffix if present
        clean = utc_iso.replace("T", " ")[:16]
        dt = datetime.strptime(clean, "%Y-%m-%d %H:%M").replace(tzinfo=pytz.UTC)
        return dt.astimezone(_ET).strftime("%Y-%m-%d %H:%M %Z")
    except (ValueError, TypeError):
        return utc_iso

# Earnings calendar ticker whitelist — only names that reliably move markets.
# Kept small so the calendar block doesn't tempt Gemini to list filler earnings.
# If research explicitly covers a ticker not in this list, the synthesis prompt
# allows including it from research context.
_MAJOR_TICKERS = {
    # MAG7
    "AAPL", "MSFT", "GOOGL", "GOOG", "AMZN", "META", "NVDA", "TSLA",
    # Top banks (earnings season)
    "JPM", "GS", "MS", "BAC", "C", "WFC",
    # Select bellwethers (known to move the index or represent a sector)
    "NFLX", "TSM", "ASML", "BRK.B", "XOM", "WMT",
    # High-IV options movers (added 2026-06-09 — end-to-end review found
    # the 20-ticker whitelist too narrow for an options-trader audience.
    # These names carry 20-30% earnings IV and large options volume; the
    # room actively trades them. Without them, research mentions of e.g.
    # CRWD leak into INSIGHTS while the structured earnings calendar
    # stays silent on the date.)
    "AMD", "AVGO", "QCOM", "MU", "SMCI", "ARM", "MRVL",     # semis beyond NVDA/TSM
    "CRWD", "PANW", "PLTR", "SNOW", "NET", "DDOG",          # high-IV software/security
    "CRM", "ADBE", "ORCL", "NOW", "INTU",                   # enterprise software
    "COIN", "HOOD", "MSTR", "MARA",                         # crypto-adjacent equities
    "LLY", "UNH",                                            # healthcare index movers
    "COST", "HD", "TGT",                                     # consumer bellwethers
    "DELL", "UBER", "SHOP", "ROKU",                          # other high-IV movers
}


# HTTP status of the most recent _fetch_json failure (None on success
# or non-HTTP errors). Lets callers distinguish a 403 entitlement block
# (back off — it won't fix itself this hour) from transient errors
# (retry next cycle). Module-global because _fetch_json's None-on-error
# contract is baked into every fetcher + smoke; widening the return
# type would churn all of them.
_LAST_HTTP_ERROR_CODE: int | None = None


def _fetch_json(url: str, timeout: float = 8.0) -> list | dict | None:
    global _LAST_HTTP_ERROR_CODE
    _LAST_HTTP_ERROR_CODE = None
    req = urllib.request.Request(url, headers={"User-Agent": "MarketPulseBot/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        _LAST_HTTP_ERROR_CODE = e.code
        log.warning(f"Finnhub fetch failed: {e}")
        return None
    except Exception as e:
        log.warning(f"Finnhub fetch failed: {e}")
        return None


def fetch_news_snapshot(since_hours: int = 48) -> str:
    """Return a human-readable digest of recent market news for the prompt.

    Every story the one request returns inside the window goes in (Finnhub
    sends at most 100, about a day of news). It was cut to the newest 15
    until 2026-12-31, which on a busy night reached back only to 3:25 AM ET:
    the previous afternoon's Fed minutes were 52nd and never reached the
    pulse.

    Returns a string; if no key is set or fetch fails, returns a placeholder.
    """
    key = settings.finnhub_api_key
    if not key:
        return "LIVE NEWS: (no FINNHUB_API_KEY set — research-only mode)"

    # General market news
    url = f"https://finnhub.io/api/v1/news?category=general&token={urllib.parse.quote(key)}"
    data = _fetch_json(url)
    if not data or not isinstance(data, list):
        return "LIVE NEWS: (fetch failed, check key / network)"

    cutoff_ts = (datetime.utcnow() - timedelta(hours=since_hours)).timestamp()
    fresh = [n for n in data if n.get("datetime", 0) >= cutoff_ts]
    # Sort newest first
    fresh.sort(key=lambda n: n.get("datetime", 0), reverse=True)

    if not fresh:
        return f"LIVE NEWS (last {since_hours}h): no fresh stories from Finnhub."

    lines = [f"LIVE MARKET NEWS (last {since_hours}h from Finnhub, newest first):"]
    for n in fresh:
        ts_utc = datetime.utcfromtimestamp(n.get("datetime", 0))
        ts = ts_utc.replace(tzinfo=pytz.UTC).astimezone(_ET).strftime("%Y-%m-%d %H:%M %Z")
        headline = n.get("headline", "").strip()
        source = n.get("source", "").strip()
        summary = (n.get("summary") or "").strip()[:200]
        lines.append(f"  [{ts}] {source}: {headline}")
        # Reuters rows carry the headline again as the summary.
        if summary and _words(summary)[:6] != _words(headline)[:6]:
            lines.append(f"    {summary}")
    return "\n".join(lines)


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def fetch_earnings_calendar(days_ahead: int = 7) -> str:
    """Return a snapshot of major upcoming earnings (next N days) with BMO/AMC flags."""
    key = settings.finnhub_api_key
    if not key:
        return "EARNINGS CALENDAR: (no FINNHUB_API_KEY — dates/BMO-AMC not verified)"

    today = datetime.utcnow().date()
    # Fetch from yesterday so we can catch AMC earnings that released last
    # night (e.g. NFLX Thu AMC checked on Fri → still relevant context).
    start = today - timedelta(days=1)
    end = today + timedelta(days=days_ahead)
    url = (
        f"https://finnhub.io/api/v1/calendar/earnings"
        f"?from={start.isoformat()}&to={end.isoformat()}"
        f"&token={urllib.parse.quote(key)}"
    )
    data = _fetch_json(url)
    if not data or not isinstance(data, dict):
        return "EARNINGS CALENDAR: (fetch failed)"

    items = data.get("earningsCalendar", []) or []
    # Filter to tickers we care about
    filtered = [
        e for e in items
        if e.get("symbol", "").upper() in _MAJOR_TICKERS
    ]
    # Sort by date
    filtered.sort(key=lambda e: (e.get("date", ""), e.get("symbol", "")))

    if not filtered:
        return f"EARNINGS CALENDAR (next {days_ahead}d): no major tickers reporting."

    today_date = datetime.utcnow().date()
    now_utc = datetime.utcnow()
    reported_lines = []
    upcoming_lines = []
    # Finnhub `hour` field: "bmo" = before market open, "amc" = after market close, "dmh" = during, "" = unknown
    for e in filtered:
        sym = e.get("symbol", "?")
        date_str = e.get("date", "?")
        hour = (e.get("hour") or "").lower()
        timing = {"bmo": "BMO", "amc": "AMC", "dmh": "intraday"}.get(hour, "timing TBD")
        eps_est = e.get("epsEstimate")
        rev_est = e.get("revenueEstimate")
        eps_actual = e.get("epsActual")
        rev_actual = e.get("revenueActual")

        # Determine release status
        try:
            ev_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            ev_date = None

        already_reported = (
            eps_actual is not None
            or rev_actual is not None
            or (ev_date and ev_date < today_date)
            or (ev_date == today_date and hour == "bmo" and now_utc.hour >= 14)
            or (ev_date == today_date and hour == "amc" and now_utc.hour >= 21)
        )

        # Sanity guard on Finnhub's figures. Until 2026-12-18 an EPS
        # above 15 dropped the row. That bound was written on 2026-06-18,
        # when MU's estimate of $20.69 was taken for garbage: it was
        # Micron's real consensus (reported $25.11 on 06-24), and the bound
        # then hid Micron's actual print of 12-17 ($39.93 and $63.61B, the
        # 8-K's figures) from the 12-18 pulse. A fixed EPS limit goes stale
        # as earnings grow, so EPS is now suspect only when it is not a
        # number, or when the reported figure and its estimate are more
        # than 3x apart in size (a scale slip; a sign flip is a real
        # surprise and stays). Revenue had the same kind of fixed limit
        # ($200B a quarter), which Amazon's Q4 crossed in 2025. A revenue
        # is now suspect when it is not a positive number, when it is over
        # $1T (no company reports that much; a figure in a home currency
        # such as Taiwan dollars can be), or when the reported figure and
        # its estimate are more than 3x apart.
        def _num(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        def _bad_eps(v):
            return v is not None and _num(v) is None

        def _bad_rev(v):
            f = _num(v)
            return v is not None and (f is None or not (0 < f / 1e9 <= 1000))

        def _far(actual, est):
            a, e = _num(actual), _num(est)
            if a is None or e is None or abs(a) < 0.5 or abs(e) < 0.5:
                return False
            return not (1 / 3 <= abs(a) / abs(e) <= 3)

        # If EITHER number on a row is suspect, the whole row is dropped
        # rather than shipping the good-looking half of a bad row.
        row_suspect = (
            _bad_eps(eps_actual) or _bad_rev(rev_actual)
            or _bad_eps(eps_est) or _bad_rev(rev_est)
            or _far(eps_actual, eps_est) or _far(rev_actual, rev_est)
        )
        if row_suspect:
            log.warning(
                f"earnings calendar: implausible figures for {sym} "
                f"(eps_est={eps_est}, rev_est={rev_est}, eps_act={eps_actual}, "
                f"rev_act={rev_actual}) — dropping estimates (bad Finnhub data)"
            )

        extra = []
        if not row_suspect:
            if eps_actual is not None:
                extra.append(f"EPS ACTUAL ${eps_actual}")
            if rev_actual is not None:
                extra.append(f"Rev ACTUAL ${rev_actual/1e9:.2f}B")
            if eps_est is not None and eps_actual is None:
                extra.append(f"EPS est ${eps_est}")
            if rev_est is not None and rev_actual is None:
                extra.append(f"Rev est ${rev_est/1e9:.2f}B")
        extra_str = f" ({', '.join(extra)})" if extra else ""
        row = f"  {date_str} {sym} — {timing}{extra_str}"

        if already_reported:
            reported_lines.append(row)
        else:
            upcoming_lines.append(row)

    out = []
    if reported_lines:
        out.append("EARNINGS ALREADY REPORTED (belongs in RECAP, NEVER in WHAT TO WATCH):")
        out.extend(reported_lines)
    if upcoming_lines:
        if out:
            out.append("")
        out.append("EARNINGS STILL UPCOMING (belongs in WHAT TO WATCH):")
        out.extend(upcoming_lines)
    if not out:
        return "EARNINGS CALENDAR: no major tickers in window."
    return "\n".join(out)


def fetch_earnings_date_for_symbol(symbol: str, timeout: float = 8.0) -> dict | None:
    """Earnings dates for ONE symbol via Finnhub's earnings calendar.

    Added 2026-06-10 for the /ask `lookup_earnings_date` tool — the
    pulse's earnings block is whitelist-filtered (noise control), so
    /ask had NO source for "when does GEO report next" on non-whitelist
    tickers and the model dodged the question with adjacent facts.
    A user naming a specific ticker IS the filter; no whitelist here.

    Queries a -30d…+120d window so both the NEXT upcoming report and
    the LAST reported one come back. Returns:
      {"symbol", "next": {date, hour, eps_estimate, revenue_estimate} | None,
       "last": {date, hour, eps_actual, eps_estimate} | None}
    or None on fetch failure (caller distinguishes failure from
    no-data so the model can fall back to Google).
    """
    key = settings.finnhub_api_key
    if not key or not symbol:
        return None
    sym = symbol.strip().upper()
    today = datetime.utcnow().date()
    start = today - timedelta(days=30)
    end = today + timedelta(days=120)
    url = (
        f"https://finnhub.io/api/v1/calendar/earnings"
        f"?from={start.isoformat()}&to={end.isoformat()}"
        f"&symbol={urllib.parse.quote(sym)}"
        f"&token={urllib.parse.quote(key)}"
    )
    data = _fetch_json(url, timeout=timeout)
    if not data or not isinstance(data, dict):
        return None
    items = [e for e in (data.get("earningsCalendar") or [])
             if (e.get("symbol") or "").upper() == sym]
    items.sort(key=lambda e: e.get("date", ""))

    today_iso = today.isoformat()
    upcoming = [e for e in items
                if (e.get("date") or "") >= today_iso
                and e.get("epsActual") is None]
    reported = [e for e in items
                if (e.get("date") or "") < today_iso
                or e.get("epsActual") is not None]

    def _fmt_next(e: dict) -> dict:
        hour = (e.get("hour") or "").lower()
        return {
            "date": e.get("date"),
            "timing": {"bmo": "before market open",
                       "amc": "after market close",
                       "dmh": "during market hours"}.get(hour, "timing TBD"),
            "eps_estimate": e.get("epsEstimate"),
            "revenue_estimate": e.get("revenueEstimate"),
        }

    def _fmt_last(e: dict) -> dict:
        return {
            "date": e.get("date"),
            "eps_actual": e.get("epsActual"),
            "eps_estimate": e.get("epsEstimate"),
            # read by the snapshot for a report Yahoo has not posted the
            # revenue of yet (report/ticker_snapshot.py, 2026-11-13)
            "revenue_actual": e.get("revenueActual"),
        }

    return {
        "symbol": sym,
        "next": _fmt_next(upcoming[0]) if upcoming else None,
        "last": _fmt_last(reported[-1]) if reported else None,
    }


# ─── Economic calendar source layer ──────────────────────────────────
# 2026-06-11: Finnhub's /calendar/economic endpoint started returning
# 403 ("You don't have access to this resource") — the endpoint moved
# behind a paid entitlement while earnings + news endpoints stayed on
# the free tier. That morning's pulse shipped with "(fetch failed)" and
# mis-dated the ECB decision to "next week" when it was THE SAME DAY.
# Fix: ForexFactory's public weekly calendar JSON as a fallback source.
# Finnhub is still tried first so access self-heals if the entitlement
# comes back. FF caveats vs Finnhub:
#   - this-week coverage only (Sun–Sat; lastweek/nextweek feeds 404)
#   - NO released ACTUAL values (schedule + forecast + previous only)
# Both consumers (pulse text block + /ask structured tool) read through
# this layer, so the cross-product consistency guarantee survives the
# source switch.

_FF_CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

# FF titles → Finnhub-style names the existing Tier-1 keyword whitelist
# already matches. Only renames where FF's name would otherwise slip
# through the filter; CPI/PPI/GDP/retail-sales/ISM titles match as-is.
_FF_TITLE_RENAMES = {
    "non-farm employment change": "Non Farm Payrolls",
    "main refinancing rate": "ECB Interest Rate Decision",
    "official bank rate": "BoE Interest Rate Decision",
    "boj policy rate": "BoJ Interest Rate Decision",
    "federal funds rate": "FOMC Interest Rate Decision",
}

_FF_COUNTRY_MAP = {"USD": "US", "EUR": "EU", "GBP": "GB", "JPY": "JP"}


class EconomicCalendarUnavailable(RuntimeError):
    """Both Finnhub and the ForexFactory fallback failed. Callers must
    surface 'feed down', NOT 'no events found' — during the 2026-06-11
    outage the empty-list contract made /ask claim no Tier-1 events
    existed, which reads as a fact about the calendar instead of a fact
    about the feed."""


def _parse_ff_value(raw) -> tuple[float | None, str]:
    """Parse FF string values like '0.3%', '220K', '46.1', '<0.5%'.

    Returns (number, unit_suffix); (None, '') when empty/unparseable.
    """
    import re as _re
    s = str(raw or "").strip().lstrip("<>").strip()
    m = _re.match(r"^(-?\d+(?:\.\d+)?)\s*([%KMBT]?)$", s)
    if not m:
        return None, ""
    return float(m.group(1)), m.group(2)


# FF rate-limits burst requests (observed 2026-06-11: third hit within
# ~2s returned 429). It's a weekly file — cache the normalized rows for
# 10 minutes, and serve stale-on-error for up to 6h so a transient 429
# never escalates to "ALL calendar sources failed".
_FF_CACHE: dict = {"at": None, "rows": None}
_FF_CACHE_TTL_S = 600
_FF_CACHE_STALE_OK_S = 6 * 3600


def _ff_disk_path():
    """Last good copy of the weekly feed, on the /data volume so it
    survives the redeploys that empty _FF_CACHE (2026-09-26)."""
    from pathlib import Path
    return Path(settings.db_path).resolve().parent / "ff_calendar_thisweek.json"


def _ff_save_disk(data: list) -> None:
    import os as _os
    import threading as _th
    tmp = None
    try:
        p = _ff_disk_path()
        # per-writer temp name: the pulse context, the /ask tool and the
        # warm job can all fetch at once, and a shared .tmp let one
        # writer truncate the file another was renaming into place
        tmp = p.with_name(f"{p.name}.{_os.getpid()}.{_th.get_ident()}.tmp")
        tmp.write_text(json.dumps({"fetched_at": datetime.utcnow().isoformat(),
                                   "data": data}), encoding="utf-8")
        tmp.replace(p)
    except Exception as e:
        log.warning(f"ForexFactory disk copy not saved: {e}")
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _ff_load_disk() -> list | None:
    """The saved feed, only while it still reaches today (ET). The feed
    is one Sunday-to-Saturday week, so last week's copy would answer
    this week's dates with an empty list, which reads as a quiet day."""
    try:
        doc = json.loads(_ff_disk_path().read_text(encoding="utf-8"))
        data = doc.get("data")
    except Exception:
        return None
    if not isinstance(data, list) or not data:
        return None
    dates = {_et_date(_ff_time_utc(e)) for e in data if isinstance(e, dict)}
    dates.discard("")
    from zoneinfo import ZoneInfo
    today_et = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    if not dates or max(dates) < today_et:
        return None
    return data


def _ff_time_utc(e: dict) -> str:
    try:
        dt = datetime.fromisoformat(e.get("date") or "")
        return dt.astimezone(pytz.UTC).strftime("%Y-%m-%dT%H:%M:%S")
    except (ValueError, TypeError):
        return ""


def _normalize_ff(data: list) -> list[dict]:
    out: list[dict] = []
    for e in data:
        if not isinstance(e, dict):
            continue
        title = (e.get("title") or "").strip()
        if not title:
            continue
        event = _FF_TITLE_RENAMES.get(title.lower(), title)
        raw_country = (e.get("country") or "").strip()
        country = _FF_COUNTRY_MAP.get(raw_country, raw_country)
        # FF date carries a UTC offset ("2026-06-11T08:30:00-04:00");
        # Finnhub's `time` is naive UTC ("2026-06-11 12:30:00"-ish).
        time_utc = _ff_time_utc(e)
        estimate, unit_a = _parse_ff_value(e.get("forecast"))
        prev, unit_b = _parse_ff_value(e.get("previous"))
        impact = (e.get("impact") or "").strip().lower()
        if impact not in ("high", "medium", "low"):
            impact = "low"  # "Holiday" and other non-ratings
        out.append({
            "event": event,
            "country": country,
            "time": time_utc,
            "impact": impact,
            "estimate": estimate,
            "prev": prev,
            "actual": None,  # FF feed carries no released actuals
            "unit": unit_a or unit_b,
            "source": "forexfactory",
        })
    return out


def _fetch_ff_economic_events() -> list[dict]:
    """Fetch ForexFactory's weekly calendar, normalized to the Finnhub
    economicCalendar event shape so downstream filtering/formatting is
    source-agnostic. Cached 10 min in memory (stale-tolerated 6h on
    fetch failure), then the disk copy while it still covers today.
    Empty list when none of those has data.

    The disk copy exists because the feed answers 429 readily (a single
    probe from the worker drew one on 2026-09-26) and the in-memory cache
    is empty after every deploy: the Monday 9/28 sheet shipped its
    economic block as "unavailable tonight"."""
    now = datetime.utcnow()
    cached_at, cached_rows = _FF_CACHE["at"], _FF_CACHE["rows"]
    if cached_rows is not None and cached_at is not None:
        if (now - cached_at).total_seconds() < _FF_CACHE_TTL_S:
            return cached_rows
    data = _fetch_json(_FF_CALENDAR_URL)
    if not data or not isinstance(data, list):
        if (cached_rows is not None and cached_at is not None
                and (now - cached_at).total_seconds() < _FF_CACHE_STALE_OK_S):
            log.warning(
                "ForexFactory fetch failed — serving cached calendar "
                f"rows from {cached_at:%H:%M} UTC"
            )
            return cached_rows
        disk = _ff_load_disk()
        if disk:
            log.warning("ForexFactory fetch failed — serving the disk copy")
            out = _normalize_ff(disk)
            # short TTL: retry the live feed on the next call
            _FF_CACHE["at"] = now - timedelta(seconds=_FF_CACHE_TTL_S - 60)
            _FF_CACHE["rows"] = out
            return out
        return []
    _ff_save_disk(data)
    out = _normalize_ff(data)
    _FF_CACHE["at"] = now
    _FF_CACHE["rows"] = out
    return out


def warm_ff_feed() -> int:
    """Hourly refresh so the disk copy is current before the 3 PM
    calendar post needs it. One request an hour. Returns row count."""
    if _FF_CACHE["at"] is not None:
        # expire the fresh window but keep the stale-on-error fallback
        _FF_CACHE["at"] = min(
            _FF_CACHE["at"],
            datetime.utcnow() - timedelta(seconds=_FF_CACHE_TTL_S))
    return len(_fetch_ff_economic_events())


# Circuit breaker for Finnhub's /calendar/economic 403. A 403 is an
# entitlement block (endpoint moved behind a paid tier 2026-06-11) —
# it will not clear in the next 15-minute cycle, so probing every call
# just burns a doomed request and a warning line per dump. After a 403
# we skip Finnhub for 12h, then probe again — so if the entitlement
# ever comes back, the richer source (with actuals) resumes within a
# day with zero code changes. Transient failures (429/5xx/timeouts) do
# NOT trip the breaker; they retry on the next call as before.
_FINNHUB_ECON_BLOCK: dict = {"until": None}
_FINNHUB_ECON_BLOCK_HOURS = 12


def _fetch_economic_events_raw(start, end, patient: bool = False) -> tuple[list[dict], str]:
    """Fetch raw economic events for [start, end] (date objects).

    Finnhub first (full window, has actuals); ForexFactory this-week
    fallback when Finnhub is inaccessible or no key is set. Returns
    (events, source_label). Raises EconomicCalendarUnavailable when
    BOTH sources fail — callers must distinguish feed-down from
    legitimately-empty.
    """
    key = settings.finnhub_api_key
    blocked_until = _FINNHUB_ECON_BLOCK["until"]
    finnhub_blocked = (
        blocked_until is not None and datetime.utcnow() < blocked_until
    )
    if key and not finnhub_blocked:
        url = (
            f"https://finnhub.io/api/v1/calendar/economic"
            f"?from={start.isoformat()}&to={end.isoformat()}"
            f"&token={urllib.parse.quote(key)}"
        )
        data = _fetch_json(url)
        if data and isinstance(data, dict):
            items = data.get("economicCalendar", []) or []
            for e in items:
                e.setdefault("source", "finnhub")
            _FINNHUB_ECON_BLOCK["until"] = None
            return items, "finnhub"
        if _LAST_HTTP_ERROR_CODE == 403:
            _FINNHUB_ECON_BLOCK["until"] = (
                datetime.utcnow() + timedelta(hours=_FINNHUB_ECON_BLOCK_HOURS)
            )
            log.warning(
                f"Finnhub economic calendar 403 (entitlement block) — "
                f"skipping Finnhub for {_FINNHUB_ECON_BLOCK_HOURS}h, "
                f"using ForexFactory fallback; will re-probe after "
                f"{_FINNHUB_ECON_BLOCK['until']:%Y-%m-%d %H:%M} UTC"
            )
        else:
            log.warning(
                "Finnhub economic calendar unavailable (transient) — "
                "falling back to ForexFactory weekly feed this cycle"
            )
    start_iso, end_iso = start.isoformat(), end.isoformat()
    ff = _fetch_ff_economic_events()
    kept = [
        e for e in ff
        if e.get("time") and start_iso <= e["time"][:10] <= end_iso
    ]

    # FRED layer (2026-06-13, key-optional): extends the schedule
    # horizon beyond FF's this-calendar-week window and fills released
    # actual values that FF never carries. FRED rows are only added for
    # dates OUTSIDE the FF feed's coverage so the two sources never
    # produce duplicate rows for the same print — FF wins inside its
    # window because it has consensus + exact intraday times.
    fred_added = 0
    try:
        from report import fred_data as _fred
        ff_dates = {e["time"][:10] for e in ff if e.get("time")}
        ff_max = max(ff_dates) if ff_dates else ""
        for row in _fred.fetch_fred_release_schedule(patient=patient):
            d = (row.get("time") or "")[:10]
            if not d or not (start_iso <= d <= end_iso):
                continue
            if ff_max and d <= ff_max:
                continue  # inside FF's covered horizon — FF is source
            kept.append(row)
            fred_added += 1
        # FRED's schedule has no FOMC or ISM dates: the agencies' published
        # dates fill them on the same days (2026-10-26 audit R3, "when is
        # fomc" answered from a search with the feed down). They extend a
        # live schedule, the way fetch_us_major_releases_from_fred does: with
        # FRED off, or nothing else served, they must not make a dead feed
        # look available.
        _d = start
        while settings.fred_api_key and kept and _d <= end:
            if not (ff_max and _d.isoformat() <= ff_max):
                kept.extend(_official_releases_for(_d.isoformat()))
            _d += timedelta(days=1)
        # The agency first (BLS carries the print within a minute of
        # 8:30; FRED lags by hours, 2026-09-11), then FRED for the rest.
        try:
            from report import print_watch as _pw
            kept = _pw.enrich_rows_with_agency_actuals(kept)
        except Exception as e:
            log.warning(f"agency actuals layer failed (non-fatal): {e}")
        # The pulse's context waits for one retry of a released series
        # (patient); /ask does not (2026-12-17).
        kept = _fred.enrich_rows_with_fred_actuals(kept, patient=patient)
    except Exception as e:
        log.warning(f"FRED calendar layer failed (non-fatal): {e}")

    # The BoE's, the ECB's and (2026-12-18) the BoJ's decided rate, read from each bank's release
    # (2026-12-17: ForexFactory carries no actuals, and that morning's pulse
    # listed both decisions with only the forecasts). The pulse's context
    # only: /ask's calendar lookup has an 8-second budget.
    if patient:
        try:
            from report import cb_decisions as _cb
            kept = _cb.enrich_rows_with_cb_actuals(kept)
        except Exception as e:
            log.warning(f"central bank decision layer failed (non-fatal): {e}")

    if kept:
        kept.sort(key=lambda e: e.get("time", ""))
        return kept, ("forexfactory+fred" if fred_added else "forexfactory")
    raise EconomicCalendarUnavailable(
        "Finnhub economic calendar inaccessible and ForexFactory "
        "fallback failed"
    )


_RELEASED_ROW_RE = re.compile(
    r"^\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}) (E[SD]T)\s*\|\s*\[([A-Z]{2})\]\s*\|\s*([^|]+?)\s*\|(.*)$")


def released_without_actual(cal_text: str, now_utc: datetime,
                            min_age_min: int = 45) -> list[str]:
    """High-impact rows of the context's calendar text that are marked
    released and carry no actual, at least `min_age_min` old, as
    "[US] Retail Sales m/m (Wed Dec 16 8:30 AM ET)".

    The pulse's draft check can only ask whether an actual it has was
    written; a row with none passes it, and the 12-16 and 12-17 pulses
    went out with retail sales, the BoE's and the ECB's decisions as
    released with only the forecasts. The age allows for the sources'
    own lag (FRED posts within the hour)."""
    out: list[str] = []
    for line in (cal_text or "").splitlines():
        if PRINTED_TODAY_MARKER not in line and PRINTED_EARLIER_MARKER not in line:
            continue
        m = _RELEASED_ROW_RE.match(line)
        if not m or "impact=high" not in m.group(5):
            continue
        try:
            et = _ET.localize(datetime.strptime(m.group(1), "%Y-%m-%d %H:%M"))
        except ValueError:
            continue
        released_utc = et.astimezone(pytz.UTC).replace(tzinfo=None)
        if (now_utc - released_utc).total_seconds() < min_age_min * 60:
            continue
        when = et.strftime("%a %b %-d %-I:%M %p")
        out.append(f"[{m.group(3)}] {m.group(4)} ({when} ET)")
    return out


def fetch_economic_calendar_structured(
    query: str | None = None,
    days_window: int = 14,
) -> list[dict]:
    """Return Tier-1 economic events as structured rows for the /ask
    `lookup_economic_calendar` tool.

    Same Finnhub source + same Tier-1 whitelist as `fetch_economic_calendar`
    above — pulse and /ask end up reading from the same canonical data,
    so any answer the bot gives via /ask matches the pulse's numbers.
    This closes the 2026-06-05 NFP cross-source conflict (pulse said 120k
    ADP, /ask said 172k BLS via Google grounding) and the recurring
    macro-print fabrication family.

    Args:
      query: optional case-insensitive substring to match against the
             event name (e.g. "CPI", "NFP", "ECB", "May payrolls").
             When omitted, returns all Tier-1 events in the window.
      days_window: ±days from today to include (default 14 — covers
             "what's this week" and "what was last week's print").

    Returns: list[dict], one per event, with keys:
      - event              : str (Finnhub event name, e.g. "CPI YoY")
      - country            : str ("US" / "ECB" / "JP" / "GB")
      - scheduled_iso_utc  : str (ISO datetime, e.g. "2026-06-10T12:30:00")
      - scheduled_et_human : str (human ET, e.g. "06-10 08:30 ET")
      - impact             : str ("high" / "medium" / "low")
      - consensus          : float | None — Finnhub `estimate` field
      - prev               : float | None — last reading
      - actual             : float | None — released value, None if
                             still scheduled
      - unit               : str (e.g. "%", "K", "")
      - status             : "released" | "scheduled" | "past_no_data"
      - source             : "finnhub" | "forexfactory" (fallback —
                             this-week coverage only, no actuals)

    Empty list = sources reachable, nothing matched. Raises
    EconomicCalendarUnavailable when BOTH Finnhub and the ForexFactory
    fallback fail — the /ask executor catches it and tells the model
    the FEED is down (so it doesn't claim "no such event exists").
    """
    today = datetime.utcnow().date()

    start = today - timedelta(days=days_window)
    end = today + timedelta(days=days_window)
    items, _source = _fetch_economic_events_raw(start, end)
    from world_context import FED_SPEAKER_KEYWORDS
    TIER1_KEYWORDS = [
        *FED_SPEAKER_KEYWORDS,
        "cpi", "core cpi",
        "pce", "core pce",
        # Both spellings: Finnhub uses "Non Farm Payrolls" (spaced) for the
        # high-impact headline BLS Establishment series; "Nonfarm Payrolls
        # Private" (compound) for the low-impact BLS Private subseries.
        # Without the spaced spelling, the headline event was being silently
        # dropped — caused the 2026-06-05 RECAP to report 120k Private
        # instead of 172k headline.
        "nonfarm payroll", "non farm payroll",
        "employment situation", "unemployment rate",
        "gdp ",
        "retail sales",
        "ism manufacturing", "ism services", "ism non-manufacturing",
        "ppi ",
        "ecb rate decision", "ecb interest rate",
        "boj rate decision", "boj interest rate",
        "boe rate decision", "boe interest rate",
    ]

    def _is_tier1(evt: dict) -> bool:
        name = (evt.get("event") or "").lower()
        country = evt.get("country", "")
        if country == "US":
            # Impact filter: drop low-impact subreleases (Government Payrolls,
            # Manufacturing Payrolls, U-6 Unemployment, Nonfarm Payrolls
            # PRIVATE) that share the 8:30 ET BLS window but aren't what
            # traders price off. Keeps high + medium impact only.
            impact = (evt.get("impact") or "").lower()
            if impact not in ("high", "medium"):
                return False
            return any(kw in name for kw in TIER1_KEYWORDS)
        return any(kw in name for kw in ("ecb rate", "boj rate", "boe rate",
                                          "ecb interest", "boj interest", "boe interest"))

    filtered = [e for e in items if _is_tier1(e)]

    # Apply user query filter on top of Tier-1 if provided.
    if query:
        q_lower = query.strip().lower()
        # Expand common trader abbreviations before tokenization — these
        # don't substring-match the spelled-out Finnhub event names.
        # Without this, /ask query="NFP" returns empty because "nfp"
        # doesn't appear in "Non Farm Payrolls".
        QUERY_ALIASES = {
            "nfp": "non farm payroll",
            "ppi": "ppi",
            "ism": "ism",
            "fomc": "fomc",
        }
        if q_lower in QUERY_ALIASES:
            q_lower = QUERY_ALIASES[q_lower]
        # Handle multi-word queries: split on space and require ALL tokens
        # to appear in the event name. "May payrolls" matches "Nonfarm
        # Payrolls" only if both "may"/"payroll" appear; relaxed to
        # any-token-match if strict-AND yields empty.
        q_tokens = [t for t in q_lower.split() if t]
        if q_tokens:
            strict = [
                e for e in filtered
                if all(tok in (e.get("event") or "").lower() for tok in q_tokens)
            ]
            relaxed = [
                e for e in filtered
                if any(tok in (e.get("event") or "").lower() for tok in q_tokens)
            ]
            filtered = strict if strict else relaxed

    filtered.sort(key=lambda e: e.get("time", ""))

    now_utc = datetime.utcnow()
    rows: list[dict] = []
    for e in filtered[:40]:
        sched_iso = (e.get("time") or "")[:19] or None
        actual = e.get("actual")

        status = "scheduled"
        if actual is not None:
            status = "released"
        elif sched_iso:
            try:
                sched_dt = datetime.fromisoformat(sched_iso)
                if sched_dt < now_utc:
                    status = "past_no_data"
            except (ValueError, TypeError):
                pass

        rows.append({
            "event": (e.get("event") or "").strip(),
            "country": e.get("country", ""),
            "scheduled_iso_utc": sched_iso,
            "scheduled_et_human": _utc_to_et(e.get("time", "")),
            "impact": (e.get("impact") or "").lower(),
            "consensus": e.get("estimate"),
            "prev": e.get("prev"),
            "actual": actual,
            "unit": e.get("unit", "") or "",
            "status": status,
            "source": e.get("source", "finnhub"),
            **({"actual_period": e["actual_period"]}
               if e.get("actual_period") else {}),
        })
    return rows


def fetch_economic_calendar(days_ahead: int = 7) -> str:
    """Return upcoming US + major economic releases with actual dates/times/estimates."""
    today = datetime.utcnow().date()
    # Verified event dates from world_context (2026-08-20: three
    # straight pulses dated Jackson Hole a week early off desk prose --
    # symposiums have no calendar-feed row, so this is the ground
    # truth). Appended to EVERY return path, including outages: the
    # dates are static, not fetched.
    from world_context import upcoming_market_events
    _events = upcoming_market_events(today.isoformat(), days_ahead=12)
    _events_block = (
        "\nVERIFIED EVENT DATES (from the organizers, not the feed -- "
        "these dates are authoritative; if a research note implies a "
        "different week, the note is wrong):\n"
        + "\n".join(f"  {e}" for e in _events)
    ) if _events else ""
    # Fetch from yesterday to capture data released overnight that's still context
    start = today - timedelta(days=1)
    end = today + timedelta(days=days_ahead)
    try:
        items, source = _fetch_economic_events_raw(start, end, patient=True)
    except EconomicCalendarUnavailable:
        # Honest outage line — synthesis must NOT date events from stale
        # research notes as if verified (2026-06-11: calendar fetch
        # failed and the pulse dated the same-day ECB decision to
        # "next week" off an older PDF).
        return (
            "ECONOMIC CALENDAR: (ALL calendar sources failed — Finnhub "
            "down and fallback unreachable. Do NOT state specific "
            "release dates/times as verified; if research PDFs "
            "disagree on an event's date, trust only PDFs published "
            "TODAY and say the date is per that bank's note.)"
            + _events_block
        )
    # Whitelist of event name substrings that actually move markets for a US
    # options/crypto trader. Anything else (regional Fed surveys, Fed governor
    # speeches that aren't the chair, minor US data, foreign macro without US
    # read-through) is filtered out so Gemini can't include filler in the pulse.
    # Fed-speaker keywords come from world_context.py — single source of truth
    # for the current chair name; when a new chair is confirmed, edit that
    # file and the filter updates without touching this one.
    from world_context import FED_SPEAKER_KEYWORDS
    TIER1_KEYWORDS = [
        # US macro — headline only (Fed-speaker subset from world_context)
        *FED_SPEAKER_KEYWORDS,
        "cpi", "core cpi",
        "pce", "core pce",
        # Both spellings: Finnhub uses "Non Farm Payrolls" (spaced) for the
        # high-impact headline BLS Establishment series; "Nonfarm Payrolls
        # Private" (compound) for the low-impact BLS Private subseries.
        # Without the spaced spelling, the headline event was silently
        # dropped — caused the 2026-06-05 RECAP to use 120k Private
        # instead of 172k headline.
        "nonfarm payroll", "non farm payroll",
        "employment situation", "unemployment rate",
        "gdp ",
        "retail sales",
        "ism manufacturing", "ism services", "ism non-manufacturing",
        "ppi ",  # PPI headline (user flagged it matters)
        # Major central bank policy meetings only
        "ecb rate decision", "ecb interest rate",
        "boj rate decision", "boj interest rate",
        "boe rate decision", "boe interest rate",
    ]

    def _is_tier1(evt: dict) -> bool:
        name = (evt.get("event") or "").lower()
        # Only US for most; ECB/BOJ/BOE rate decisions pass through from other countries
        country = evt.get("country", "")
        if country == "US":
            # Impact filter: drop low-impact subreleases (Government Payrolls,
            # Manufacturing Payrolls, U-6 Unemployment, Nonfarm Payrolls
            # PRIVATE) that share the 8:30 ET BLS window but aren't what
            # traders price off. Keeps high + medium impact only.
            impact = (evt.get("impact") or "").lower()
            if impact not in ("high", "medium"):
                return False
            return any(kw in name for kw in TIER1_KEYWORDS)
        # Foreign only for top central bank rate decisions
        return any(kw in name for kw in ("ecb rate", "boj rate", "boe rate",
                                         "ecb interest", "boj interest", "boe interest"))

    filtered = [e for e in items if _is_tier1(e)]
    filtered.sort(key=lambda e: e.get("time", ""))

    if not filtered:
        if source.startswith("forexfactory"):
            return (
                "ECONOMIC CALENDAR (fallback feed): no high-impact "
                "releases in the visible window."
            )
        return f"ECONOMIC CALENDAR (next {days_ahead}d): no high-impact releases." + _events_block

    now_utc = datetime.utcnow()
    now_et_date = _utc_to_et(now_utc.strftime("%Y-%m-%d %H:%M"))[:10]
    released_lines = []
    upcoming_lines = []
    for e in filtered[:40]:
        country = e.get("country", "")
        event = e.get("event", "").strip()
        time = _utc_to_et(e.get("time", ""))
        impact = (e.get("impact") or "").lower()
        estimate = e.get("estimate")
        prev = e.get("prev")
        actual = e.get("actual")
        unit = e.get("unit", "")

        is_released = actual is not None
        if not is_released:
            try:
                sched = datetime.fromisoformat(e.get("time", "")[:19])
                if sched < now_utc:
                    is_released = True  # past scheduled time without actual — treat as released (even if no data yet)
            except (ValueError, TypeError):
                pass

        bits = [time, f"[{country}]", event, f"impact={impact}"]
        if actual is not None:
            # actual_period (FRED-enriched rows) names the reference
            # month — "ACTUAL=4.25% (for 2026-05)" — so synthesis can't
            # attach May's print to a June row.
            period = e.get("actual_period")
            suffix = f" (for {period})" if period else ""
            bits.append(f"ACTUAL={actual}{unit}{suffix}")
        elif is_released:
            # Past its scheduled time but the actual hasn't been ingested
            # yet (Finnhub lags releases 30-60 min). Without this marker
            # the row sat under ALREADY RELEASED with only an est= and
            # synthesis had no way to tell "released, number pending"
            # from a data gap — 2026-07-02: the 9 AM pulse framed the
            # 8:30 payrolls print as still upcoming.
            # A release from an earlier day is not "this morning"
            # (2026-12-17: Wednesday's retail sales, still without its
            # figure on Thursday, went out as "the first desk reads are
            # still coming in").
            if (time or "")[:10] == now_et_date:
                bits.append(
                    f"{PRINTED_TODAY_MARKER} (its time has passed: say it was "
                    "scheduled for that time and the figure isn't available "
                    "here yet. NEVER as upcoming, never describe a reaction "
                    "to it, and never use pipeline words like 'propagating' "
                    "in reader prose)"
                )
            else:
                bits.append(
                    f"{PRINTED_EARLIER_MARKER} (it printed on "
                    f"{_weekday_et(time)}, not this morning: say which day "
                    "it printed and that the figure is not in hand, NEVER "
                    "invent the actual, NEVER as upcoming, and never use "
                    "pipeline words like 'ingested' in reader prose)"
                )
        if estimate is not None:
            bits.append(f"est={estimate}{unit}")
        if prev is not None:
            bits.append(f"prev={prev}{unit}")
        row = "  " + " | ".join(bits)

        if is_released:
            released_lines.append(row)
        else:
            upcoming_lines.append(row)

    out = []
    if source == "forexfactory":
        # Degraded-mode banner: the synthesis prompt leans on ACTUAL
        # values for [RELEASED] RECAP treatment — FF doesn't carry them,
        # and FF only covers the current calendar week.
        out.append(
            "ECONOMIC CALENDAR — FALLBACK FEED (Finnhub down; "
            "ForexFactory weekly feed: THIS CALENDAR WEEK ONLY, no "
            "released ACTUAL values — released events below show "
            "schedule + consensus only; pull actual printed values "
            "from research PDFs published after the release):"
        )
    elif source == "forexfactory+fred":
        out.append(
            "ECONOMIC CALENDAR — FALLBACK FEED (Finnhub down; blended "
            "sources): consensus estimates only exist for THIS calendar "
            "week (ForexFactory); dates beyond this week come from the "
            "FRED official release calendar (no consensus posted — say "
            "'no consensus posted yet', do NOT invent one); ACTUAL "
            "values where shown are official FRED numbers and name "
            "their reference month:"
        )
    if released_lines:
        out.append("ECONOMIC EVENTS ALREADY RELEASED (belongs in RECAP, NEVER in WHAT TO WATCH):")
        out.extend(released_lines)
    if upcoming_lines:
        if out:
            out.append("")
        out.append("ECONOMIC EVENTS STILL UPCOMING (belongs in WHAT TO WATCH):")
        out.extend(upcoming_lines)
    if len(out) <= 1:
        return "ECONOMIC CALENDAR: no high-impact releases in window." + _events_block
    return "\n".join(out) + _events_block


# ---------------------------------------------------------------------
# Daily calendar graphic fetchers (2026-08-20). Unlike everything above,
# these return structured rows, not prompt strings — the consumer is
# report/calendar_data.py, not a Gemini prompt.
# ---------------------------------------------------------------------

def fetch_earnings_calendar_all(date_iso: str, to_iso: str | None = None) -> list[dict] | None:
    """Every earnings row for one date (or through `to_iso`), UNFILTERED (the pulse fetcher
    above filters to _MAJOR_TICKERS; the calendar graphic ranks the full
    list by market cap instead). Returns None on fetch failure so the
    caller can distinguish 'feed down' from 'zero earnings today'."""
    key = settings.finnhub_api_key
    if not key:
        return None
    url = (
        f"https://finnhub.io/api/v1/calendar/earnings"
        f"?from={date_iso}&to={to_iso or date_iso}"
        f"&token={urllib.parse.quote(key)}"
    )
    data = _fetch_json(url, timeout=15.0)
    if data is None:
        return None
    return data.get("earningsCalendar", []) or []


_NASDAQ_EARNINGS_URL = "https://api.nasdaq.com/api/calendar/earnings?date={date}"


_NASDAQ_TIME_TO_HOUR = {"time-pre-market": "bmo", "time-after-hours": "amc"}


def fetch_nasdaq_earnings_rows(date_iso: str) -> dict[str, dict] | None:
    """Nasdaq's earnings calendar for one date, symbol -> {"hour":
    'bmo'|'amc'|'', "cap": market cap in $M or 0.0, "name": str}: the
    second source on the report DATE, and the only source for a name
    Finnhub lacks.

    2026-09-14: Finnhub still carried Cracker Barrel before the open on
    Monday 9/14 five days after the company announced Wednesday 9/23,
    and the sheet printed it with a straddle priced on an expiry the
    report was not in. Over 2026-09-01..17, 10 of 175 Finnhub
    confirmed-session names were absent from Nasdaq's list for the same
    date, almost all micro-caps. 2026-09-16: the reverse case. Finnhub
    parked General Mills on an estimated 9/15 while Nasdaq carried the
    announced 9/23, so the date check dropped the estimate and nothing
    ever added the real date. Returns None when the feed is unavailable
    or empty, so the caller keeps Finnhub alone rather than blanking
    the sheet."""
    req = urllib.request.Request(
        _NASDAQ_EARNINGS_URL.format(date=date_iso),
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                 "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
    except Exception as e:
        log.warning(f"Nasdaq earnings calendar fetch failed for {date_iso}: {e}")
        return None
    rows = ((data or {}).get("data") or {}).get("rows") or []
    out: dict[str, dict] = {}
    for r in rows:
        if not isinstance(r, dict) or not r.get("symbol"):
            continue
        sym = str(r.get("symbol")).strip().upper()
        cap_txt = re.sub(r"[^\d.]", "", str(r.get("marketCap") or ""))
        try:
            cap_musd = float(cap_txt) / 1e6 if cap_txt else 0.0
        except ValueError:
            cap_musd = 0.0
        out[sym] = {"hour": _NASDAQ_TIME_TO_HOUR.get(str(r.get("time") or ""), ""),
                    "cap": cap_musd,
                    "name": str(r.get("name") or "").strip()}
    return out or None


_FX_CACHE: dict[str, float | None] = {}


def _usd_per(currency: str) -> float | None:
    """US dollars per one unit of `currency`, from Yahoo's FX chart
    (e.g. TWDUSD=X). Cached for the process; None when unavailable."""
    cur = (currency or "").upper()
    if cur == "USD":
        return 1.0
    if cur in _FX_CACHE:
        return _FX_CACHE[cur]
    rate = None
    try:
        from report.market_data import _fetch_yahoo_extended_hours
        q = _fetch_yahoo_extended_hours(f"{cur}USD=X") or {}
        v = q.get("regular_close") or q.get("last_price")
        rate = float(v) if v and float(v) > 0 else None
    except Exception:
        rate = None
    _FX_CACHE[cur] = rate
    return rate


def fetch_symbol_profiles(
    symbols: list[str], pace_seconds: float = 1.1
) -> dict:
    """symbol -> {'cap': musd_float, 'name': str, 'logo': str} via
    Finnhub profile2, paced under the free 60/min limit. A symbol with
    no profile (fresh IPO, delisting, bogus) returns cap 0 so it sorts
    last but is still shown. Verified 2026-08-20: unknown symbols are
    HTTP 200 + {}, and a 40-call paced run was 40/40.

    `logo` is a URL and comes free with this response — the calendar's
    row logos add NO Finnhub calls on top of the cap fetch. It is ''
    when Finnhub has no logo, which is common enough that the renderer
    must treat a missing logo as normal rather than exceptional."""
    import time as _time
    key = settings.finnhub_api_key
    out: dict = {}
    if not key:
        return out
    for i, sym in enumerate(symbols):
        url = (
            f"https://finnhub.io/api/v1/stock/profile2"
            f"?symbol={urllib.parse.quote(sym)}"
            f"&token={urllib.parse.quote(key)}"
        )
        p = _fetch_json(url) or {}
        cap = float(p.get("marketCapitalization") or 0.0)
        cur = str(p.get("currency") or "USD").upper()
        if cap and cur != "USD":
            # profile2 reports the cap in the company's own currency (TSM in
            # Taiwan dollars read as a $64.6T company, 2026-10-18 audit C1).
            # Unconvertible means unknown, stored as 0 like a failed lookup.
            rate = _usd_per(cur)
            cap = cap * rate if rate else 0.0
        out[sym] = {
            "cap": cap,
            "name": (p.get("name") or sym),
            "logo": (p.get("logo") or "").strip(),
        }
        if i < len(symbols) - 1:
            _time.sleep(pace_seconds)
    return out


def _et_date(utc_iso: str) -> str:
    """UTC ISO timestamp -> its calendar date in America/New_York."""
    if not utc_iso:
        return ""
    try:
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo
        dt = datetime.fromisoformat(str(utc_iso).replace("Z", ""))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    except Exception:
        # Unparseable stamps fall back to the raw prefix rather than
        # silently dropping the event.
        return str(utc_iso)[:10]


def ff_feed_covers(date_iso: str) -> bool | None:
    """Whether the ForexFactory this-week feed reaches `date_iso`, or
    None when the feed is down. It spans one Sunday-to-Saturday week
    and the next-week feed 404s, so Friday's 3 PM sheet for Monday asks
    about a date the feed cannot know (2026-09-25)."""
    try:
        events = _fetch_ff_economic_events()
    except Exception:
        return None
    dates = {_et_date(e.get("time") or "") for e in events or [] if e.get("time")}
    dates.discard("")
    if not dates:
        return None
    return date_iso <= max(dates)


def _scheduled_row(date_iso: str, hhmm_et: str, event: str) -> dict:
    """One FF-shaped row for a release at `hhmm_et` New York time."""
    local = _ET.localize(datetime.strptime(f"{date_iso} {hhmm_et}", "%Y-%m-%d %H:%M"))
    return {"event": event, "country": "US",
            "time": local.astimezone(pytz.UTC).strftime("%Y-%m-%dT%H:%M:%S"),
            "impact": "high", "estimate": None, "prev": None, "actual": None,
            "unit": "", "source": "official"}


def _official_releases_for(date_iso: str) -> list[dict]:
    """The scheduled releases for `date_iso` that FRED's schedule does
    not carry (the ISM reports, the FOMC decision), from the agencies'
    published dates in world_context."""
    from world_context import OFFICIAL_RELEASES, OFFICIAL_RELEASES_NOT_ON_FRED
    return [_scheduled_row(date_iso, *OFFICIAL_RELEASES_NOT_ON_FRED[k])
            for k in OFFICIAL_RELEASES.get(date_iso, ())
            if k in OFFICIAL_RELEASES_NOT_ON_FRED]


# The agencies' schedule by key: the short name the sheet prints, and the
# fred_data release whose calendar name and 8:30 time the row takes (None:
# the key is in OFFICIAL_RELEASES_NOT_ON_FRED, with its own name and time).
_OFFICIAL_KEYS = (("cpi", "CPI", "consumer price index"), ("jobs", "jobs", "employment situation"),
                  ("ppi", "PPI", "producer price index"), ("pce", "PCE", "personal income and outlays"),
                  ("fomc", "FOMC", None), ("ism_manufacturing", "ISM", None), ("ism_services", "ISM", None))


def official_major_releases(date_iso: str) -> tuple[list[dict], list[str]] | None:
    """(rows, names) from the agencies' own published schedule
    (world_context.OFFICIAL_RELEASES), with no request to anyone: the
    releases it lists for `date_iso` in the ForexFactory row shape, and the
    short names of the releases it lists at all in that year (ISM's 2027
    dates are not in it). None when the date is outside the table: it
    cannot say nothing is due then.

    2026-12-13, audit run 17 C1: Friday's sheet for Monday is past the
    ForexFactory week, FRED was its only other source, and on three of five
    Fridays FRED did not answer, so the sheet read "unavailable tonight"."""
    from world_context import OFFICIAL_RELEASES, OFFICIAL_RELEASES_NOT_ON_FRED
    from report.fred_data import _RELEASE_EVENT_MAP, _RELEASE_TIME_ET
    if not OFFICIAL_RELEASES or not (min(OFFICIAL_RELEASES) <= date_iso <= max(OFFICIAL_RELEASES)):
        return None
    year = {k for d, keys in OFFICIAL_RELEASES.items() if d[:4] == date_iso[:4] for k in keys}
    names: list[str] = []
    for key, short, _ in _OFFICIAL_KEYS:
        if key in year and short not in names:
            names.append(short)
    rows = []
    for key, _, fred_name in _OFFICIAL_KEYS:
        if key not in OFFICIAL_RELEASES.get(date_iso, ()):
            continue
        hhmm, event = ((_RELEASE_TIME_ET, _RELEASE_EVENT_MAP[fred_name]) if fred_name
                       else OFFICIAL_RELEASES_NOT_ON_FRED[key])
        rows.append(_scheduled_row(date_iso, hhmm, event))
    return sorted(rows, key=lambda r: r["time"]), names


def fetch_us_major_releases_from_fred(date_iso: str) -> list[dict] | None:
    """The Tier-1 releases scheduled for `date_iso`, in the ForexFactory
    row shape, for dates the FF feed does not reach yet or cannot serve:
    FRED's schedule (CPI, jobs, GDP, retail sales, PPI, PCE; all 8:30
    ET) plus the published ISM and FOMC dates.

    None when FRED cannot answer (no key, or no schedule ever fetched),
    so the sheet says "unavailable" rather than asserting that nothing
    major is due (2026-09-25 review)."""
    try:
        from report import fred_data as _fred
        from config import settings as _s
        if not _s.fred_api_key:
            return None
        rows = _fred.fetch_fred_release_schedule()
        if not rows and _fred._SCHEDULE_CACHE.get("rows") is None:
            return None
        day = [r for r in rows if _et_date(r.get("time") or "") == date_iso]
        return sorted(day + _official_releases_for(date_iso), key=lambda r: r["time"])
    except Exception as e:
        log.warning(f"FRED schedule for {date_iso} unavailable: {e}")
        return None


def fetch_us_econ_events_for_date(date_iso: str) -> list[dict] | None:
    """ALL US economic events for one date (every impact tier), from the
    ForexFactory feed the pulse already uses. Rows: {'event', 'time'
    (UTC ISO), 'impact', 'estimate', 'prev'}. None = feed down (vs []
    = genuinely quiet day).

    No impact filter, by owner call 2026-08-20: a quiet Thursday has
    only 4 US rows total and the reference sheet included low-impact
    items (EIA nat gas); the US-only filter is what keeps the block
    small."""
    try:
        events = _fetch_ff_economic_events()
    except Exception as e:
        log.warning(f"FF econ fetch failed for calendar graphic: {e}")
        return None
    if not events:
        return None
    out = []
    for e in events:
        if (e.get("country") or "").upper() not in ("US", "USD"):
            continue
        # Filter by the event's ET DATE, not the UTC date string.
        # The feed stamps UTC, and the sheet is an ET document: an 8 PM
        # ET Fed speaker is 00:00 UTC the NEXT day, so a prefix match on
        # UTC filed it under tomorrow, where it then rendered as
        # "20:00" and read as tomorrow evening. Wrong day, plausible
        # time -- the worst combination.
        if _et_date(e.get("time") or "") != date_iso:
            continue
        out.append(e)
    return out
