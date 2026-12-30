"""Which rows of a calendar day a reader should see.

`build_calendar_day` collects everything the feeds list. `edit` picks the
few rows worth a trader's attention, merges the parts of one release into
one row, and records every row it leaves out with the reason. The Discord
sheet and the X caption both draw the Edition it returns. The full day is
untouched, and /ask never reads this module.

Owner, 2026-12-30: a short sheet of major events and the earnings names that
matter, with ceilings and no minimum. NOTES.md of that date has the 60-day
replay the thresholds come from.

No network, no database and no model call: report/calendar_post.py passes in
the room's interest and the pool of reporting companies.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from report import news_data

# ---- economic releases ------------------------------------------------
ALWAYS, SELECTIVE, ROUTINE = 1, 2, 3


@dataclass(frozen=True)
class Release:
    key: str
    title: str
    tier: int
    pattern: re.Pattern
    part_of: str = ""     # a component: shown only as part of this release


def _r(key, title, tier, pattern, part_of=""):
    return Release(key, title, tier, re.compile(pattern, re.IGNORECASE), part_of)


# First match wins, so the narrow patterns come first. A revision or a final
# estimate is the same series printed again and is routine.
RELEASES: tuple[Release, ...] = (
    _r("adp_weekly", "ADP Weekly", ROUTINE, r"^ADP Weekly"),
    _r("adp", "ADP Payrolls", SELECTIVE, r"^ADP\b"),
    _r("jobs", "Jobs Report", ALWAYS, r"^Non[- ]?Farm (?:Payrolls|Employment Change)|^Employment Situation"),
    _r("jobs_part", "", ROUTINE, r"^Unemployment Rate|^Average Hourly Earnings|^(?:Labor Force )?Participation Rate", "jobs"),
    _r("cpi", "CPI & Core CPI", ALWAYS, r"^(?:Core )?CPI\b"),
    _r("pce", "PCE Inflation", ALWAYS, r"^(?:Core )?PCE\b"),
    _r("pce_part", "", ROUTINE, r"^Personal (?:Income|Spending)", "pce"),
    _r("ppi", "PPI", ALWAYS, r"^(?:Core )?PPI\b"),
    _r("fed", "Fed Rate Decision", ALWAYS, r"^FOMC (?:Interest Rate Decision|Statement|Rate)|^Federal Funds Rate"),
    _r("fed_sep", "", ROUTINE, r"^FOMC Economic Projections", "fed"),
    _r("fed_presser", "Fed Press Conference", ALWAYS, r"^FOMC Press Conference"),
    _r("fed_minutes", "Fed Minutes", SELECTIVE, r"^FOMC (?:Meeting )?Minutes"),
    _r("gdp_revision", "", ROUTINE, r"^(?:Prelim|Second|Third|Final|Revised) GDP"),
    _r("gdp", "GDP", ALWAYS, r"^(?:Advance )?GDP\b"),
    _r("retail", "Retail Sales", ALWAYS, r"^(?:Core )?Retail Sales|^Retail Sales Control"),
    _r("ism_mfg", "ISM Manufacturing", ALWAYS, r"^ISM Manufacturing"),
    _r("ism_svc", "ISM Services", ALWAYS, r"^ISM (?:Services|Non-Manufacturing)"),
    _r("claims", "Jobless Claims", SELECTIVE, r"^(?:Initial )?(?:Unemployment|Jobless) Claims"),
    _r("jolts", "JOLTS Job Openings", SELECTIVE, r"^JOLTS"),
    _r("eci", "Employment Cost Index", SELECTIVE, r"^Employment Cost Index"),
    _r("umich", "Consumer Sentiment", SELECTIVE, r"^Prelim UoM"),
    _r("umich_revised", "", ROUTINE, r"^(?:Revised|Final) UoM"),
    _r("pmi_final", "", ROUTINE, r"^Final (?:Manufacturing|Services|Composite) PMI"),
    _r("flash_pmi", "Flash PMIs", SELECTIVE, r"^Flash .*PMI"),
    _r("confidence", "Consumer Confidence", SELECTIVE, r"^CB Consumer Confidence"),
    _r("refunding", "Treasury Refunding", SELECTIVE, r"^(?:Treasury )?(?:Quarterly )?Refunding"),
    _r("durables", "Durable Goods", ROUTINE, r"^(?:Core )?Durable Goods"),
    _r("auctions", "Treasury Auction", ROUTINE, r"^(?:10|30)-y Bond Auction"),
    _r("crude", "Crude Inventories", ROUTINE, r"^Crude Oil Inventories"),
    _r("natgas", "Natural Gas Storage", ROUTINE, r"^Natural Gas Storage"),
    _r("housing", "Housing Data", ROUTINE, r"^(?:Housing Starts|Building Permits|(?:New|Existing|Pending) Home Sales)"),
)

NOT_IN_FEED = "on the agency schedule, not in the live feed"

# Keys of ROUTINE releases to show for a while: {"crude"} in an energy shock,
# {"auctions"} when the bond market is the story. A person sets this.
PROMOTED: frozenset[str] = frozenset()


@dataclass
class Event:
    time_et: str | None      # "8:30"; None = the day is known, the time is not
    title: str
    detail: str = ""
    tier: int = ALWAYS
    key: str = ""
    parts: list[str] = field(default_factory=list)   # the feed rows behind it


@dataclass
class Pick:
    symbol: str
    cap_musd: float
    implied_move: float | None
    logo: bytes
    reasons: tuple[str, ...]          # "market", "bellwether", "room", "research"
    score: float = 0.0


@dataclass
class Edition:
    date_iso: str
    weekday_label: str
    is_holiday: str | bool = False
    bond_closed: str = ""
    events: list[Event] = field(default_factory=list)
    bmo: list[Pick] = field(default_factory=list)
    amc: list[Pick] = field(default_factory=list)
    tbd: list[Pick] = field(default_factory=list)       # date known, session not
    early_close: str = ""             # "13:00" on a half day
    econ_note: str = ""               # what the economic feeds did not cover
    earnings_available: bool = True
    quiet: bool = False
    next_up: list[tuple[str, str]] = field(default_factory=list)   # (date, title)
    removed: list[tuple[str, str, str]] = field(default_factory=list)  # (kind, what, why)


def _release(name: str) -> Release | None:
    name = (name or "").strip()
    return next((r for r in RELEASES if r.pattern.search(name)), None)


def _plain_name(name: str, date_iso: str) -> str:
    """FRED's schedule, used when ForexFactory does not cover the day, has
    one name for every estimate of a release. The month says which GDP
    estimate it is, and the day of the month which sentiment survey."""
    if name.startswith("GDP (Gross"):
        return "Advance GDP" if date_iso[5:7] in ("01", "04", "07", "10") else "Revised GDP"
    if name.startswith("University of Michigan"):
        return "Prelim UoM Consumer Sentiment" if int(date_iso[8:10]) <= 17 else "Revised UoM Consumer Sentiment"
    return name


def _minutes(t: str | None) -> int:
    try:
        h, m = (t or "").split(":")
        return int(h) * 60 + int(m)
    except ValueError:
        return 24 * 60


def _pick_events(rows, removed) -> list[Event]:
    from report.calendar_data import is_chair_event
    out: list[Event] = []
    by_key: dict[str, list[Event]] = {}
    parts = []
    for r in rows:
        rel = _release(r.event)
        if rel is None:
            # A name nobody has classified is shown when the feed rates it
            # high, so a new major release is never lost to this list.
            if is_chair_event(r.event) or (r.impact or "").lower() == "high":
                out.append(Event(r.time_et, r.event.replace("Fed Chairman", "Fed Chair"), key="other", parts=[r.event]))
            else:
                removed.append(("economic", r.event, "routine release"))
            continue
        if rel.part_of:
            parts.append((r, rel))
            continue
        if rel.tier == ROUTINE and rel.key not in PROMOTED:
            why = "revision of a series already printed" if ("revis" in rel.key or "final" in rel.key) else "routine release"
            removed.append(("economic", r.event, why))
            continue
        # the feed can list one print a minute or two apart
        same = next((e for e in by_key.get(rel.key, []) if e.time_et == r.time_et
                     or abs(_minutes(e.time_et) - _minutes(r.time_et)) <= 10), None)
        if same:
            same.parts.append(r.event)
            continue
        ev = Event(r.time_et, rel.title, tier=min(rel.tier, SELECTIVE), key=rel.key, parts=[r.event])
        by_key.setdefault(rel.key, []).append(ev)
        out.append(ev)
    for r, rel in parts:
        head = next((e for e in out if e.key == rel.part_of), None)
        if head:
            head.parts.append(r.event)
        else:
            removed.append(("economic", r.event, "component with no headline release that day"))
    for e in out:
        e.detail = _detail(e)
    return out


def _detail(e: Event) -> str:
    text = " ".join(e.parts)
    if e.key == "jobs":
        return "Payrolls, unemployment, wages"
    if e.key == "fed" and "Projections" in text:
        return "With new projections"
    if e.key == "umich":
        return "Michigan, with inflation expectations"
    return ""


# ---- key events (the conference rows) ----------------------------------
# Attendance is not a catalyst: calendar_data.CATALYST_RE marks the sessions
# whose line names a keynote, an investor day, guidance or a launch.
def _pick_conferences(confs, removed) -> list[Event]:
    out = []
    for c in confs or []:
        if not c.catalyst:
            removed.append(("event", f"{c.conference} ({', '.join(c.tickers)})", "attendance, no scheduled announcement named"))
            continue
        title = c.conference if c.catalyst in c.conference.lower() else f"{c.conference} {c.catalyst}"
        lead = [t for t in c.catalyst_tickers[:2] if not re.search(rf"\b{re.escape(t)}\b", title)]
        out.append(Event(c.catalyst_time_et, title, detail=", ".join(lead), tier=SELECTIVE, key="event",
                         parts=[c.conference]))
    return out


# ---- earnings ----------------------------------------------------------
MARKET_CAP_MUSD = 200_000      # moves the index by its own weight
MEGA_CAP_MUSD = 500_000
ROOM_MEMBERS = 3               # different members naming it in ROOM_DAYS
ROOM_MEMBERS_HOT = 6
ROOM_DAYS = 14
RESEARCH_HOUSES = 3            # different banks with earnings content on it in 7 days
CEILING = 8                    # per session. A ceiling, never a target.
CEILING_MAJOR = 12             # room for index heavyweights on the busiest days

# Companies whose report says something about an industry, on top of the
# pulse's own major-ticker list. Edited by hand.
SECTOR_BELLWETHERS: dict[str, tuple[str, ...]] = {
    "semiconductors": ("TSM", "ASML", "MU", "AMD", "INTC", "AMAT", "LRCX", "TXN"),
    "ai infrastructure": ("VRT", "ANET", "CRWV", "NBIS"),
    "banking": ("JPM", "GS", "BAC", "MS", "C", "WFC"),
    "consumer": ("WMT", "COST", "TGT", "NKE", "MCD", "SBUX"),
    "transport": ("FDX", "UPS", "DAL", "UNP"),
    "housing": ("HD", "LOW", "LEN"),
    "energy": ("XOM", "CVX"),
    "industry": ("CAT", "BA", "GE", "DE"),
    "software": ("ORCL", "CRM", "ADBE"),
    "crypto": ("COIN", "MSTR", "CRCL"),
}
BELLWETHERS = frozenset(t for v in SECTOR_BELLWETHERS.values() for t in v)

# $200B+ companies listed here whose shares are not in the US indices: size
# alone does not admit them (a bellwether or the room still does).
FOREIGN_LARGE = frozenset("""
AZN BABA BBVA BHP BUD HDB HSBC IBN MUFG NVO NVS RIO RY SAN SAP SHEL SMFG SONY TD TM TTE UL UBS WIT ERIC
""".split())
# Futures roots that are also listed symbols: "ES" in the room is the S&P
# future, not Eversource.
_FUTURES_ROOTS = frozenset("ES NQ YM CL GC SI HG NG ZB ZN MES MNQ RTY".split())


def why_shown(symbol: str, cap_musd: float, members: int, houses: int = 0) -> tuple[str, ...]:
    """The reasons a reporting company belongs on the sheet. None = it does not."""
    s = (symbol or "").upper()
    out = []
    if cap_musd >= MARKET_CAP_MUSD and s not in FOREIGN_LARGE:
        out.append("market")
    if s in BELLWETHERS or s in news_data._MAJOR_TICKERS:
        out.append("bellwether")
    if members >= ROOM_MEMBERS and s not in _FUTURES_ROOTS:
        out.append("room")
    if houses >= RESEARCH_HOUSES:
        out.append("research")
    return tuple(out)


def _score(symbol, cap_musd, members, reasons) -> float:
    """Order under the ceiling: index weight, then sector meaning, then the room."""
    s = 0.0
    if "market" in reasons:
        s += 3 if cap_musd >= MEGA_CAP_MUSD else 1.5
    if "bellwether" in reasons:
        s += 2
    if "room" in reasons:
        s += 2.5 if members >= ROOM_MEMBERS_HOT else 1.5
    if "research" in reasons:
        s += 1
    return s


def _pick_earnings(rows, members, houses, removed, session,
                   why_not="no index weight, sector meaning, room interest or wide research") -> list[Pick]:
    picks = []
    for r in rows:
        n = int((members or {}).get(r.symbol, 0))
        reasons = why_shown(r.symbol, r.cap_musd, n, int((houses or {}).get(r.symbol, 0)))
        if not reasons:
            removed.append((session, r.symbol, why_not))
            continue
        picks.append(Pick(r.symbol, r.cap_musd, r.implied_move, r.logo, reasons,
                          _score(r.symbol, r.cap_musd, n, reasons)))
    picks.sort(key=lambda p: (-p.score, -p.cap_musd, p.symbol))
    # two share classes of one company are one report
    from report.calendar_data import one_class_per_company
    keep = set(one_class_per_company([p.symbol for p in picks]))
    for p in picks:
        if p.symbol not in keep:
            removed.append((session, p.symbol, "second share class of a company already listed"))
    picks = [p for p in picks if p.symbol in keep]
    shown = picks[:CEILING] + [p for p in picks[CEILING:CEILING_MAJOR]
                               if "bellwether" in p.reasons and ("market" in p.reasons or "room" in p.reasons)]
    for p in picks:
        if p not in shown:
            removed.append((session, p.symbol, f"past the ceiling ({'/'.join(p.reasons)})"))
    return shown


# ---- the day -----------------------------------------------------------
NEXT_UP_DAYS = 14
_SCHEDULE_TITLES = {"cpi": "CPI", "jobs": "Jobs Report", "ppi": "PPI", "pce": "PCE Inflation",
                    "fomc": "Fed Rate Decision", "ism_manufacturing": "ISM Manufacturing",
                    "ism_services": "ISM Services"}


def next_up(date_iso: str, limit: int = 3) -> list[tuple[str, str]]:
    """The next major releases after `date_iso`, from the agencies' published
    dates in the repository. Empty past the end of that table."""
    from world_context import OFFICIAL_RELEASES
    end = (date.fromisoformat(date_iso) + timedelta(days=NEXT_UP_DAYS)).isoformat()
    out = [(d, _SCHEDULE_TITLES[k]) for d in OFFICIAL_RELEASES for k in OFFICIAL_RELEASES[d] if k in _SCHEDULE_TITLES]
    # the Fed publishes a meeting's minutes three weeks after its decision
    out += [((date.fromisoformat(d) + timedelta(days=21)).isoformat(), "Fed Minutes")
            for d, keys in OFFICIAL_RELEASES.items() if "fomc" in keys]
    return sorted(x for x in out if date_iso < x[0] <= end)[:limit]


def edit(day, members: dict[str, int] | None = None, houses: dict[str, int] | None = None) -> Edition:
    """`day` is a CalendarDay holding every reconciled row
    (build_calendar_day with full=True). `members` is how many different
    members named each symbol in the last ROOM_DAYS days
    before the post, counting a symbol only when one of those mentions is a
    cashtag, a chart command or a logged trade ("ARR" is mostly revenue).
    `houses` is how many banks wrote earnings content on it."""
    e = Edition(day.date_iso, day.weekday_label, day.is_holiday, getattr(day, "bond_closed", ""),
                earnings_available=day.earnings_available)
    from world_context import market_close_time
    hh, mm = market_close_time(day.date_iso)
    if (hh, mm) != (16, 0) and not day.is_holiday:
        e.early_close = f"{hh}:{mm:02d}"
    econ = [replace(r, event=_plain_name(r.event, day.date_iso)) for r in day.econ]
    have = {(_release(r.event) or Release("", "", 3, re.compile("$^"))).key for r in econ}
    # The agencies' own dates (typed into the repository once a year) stand in
    # where the live feed did not cover the day. A feed that answered and does
    # not list the release wins: an agency that moves a date moves it there.
    from report.calendar_data import EconRow, _to_et_hhmm
    live, doubtful = day.econ_available and not getattr(day, "econ_partial_reason", ""), False
    sched = news_data.official_major_releases(day.date_iso)
    for r in (sched[0] if sched and not day.is_holiday else []):
        name = r.get("event") or ""
        rel = _release(name)
        if rel and rel.key not in have and live:
            e.removed.append(("event", rel.title or name, NOT_IN_FEED))
            doubtful = True
        elif rel and rel.key not in have:
            econ.append(EconRow(_to_et_hhmm(r["time"]), name, "high", True))
    e.events = _pick_events(econ, e.removed) + _pick_conferences(day.conferences, e.removed)
    e.events.sort(key=lambda x: (_minutes(x.time_et), x.tier))

    no_date = set(getattr(day, "finnhub_only_kept", None) or [])
    known, loose = {"bmo": [], "amc": []}, []
    for s in ("bmo", "amc"):
        for r in getattr(day, s):
            if r.symbol in no_date:
                e.removed.append((s, r.symbol, "report date not confirmed"))
                doubtful |= bool(why_shown(r.symbol, r.cap_musd, int((members or {}).get(r.symbol, 0)),
                                           int((houses or {}).get(r.symbol, 0))))
            elif r.session_confirmed:
                known[s].append(r)
            else:
                loose.append(r)
    e.bmo = _pick_earnings(known["bmo"], members, houses, e.removed, "bmo")
    e.amc = _pick_earnings(known["amc"], members, houses, e.removed, "amc")
    e.tbd = _pick_earnings(loose, members, houses, e.removed, "amc", "report time not confirmed, ordinary company")

    reason = getattr(day, "econ_partial_reason", "")
    if not day.econ_available and not sched:
        e.econ_note = "Economic calendar unavailable"
    elif not day.econ_available or reason == "schedule_only":
        e.econ_note = ("Economic feed down: only CPI, jobs, PPI, PCE, Fed and ISM dates checked" if e.events else
                       "No CPI, jobs, PPI, PCE, Fed or ISM release due. Other releases could not be checked.")
    elif reason == "feed_down":
        e.econ_note = "Economic feed down: only major releases checked"
    elif reason == "next_week":       # Friday's sheet for Monday
        e.econ_note = "Major releases only. Smaller ones are not listed yet."
    # "Quiet" is a claim about the world, so it needs sources that answered,
    # and no notable company left out for a date nobody confirms.
    covered = day.econ_available and day.earnings_available and reason not in ("schedule_only", "feed_down")
    e.quiet = bool(covered and not day.is_holiday and not doubtful and not (e.events or e.bmo or e.amc or e.tbd))
    if e.quiet:
        e.next_up = next_up(day.date_iso)
    return e
