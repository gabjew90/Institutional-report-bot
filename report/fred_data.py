"""FRED (St. Louis Fed) economic-calendar layer.

Added 2026-06-13 after Finnhub gated /calendar/economic behind a paid
entitlement (403 since 2026-06-11). The ForexFactory fallback only
covers the CURRENT calendar week and carries no released actual
values. FRED closes both gaps for US data, free:

  1. RELEASE SCHEDULE — `fred/releases/dates` returns upcoming release
     dates weeks/months ahead for the Tier-1 US prints (CPI, NFP /
     Employment Situation, GDP, retail sales, PPI, PCE). Fixes the
     "WHAT TO WATCH can't date next week's prints" hole.
  2. ACTUAL VALUES — `fred/series/observations` gives the printed
     numbers shortly after release (computed to the same shape the
     pulse quotes: CPI YoY %, NFP monthly change in K, etc.).

NOT covered by FRED: consensus estimates (nobody free has those beyond
ForexFactory's week-of numbers — research PDFs carry desk consensus),
ISM (pulled their data from FRED in 2016), and non-US central banks.

Layering (in report.news_data._fetch_economic_events_raw):
  Finnhub (if entitlement returns) → ForexFactory (this week, has
  consensus) + FRED (schedule beyond this week + actuals enrichment).

Key is optional: settings.fred_api_key empty → every function here
returns empty/None and the calendar behaves exactly as before.
"""

import json
import os
import time
import logging
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import pytz

from config import settings

log = logging.getLogger(__name__)

_ET = pytz.timezone("America/New_York")
_BASE = "https://api.stlouisfed.org/fred"

# FRED release names → the event name our Tier-1 keyword whitelist
# (report.news_data) already matches. All six are 8:30 AM ET statutory
# releases (BLS / BEA / Census), so the schedule rows get that time.
_RELEASE_EVENT_MAP = {
    "consumer price index": "CPI (Consumer Price Index)",
    "employment situation": "Non Farm Payrolls (Employment Situation)",
    "gross domestic product": "GDP (Gross Domestic Product)",
    "advance monthly sales for retail and food services": "Retail Sales",
    "producer price index": "PPI (Producer Price Index)",
    "personal income and outlays": "PCE (Personal Income and Outlays)",
}
_RELEASE_TIME_ET = "08:30"
# Second-tier releases, with their New York release times. With Finnhub's
# economic calendar down and the ForexFactory week empty, the schedule had
# only the six above, so "what data is out this week" got GDP and PCE for
# the week after and Housing Starts was taken from a search (2026-10-26
# audit A27). Names are FRED's release names (fred/releases, checked
# 2026-10-26).
_MEDIUM_RELEASES = {
    "new residential construction": ("Housing Starts and Building Permits", "08:30"),
    "unemployment insurance weekly claims report": ("Initial Jobless Claims", "08:30"),
    "u.s. international trade in goods and services": ("Trade Balance", "08:30"),
    "g.17 industrial production and capacity utilization": ("Industrial Production", "09:15"),
    "new residential sales": ("New Home Sales", "10:00"),
    "existing home sales": ("Existing Home Sales", "10:00"),
    "job openings and labor turnover survey": ("JOLTS Job Openings", "10:00"),
    "surveys of consumers": ("University of Michigan Consumer Sentiment", "10:00"),
    "construction spending": ("Construction Spending", "10:00"),
}

# Actuals transforms — produce the number the pulse/desk actually quotes:
#   yoy_pct   — % change vs 12 observations ago (monthly series)
#   mom_pct   — % change vs previous observation
#   m_change  — level change vs previous observation (PAYEMS is in
#               thousands, so the change IS the "175K" NFP number)
#   level     — latest observation as-is (already a %, e.g. UNRATE, GDP)
#
# Series choice is keyed on BOTH core-vs-headline AND m/m-vs-y/y read
# from the event NAME — a coarse "any cpi -> headline YoY" match
# stapled headline CPI YoY (4.27%) onto "Core CPI m/m" rows (consensus
# 0.3%), an obvious wrong-number mismatch (caught live 2026-06-13).
# Headline YoY uses the NSA index (the official BLS 12-month figure
# desks quote); m/m uses the SA index (BLS headline m/m is seasonally
# adjusted). Quarterly GDP is checked by quarter (`reference_quarter`),
# not by days, since its print-to-period gap runs past five months.
_STALE_DAYS_MONTHLY = 75
_STALE_DAYS_QUARTERLY = 160


def _resolve_actual_series(event_name: str):
    """(series_id, transform, unit, max_stale_days) for an event, or
    None when we can't confidently match — honest gap beats wrong fill.
    """
    name = (event_name or "").lower()
    core = "core" in name
    if "m/m" in name or "mom" in name or "month-over-month" in name:
        tf = "mom_pct"
    elif "y/y" in name or "yoy" in name or "year-over-year" in name:
        tf = "yoy_pct"
    else:
        tf = None  # bare name → per-family default below

    if ("non farm payroll" in name or "nonfarm payroll" in name
            or "employment situation" in name
            or "employment change" in name):  # raw ForexFactory title
        return ("PAYEMS", "m_change", "K", _STALE_DAYS_MONTHLY)
    if "unemployment rate" in name:
        return ("UNRATE", "level", "%", _STALE_DAYS_MONTHLY)
    if "cpi" in name or "consumer price" in name:
        if tf == "mom_pct":
            series = "CPILFESL" if core else "CPIAUCSL"  # SA for m/m
        else:
            series = "CPILFENS" if core else "CPIAUCNS"  # NSA for y/y
            tf = "yoy_pct"
        return (series, tf, "%", _STALE_DAYS_MONTHLY)
    if "pce" in name or "personal income" in name or "personal consumption" in name:
        series = "PCEPILFE" if core else "PCEPI"
        return (series, tf or "yoy_pct", "%", _STALE_DAYS_MONTHLY)
    if "ppi" in name or "producer price" in name:
        if core:
            return None  # core-PPI FRED series mapping is ambiguous — skip
        return ("PPIFIS", tf or "mom_pct", "%", _STALE_DAYS_MONTHLY)
    if "retail sales" in name:
        series = "RSFSXMV" if core else "RSAFS"  # ex-autos for "core"
        return (series, tf or "mom_pct", "%", _STALE_DAYS_MONTHLY)
    if "gdp" in name or "gross domestic product" in name:
        if "price" in name or "deflator" in name:
            return None  # the GDP price index is not real GDP growth
        # Real GDP, QoQ annualized %, already a level
        return ("A191RL1Q225SBEA", "level", "%", _STALE_DAYS_QUARTERLY)
    return None

# Schedule changes rarely; observations update on release mornings.
# Modest TTLs keep us polite at the 15-minute dump cadence.
_SCHEDULE_CACHE: dict = {"at": None, "rows": None}
_SCHEDULE_CACHE_TTL_S = 6 * 3600
_OBS_CACHE: dict = {}  # series_id -> {"at": dt, "obs": list}
_OBS_CACHE_TTL_S = 30 * 60


# A slow FRED endpoint is skipped for a while after it times out. The
# calendar asks FRED for the schedule and then for one series per row, and
# on 2026-12-10, three minutes after the CPI release, the first of those
# waited out its whole timeout and the /ask calendar lookup missed its
# 8-second budget. Only a timeout counts: an error that comes back at once
# costs no time.
#
# The skip is per endpoint, not for all of FRED (2026-12-17): the
# schedule request (`releases/dates`, up to 500 rows) timed out 14 times
# that morning, each timeout skipped every FRED request for 90 s, and the
# pulse carried November retail sales as released with no figure because
# the RSAFS request behind it was never sent. A slow schedule now skips
# only the schedule (the cached copy stands in). A slow observation skips
# the other observations, so a calendar lookup still waits out at most one
# timeout across its series.
_SLOW: dict = {"until": {}}
_SLOW_SKIP_S = 90
_TIMEOUT_S = 5
# The schedule request is the heaviest one FRED gets, and from 2026-12-10,
# when the timeout went from 8 to 5 seconds, it timed out on every attempt
# (145 times over four weekday mornings) and the schedule was never cached.
# The pulse's context, which runs in the batch process and has no reply
# budget, gives it this long. /ask keeps 5 seconds and uses the cached copy.
_SCHEDULE_TIMEOUT_S = 20
# The schedule is kept on the volume beside the database as well, because
# the batch process restarts to give memory back (every 20 minutes on
# 2026-12-15 to 12-17) and each restart emptied the in-memory copy.
_SCHEDULE_FILE = "fred-schedule.json"
# A copy this old still stands in when FRED does not answer: release dates
# rarely move.
_SCHEDULE_STALE_OK_S = 3 * 24 * 3600


def _timed_out(e: Exception) -> bool:
    return isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError)


def _skipped(path: str) -> bool:
    until = _SLOW["until"].get(path)
    return until is not None and datetime.utcnow() < until


def _fred_get(path: str, params: dict, *, force: bool = False,
              timeout: float | None = None) -> dict | None:
    """One FRED request. None on any failure or while its endpoint is skipped.

    `force` sends the request while the endpoint is skipped: the one retry
    `enrich_rows_with_fred_actuals(patient=True)` makes for a released
    series before the pulse posts."""
    key = settings.fred_api_key
    if not key:
        return None
    if not force and _skipped(path):
        return None
    qs = urllib.parse.urlencode(
        {**params, "api_key": key, "file_type": "json"}
    )
    url = f"{_BASE}/{path}?{qs}"
    req = urllib.request.Request(
        url, headers={"User-Agent": "MarketPulseBot/1.0"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout or _TIMEOUT_S) as resp:
            out = json.loads(resp.read())
        _SLOW["until"].pop(path, None)
        return out
    except Exception as e:
        if _timed_out(e):
            _SLOW["until"][path] = datetime.utcnow() + timedelta(seconds=_SLOW_SKIP_S)
            log.warning(f"FRED fetch timed out ({path}): skipping {path} for {_SLOW_SKIP_S}s")
        else:
            log.warning(f"FRED fetch failed ({path}): {e}")
        return None


def _schedule_path() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(settings.db_path)), _SCHEDULE_FILE)


def _load_schedule_file() -> tuple[datetime | None, list[dict] | None]:
    """(fetched at, rows) from the copy on the volume, or (None, None)."""
    try:
        with open(_schedule_path(), encoding="utf-8") as f:
            data = json.load(f)
        at = datetime.fromisoformat(data["at"])
        rows = data["rows"]
        if isinstance(rows, list):
            return at, rows
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None, None


def _save_schedule_file(at: datetime, rows: list[dict]) -> None:
    path = _schedule_path()
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"at": at.isoformat(), "rows": rows}, f)
        os.replace(tmp, path)
    except OSError as e:
        log.warning(f"FRED schedule not saved to disk: {e}")


def fetch_fred_release_schedule(days_ahead: int = 31, patient: bool = False) -> list[dict]:
    """Upcoming Tier-1 US release dates as Finnhub-shaped event rows.

    Returns rows {event, country, time, impact, estimate, prev, actual,
    unit, source} — same shape the ForexFactory normalizer emits, so
    news_data merges them without special cases. estimate/prev/actual
    are None (FRED has no consensus; actuals are attached separately by
    enrich_rows_with_fred_actuals for PAST rows).

    Empty list when no key, on fetch failure, or nothing matched.
    """
    if not settings.fred_api_key:
        return []
    now = datetime.utcnow()
    cached_at, cached = _SCHEDULE_CACHE["at"], _SCHEDULE_CACHE["rows"]
    if cached is None:
        # A fresh process: the copy on the volume, when there is one.
        cached_at, cached = _load_schedule_file()
        if cached is not None and (now - cached_at).total_seconds() > _SCHEDULE_STALE_OK_S:
            cached_at, cached = None, None
        if cached is not None:
            _SCHEDULE_CACHE["at"], _SCHEDULE_CACHE["rows"] = cached_at, cached
    if cached is not None and cached_at is not None and \
            (now - cached_at).total_seconds() < _SCHEDULE_CACHE_TTL_S:
        return cached

    today = now.date()
    # 31 days, not 60 (2026-12-17): /ask's calendar reaches 30 days at most,
    # and a shorter range is a lighter query. Only the pulse's call passes
    # a timeout (the default stays 5 s), and it is sent even while a
    # short call's timeout has the endpoint skipped.
    extra = {"timeout": _SCHEDULE_TIMEOUT_S, "force": True} if patient else {}
    data = _fred_get("releases/dates", {
        "realtime_start": today.isoformat(),
        "realtime_end": (today + timedelta(days=days_ahead)).isoformat(),
        "include_release_dates_with_no_data": "true",
        "sort_order": "asc",
        "limit": 500,
    }, **extra)
    if not data or "release_dates" not in data:
        return cached or []

    rows: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for rd in data.get("release_dates") or []:
        name = (rd.get("release_name") or "").strip().lower()
        event = _RELEASE_EVENT_MAP.get(name)
        hhmm, impact = _RELEASE_TIME_ET, "high"
        if not event and name in _MEDIUM_RELEASES:
            (event, hhmm), impact = _MEDIUM_RELEASES[name], "medium"
        date_iso = (rd.get("date") or "")[:10]
        if not event or not date_iso:
            continue
        if (event, date_iso) in seen:
            continue
        seen.add((event, date_iso))
        # 8:30 ET → UTC for the row's `time` field
        try:
            local = _ET.localize(datetime.strptime(
                f"{date_iso} {hhmm}", "%Y-%m-%d %H:%M"))
            time_utc = local.astimezone(pytz.UTC).strftime(
                "%Y-%m-%dT%H:%M:%S")
        except (ValueError, TypeError):
            continue
        rows.append({
            "event": event,
            "country": "US",
            "time": time_utc,
            "impact": impact,
            "estimate": None,
            "prev": None,
            "actual": None,
            "unit": "",
            "source": "fred",
        })
    rows.sort(key=lambda r: r["time"])
    _SCHEDULE_CACHE["at"] = now
    _SCHEDULE_CACHE["rows"] = rows
    _save_schedule_file(now, rows)
    return rows


def _get_observations(series_id: str, force: bool = False) -> list[dict]:
    now = datetime.utcnow()
    c = _OBS_CACHE.get(series_id)
    if c and (now - c["at"]).total_seconds() < _OBS_CACHE_TTL_S:
        return c["obs"]
    data = _fred_get(f"series/observations", {
        "series_id": series_id,
        "sort_order": "desc",
        "limit": 15,  # 13 needed for YoY on monthlies + headroom
    }, force=force)
    obs = []
    for o in (data or {}).get("observations") or []:
        try:
            obs.append({"date": o.get("date", ""),
                        "value": float(o.get("value"))})
        except (TypeError, ValueError):
            continue  # FRED uses "." for missing values
    if obs:
        _OBS_CACHE[series_id] = {"at": now, "obs": obs}
    return obs


def month_shift(period: str, months: int) -> str:
    """'2026-08' shifted by `months` (negative = back): -12 -> '2025-08'."""
    y, m = int(period[:4]), int(period[5:7])
    idx = y * 12 + (m - 1) + months
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def _obs_at(obs: list[dict], period: str) -> float | None:
    """The observation for a calendar month, by DATE. Index arithmetic
    ('12 observations back') is wrong whenever a month is missing from
    the series, and FRED has no October 2025 CPI (the shutdown month):
    on 2026-09-11 obs[12] for August 2026 was July 2025, and the
    'year-over-year' the feed handed /ask was a 13-month change, 3.69%
    against the printed 3.4%."""
    for o in obs:
        if (o.get("date") or "")[:7] == period:
            return o.get("value")
    return None


def _compute_actual(series_id: str, transform: str,
                    force: bool = False) -> tuple[float | None, str | None]:
    """Latest value for a series under a transform.

    Returns (value, period_iso) — period is the observation month the
    number refers to ('2026-05'), so callers can say WHICH print this
    is instead of implying it's today's. A comparison month that is
    absent from the series yields None: an honest gap beats a number
    computed against the wrong month.
    """
    obs = _get_observations(series_id, force=force)
    if not obs:
        return None, None
    latest = obs[0]
    period = (latest["date"] or "")[:7] or None
    if not period:
        return None, None
    try:
        if transform == "level":
            return round(latest["value"], 2), period
        if transform == "m_change":
            prev = _obs_at(obs, month_shift(period, -1))
            if prev is None:
                return None, None
            return round(latest["value"] - prev, 1), period
        if transform == "mom_pct":
            prev = _obs_at(obs, month_shift(period, -1))
            if not prev:
                return None, None
            return round((latest["value"] / prev - 1) * 100, 2), period
        if transform == "yoy_pct":
            base = _obs_at(obs, month_shift(period, -12))
            if not base:
                return None, None
            return round((latest["value"] / base - 1) * 100, 2), period
    except (TypeError, ZeroDivisionError):
        pass
    return None, None


def reference_period(row_time_iso: str) -> str:
    """The month a monthly release on `row_time_iso` reports on: the
    calendar month before the release date. CPI on 2026-09-11 reports
    August; the July observation is NOT that print, however recent."""
    return month_shift(row_time_iso[:7], -1)


def reference_quarter(row_time_iso: str) -> str:
    """The quarter a GDP release on `row_time_iso` reports on, as FRED
    dates it (the quarter's first month): the calendar quarter before
    the release's. The third estimate of Q3 on 2026-12-23 reports
    '2026-07'; the advance estimate of Q4 on 2027-01-28 reports '2026-10'."""
    y, m = int(row_time_iso[:4]), int(row_time_iso[5:7])
    start = f"{y:04d}-{(m - 1) // 3 * 3 + 1:02d}"
    return month_shift(start, -3)


def enrich_rows_with_fred_actuals(rows: list[dict], patient: bool = False) -> list[dict]:
    """Fill `actual` on past US rows that have none (mutates + returns).

    Only touches rows whose scheduled time has passed and whose actual
    is None (ForexFactory rows always, FRED schedule rows once the date
    passes). Adds `actual_period` ('2026-05') so the model can name the
    reference month — a May CPI number attached to a June row would be
    a silent lie without it.

    Guard (tightened 2026-09-11): for a monthly series the observation
    must be the release's reference month, the calendar month before
    the row date. The old rule was "within 75 days", and one minute
    after the August CPI print, before FRED had posted August, it
    attached July's figures to the August row; /ask then reported
    July's +0.07% headline as the print (BLS: +0.4%). A quarterly
    series must be the quarter before the release's (2026-12-23, see
    `reference_quarter`). An honest gap beats a wrong fill.

    `patient` (the pulse's context, 2026-12-17): a released row whose
    series could not be fetched (a timeout, or skipped after one) gets
    one more request, sent even while the endpoint is skipped, after
    _RETRY_PAUSE_S. A series that answered but does not carry the
    reference month yet is not retried: FRED has not posted it.
    /ask leaves it off, because its calendar lookup has an 8-second budget.
    """
    if not settings.fred_api_key:
        return rows
    now_iso = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S")
    unfetched: list[tuple[dict, tuple]] = []
    for row in rows:
        if row.get("country") != "US" or row.get("actual") is not None:
            continue
        t = row.get("time") or ""
        if not t or t > now_iso:
            continue
        resolved = _resolve_actual_series(row.get("event") or "")
        if not resolved:
            continue
        if not _fill_row(row, resolved) and not _fetched(resolved[0]):
            unfetched.append((row, resolved))
    if patient and unfetched:
        time.sleep(_RETRY_PAUSE_S)
        tried: set[str] = set()
        for row, resolved in unfetched:
            series = resolved[0]
            if series not in tried:
                tried.add(series)
                _get_observations(series, force=True)
            if _fetched(series):
                _fill_row(row, resolved)
        left = [r.get("event") for r, _ in unfetched if r.get("actual") is None]
        if left:
            log.warning(f"FRED actuals still missing after one retry: {left}")
    return rows


_RETRY_PAUSE_S = 2


def _fetched(series_id: str) -> bool:
    """True when the series has observations younger than the cache's
    life: the last request for it answered. An expired entry stays in
    _OBS_CACHE, so its presence alone does not say that."""
    c = _OBS_CACHE.get(series_id)
    return bool(c) and (datetime.utcnow() - c["at"]).total_seconds() < _OBS_CACHE_TTL_S


def _fill_row(row: dict, resolved: tuple) -> bool:
    """Put the series' reference-month figure on `row`. True when filled."""
    t = row.get("time") or ""
    series, transform, unit, max_stale = resolved
    value, period = _compute_actual(series, transform)
    if value is None or not period:
        return False
    try:
        if max_stale == _STALE_DAYS_QUARTERLY:
            # Every GDP estimate (advance, second, third) reports the
            # quarter before the one it is released in. A day window
            # cannot express that: the third estimate lands about 176
            # days after its quarter's first day, past the 160-day
            # limit that stood here until 2026-12-23, so final GDP never
            # filled (Q3 2026, released Dec 23, dated Jul 1).
            if period != reference_quarter(t):
                log.info(f"FRED actual for {row.get('event')!r} on {t[:10]} skipped: "
                         f"latest observation is {period}, release reports {reference_quarter(t)}")
                return False
        row_d = datetime.strptime(t[:10], "%Y-%m-%d")
        per_d = datetime.strptime(period + "-01", "%Y-%m-%d")
        if max_stale != _STALE_DAYS_QUARTERLY and abs((row_d - per_d).days) > max_stale:
            return False  # series stale vs event — don't mislabel
        if max_stale == _STALE_DAYS_MONTHLY and period != reference_period(t):
            log.info(f"FRED actual for {row.get('event')!r} on {t[:10]} skipped: "
                     f"latest observation is {period}, release reports {reference_period(t)}")
            return False  # the print is not in the series yet
    except (ValueError, TypeError):
        return False
    row["actual"] = value
    row["actual_period"] = period
    if not row.get("unit"):
        row["unit"] = unit
    row["actual_source"] = f"fred:{series}"
    return True
