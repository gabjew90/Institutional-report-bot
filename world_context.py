"""Single source of truth for temporal world-context facts that rot.

When the Fed chair changes, when the geopolitical backdrop shifts, when
MAG7 earnings windows move — this is the ONE file to update. Every
prompt and filter that references these facts imports from here, so a
single edit propagates.

History note: the previous design hardcoded "Kevin Warsh (took over
from Powell in mid-2026)" directly into multiple prompts. When Warsh's
tenure ends, finding every reference is a grep-and-pray operation
across `ai_analysis/prompts.py`, `report/news_data.py`, the system
prompt header comments, etc. This module exists to make that update
one edit instead of N edits.

How to use:
  from world_context import (
      FED_CHAIR_PROMPT_BLOCK,
      FED_SPEAKER_KEYWORDS,
      GEOPOLITICAL_CONTEXT_BLOCK,
  )
  # Then concatenate into your prompt string at module load.

How to update when the world changes:
  - Edit the constants below.
  - Restart the bot (Railway redeploy on next push).
  - That's it.
"""

# ─── US market holidays (NYSE full closures) ────────────────────────
# The scheduled pulse SKIPS these days (2026-07-02 owner call: fire on
# market-open days only). Half-days (early closes) are NOT listed — the
# market is open, the pulse fires. UPDATE ANNUALLY: add next year's
# list before Jan 1 or the calendar goes dark for that year and
# is_us_market_holiday() returns None (callers treat None as "calendar
# doesn't cover this date — proceed normally, don't skip").
#
# Source convention: official NYSE holiday schedule, observed dates
# (a Saturday holiday observes Friday; a Sunday holiday observes Monday).

US_MARKET_HOLIDAYS = {
    # 2026
    "2026-01-01": "New Year's Day",
    "2026-01-19": "Martin Luther King Jr. Day",
    "2026-02-16": "Presidents' Day",
    "2026-04-03": "Good Friday",
    "2026-05-25": "Memorial Day",
    "2026-06-19": "Juneteenth",
    "2026-07-03": "Independence Day (observed)",
    "2026-09-07": "Labor Day",
    "2026-11-26": "Thanksgiving Day",
    "2026-12-25": "Christmas Day",
    # 2027
    "2027-01-01": "New Year's Day",
    "2027-01-18": "Martin Luther King Jr. Day",
    "2027-02-15": "Presidents' Day",
    "2027-03-26": "Good Friday",
    "2027-05-31": "Memorial Day",
    "2027-06-18": "Juneteenth (observed)",
    "2027-07-05": "Independence Day (observed)",
    "2027-09-06": "Labor Day",
    "2027-11-25": "Thanksgiving Day",
    "2027-12-24": "Christmas Day (observed)",
}

_HOLIDAY_YEARS_COVERED = {y for y in
                          {d[:4] for d in US_MARKET_HOLIDAYS}}

# Days stocks trade but the US bond market is closed (SIFMA's recommended
# full closes that are not NYSE holidays). The omni-calendar notes them
# (2026-10-10 audit: Columbus Day's sheet said nothing). Update annually
# with US_MARKET_HOLIDAYS.
BOND_ONLY_CLOSURES = {
    "2026-10-12": "Columbus Day",
    "2026-11-11": "Veterans Day",
    "2027-10-11": "Columbus Day",
    "2027-11-11": "Veterans Day",
}


def bond_market_closed(date_iso: str) -> str:
    """The holiday name when bonds are shut and stocks are open, else ""."""
    return BOND_ONLY_CLOSURES.get((date_iso or "")[:10], "")


def is_us_market_holiday(date_iso: str) -> str | bool | None:
    """Holiday name if `date_iso` (YYYY-MM-DD) is a full NYSE closure,
    False if it's a covered year but not a holiday, None if the calendar
    doesn't cover that year (stale list — callers must proceed normally
    and NOT skip)."""
    if not date_iso or len(date_iso) < 10:
        return None
    d = date_iso[:10]
    if d[:4] not in _HOLIDAY_YEARS_COVERED:
        return None
    return US_MARKET_HOLIDAYS.get(d, False)


# ─── Fed leadership ──────────────────────────────────────────────────
# Update both when a new chair is confirmed: FED_CHAIR is the current
# chair's surname (used in news filter keywords), PREDECESSOR_NAME is
# the previous chair who may still be a sitting governor and whose
# comments retain some market relevance, _DESCRIPTION is the prose
# block that gets injected into prompts.

# Days the NYSE closes at 1:00 PM ET (nyse.com/trade/hours-calendars, read
# 2026-11-22). Update annually with US_MARKET_HOLIDAYS.
EARLY_CLOSES = {
    "2026-11-27": (13, 0),      # the day after Thanksgiving
    "2026-12-24": (13, 0),      # Christmas Eve
    "2027-11-26": (13, 0),      # the day after Thanksgiving
}


def market_close_time(date_iso: str) -> tuple[int, int]:
    """(hour, minute) New York time the regular session ends that day."""
    return EARLY_CLOSES.get((date_iso or "")[:10], (16, 0))


def is_trading_day(date_iso: str) -> bool:
    """A weekday the NYSE is not fully closed. A year the holiday list does
    not cover counts as no holidays, as everywhere here."""
    from datetime import date
    d = date.fromisoformat(date_iso[:10])
    return d.weekday() < 5 and not is_us_market_holiday(date_iso)


def previous_trading_day(date_iso: str) -> str:
    """Last NYSE session date strictly before `date_iso`."""
    from datetime import date, timedelta
    d = date.fromisoformat(date_iso[:10]) - timedelta(days=1)
    while not is_trading_day(d.isoformat()):
        d -= timedelta(days=1)
    return d.isoformat()


def next_trading_day(date_iso: str) -> str:
    """First NYSE session date strictly after `date_iso`: skips weekends
    and full closures. A year the holiday list does not cover is treated
    as no holidays (never skip on a stale list). Used by the calendar
    sheet, which posts the evening before the session it covers
    (2026-09-01)."""
    from datetime import date, timedelta
    d = date.fromisoformat(date_iso[:10])
    for _ in range(14):
        d += timedelta(days=1)
        if d.weekday() >= 5:
            continue
        if is_us_market_holiday(d.isoformat()):
            continue
        return d.isoformat()
    return d.isoformat()


FED_CHAIR = "Warsh"
FED_CHAIR_FULL = "Kevin Warsh"
PREDECESSOR_NAME = "Powell"
PREDECESSOR_ROLE_NOW = "Board governor"
TRANSITION_DESCRIPTION = "took over from Powell in mid-2026"

# Pre-built prose block — drop into prompts via string concat.
FED_CHAIR_PROMPT_BLOCK = (
    f"The current Fed chair is **{FED_CHAIR_FULL}** ({TRANSITION_DESCRIPTION}); "
    f"their testimony / FOMC pressers move markets the most. "
    f"{PREDECESSOR_NAME} remains as a {PREDECESSOR_ROLE_NOW} so their "
    f"comments still pass the filter but no longer carry chair-level weight."
)

# Lowercase keyword list for the Finnhub event-name filter (substring
# match). Always include the current chair's surname and the predecessor.
FED_SPEAKER_KEYWORDS: list[str] = [
    "fomc",
    "fed chair",
    FED_CHAIR.lower(),
    PREDECESSOR_NAME.lower(),
]


# ─── Geopolitical backdrop ───────────────────────────────────────────
# Short prose describing the macro / geopolitical regime the bot is
# operating in. Used to give synthesis enough context that "Middle
# East tensions" in a PDF doesn't get over-emphasized or under-emphasized
# relative to its actual real-world salience.
#
# Keep this under ~3 sentences. The bot reads research; this block
# just frames the current backdrop. When the regime shifts (Iran
# resolution, new conflict, regime change, major sanctions package),
# edit here.

GEOPOLITICAL_CONTEXT_BLOCK = (
    "Current geopolitical backdrop (update this block when the regime "
    "shifts): Middle East tensions remain elevated with Iran-related "
    "shipping disruptions periodically affecting oil markets, "
    "ceasefire negotiations active but unstable. China trade-relations "
    "context still evolving. Treat any specific event mention in research "
    "as the source of truth for what's actually current; this block "
    "is calibration, not a content source."
)


# ─── MAG7 earnings awareness (advisory note for the prompt) ─────────
# The MAG7 hard-HIGH rule for earnings windows used to read "always
# HIGH on or near print day" with no calendar awareness — every MAG7
# mention got over-classified. The runtime cron supplies actual
# Finnhub earnings calendar data into synthesis context; the prompt
# block below sets expectations on how to use that data rather than
# hardcoding a calendar.

# ─── Owned alert-channel mapping (used by the receipts-ceiling layer) ────
# Explicit username → owned-channel mapping so the profile builder
# attributes alert-channel posts to the right user deterministically
# rather than pattern-matching channel names against usernames
# (which failed silently for `kyle-alerts` → bankerkyle because of the
# alias gap, capping BK at the wrong score).
#
# When adding a new caller, add the row here + add the channel to
# config.py's chat_eager_ocr_channels + (optionally) config.py's
# analyst_callers if you want full caller-mode tracking. This file is
# the single source of truth for "who owns which channel."
#
# Format: list of (channel_name, username, display_name) tuples.

OWNED_ALERT_CHANNELS: list[tuple[str, str, str]] = [
    # (channel_name,                    username,         display)
    ("💲-gain-loss-porn-💲",           "*shared",         "(shared P&L receipts — anyone)"),
    ("💅🏾-kyle-alerts-💅🏾",          "bankerkyle",     "BK"),
    ("🥷🏽-abe-alerts-🥷🏽",            "abullish_xyz",   "abe"),
    ("🦉-big-gloh-alerts-🦉",          "kloh.",           "kloh"),   # renamed ~2026-10-02
    # the old name stays: posts before the rename are stored under it
    ("🦉-kloh-alerts-🦉",              "kloh.",           "kloh"),
    ("🫦-zhawk-thawghts-🗣",           ".zhawk",          "ZHawk"),
]

def owned_channels_prompt_block() -> str:
    """Pre-built prose block for the profile prompt. Lists each owned
    channel + its owner so the model has a deterministic mapping
    instead of relying on substring pattern-match. Used by the new
    chatter-base × receipts-ceiling rubric to identify which posts
    belong to which user when scoring the 7-day points ledger."""
    lines = [
        "KNOWN OWNED ALERT CHANNELS (deterministic owner mapping — do not",
        "infer ownership from channel-name pattern; use this table):",
    ]
    for ch, user, disp in OWNED_ALERT_CHANNELS:
        if user == "*shared":
            lines.append(f"  - `{ch}` — shared P&L screenshots (no single owner)")
        else:
            lines.append(f"  - `{ch}` — owned by `{user}` (display: {disp})")
    lines.append(
        "Posts in a user's own channel from the table above are their alert"
    )
    lines.append(
        "stream — the entries and closes appearing in the 7-DAY POINTS LEDGER"
    )
    lines.append(
        "below come from analyst_trades extracted off those messages. Channels"
    )
    lines.append(
        "NOT in this table are shared alert rooms (member-alerts,"
    )
    lines.append(
        "spot-bag-alerts, crypto-alerts, wiz-of-cemini-alerts); posts there also"
    )
    lines.append(
        "feed the points ledger via member-mode extraction."
    )
    return "\n".join(lines)


MAG7_EARNINGS_AWARENESS_BLOCK = (
    "MAG7 earnings windows (binding rule): the Finnhub earnings "
    "calendar reaches synthesis pre-filtered to MAG7 + top banks + "
    "bellwethers only. A MAG7 mention in a research PDF should be "
    "weighted as HIGH-priority only when (a) the PDF is dated within "
    "~5 trading days of one of the MAG7 names' scheduled earnings, "
    "or (b) the PDF makes a directional call on the upcoming print. "
    "A passing MAG7 mention outside the print window is normal sector "
    "commentary and should be triaged on its own merits, not floored "
    "to HIGH by the mention alone."
)


# ---------------------------------------------------------------------
# Major scheduled market events with VERIFIED dates (2026-08-20).
#
# Why: Jackson Hole is not a calendar-feed row (the Tier-1 whitelist
# passes FOMC/Powell/CPI-class releases; a symposium has no "release"),
# so DRAFT dated it from desk prose — and the 8/17, 8/18 and 8/19
# pulses all placed it under "This Week" a week early. This dict is the
# ground truth the economic-calendar block injects so synthesis never
# dates these events from research vibes.
#
# Update annually alongside US_MARKET_HOLIDAYS. Source: the event's
# own organizer (Kansas City Fed for Jackson Hole).
MAJOR_MARKET_EVENTS = [
    {
        "start": "2026-08-27", "end": "2026-08-29",
        "name": "Jackson Hole Economic Policy Symposium",
        "detail": "Fed Chair Warsh keynote Friday Aug 28 morning",
    },
]


def upcoming_market_events(today_iso: str, days_ahead: int = 12) -> list[str]:
    """Human-readable lines for MAJOR_MARKET_EVENTS within the window
    (including events currently in progress). Empty list when none."""
    import datetime as _dt
    try:
        today = _dt.date.fromisoformat(str(today_iso)[:10])
    except ValueError:
        return []
    horizon = today + _dt.timedelta(days=days_ahead)
    out = []
    for ev in MAJOR_MARKET_EVENTS:
        try:
            start = _dt.date.fromisoformat(ev["start"])
            end = _dt.date.fromisoformat(ev["end"])
        except (KeyError, ValueError):
            continue
        if end < today or start > horizon:
            continue
        # %-d is not portable; compose day numbers manually
        label = (f"{start.strftime('%a %b')} {start.day}"
                 f" - {end.strftime('%a %b')} {end.day}")
        line = f"{ev['name']}: {label}"
        if ev.get("detail"):
            line += f" ({ev['detail']})"
        if start <= today <= end:
            line += " [IN PROGRESS]"
        out.append(line)
    return out


# The agencies' own published release schedules for the rest of 2026,
# read from bls.gov/schedule (empsit, cpi), bea.gov/news/schedule and
# the Fed's FOMC calendar on 2026-09-25, and ISM's dates (manufacturing
# and services PMI, 10:00 ET) on 2026-10-05, and PPI (bls.gov/schedule/
# news_release/ppi.htm) on 2026-10-28. UPDATE ANNUALLY, like
# US_MARKET_HOLIDAYS; report/print_watch.py pings ops once this table
# runs out. Moved here from print_watch on 2026-10-05 so the print
# alerts and the omni-calendar read one table.
#
# Why a second source next to ForexFactory (2026-09-25): arming keyed on
# the ForexFactory weekly feed alone, by exact event name. A feed gap or
# a renamed row means the watch never arms and nobody hears about it.
# The same day I told the owner PCE printed on 9/25 and then 10/30, both
# from memory of "usually the last Friday"; BEA's schedule says 9/30 and
# 10/29. Dates come from the agency, never from recall. ISM's January
# dates move off its first/third-business-day rule, so they are listed,
# not computed. FRED does not schedule ISM: a Monday calendar built from
# FRED alone said "no major US releases scheduled" on the morning ISM
# Services printed (2026-10-05).
OFFICIAL_RELEASES: dict[str, tuple[str, ...]] = {
    "2026-09-30": ("pce",),
    "2026-10-01": ("ism_manufacturing",),
    "2026-10-02": ("jobs",),
    "2026-10-05": ("ism_services",),
    "2026-10-14": ("cpi",),
    "2026-10-28": ("fomc",),
    "2026-10-29": ("pce",),
    "2026-11-02": ("ism_manufacturing",),
    "2026-11-04": ("ism_services",),
    "2026-11-06": ("jobs",),
    "2026-11-10": ("cpi",),
    "2026-11-13": ("ppi",),
    "2026-11-25": ("pce",),
    "2026-12-01": ("ism_manufacturing",),
    "2026-12-03": ("ism_services",),
    "2026-12-04": ("jobs",),
    "2026-12-09": ("fomc",),
    "2026-12-10": ("cpi",),
    "2026-12-15": ("ppi",),
    "2026-12-23": ("pce",),
    # 2027, read from the agencies' pages on 2026-11-23: bls.gov/schedule/
    # news_release/{empsit,cpi,ppi}.htm, bea.gov/news/schedule/next-year
    # (Personal Income and Outlays) and the Fed's FOMC calendar. The date
    # for a meeting is its second day, when the statement comes out.
    # FOMC 2027 is tentative on the Fed's own page ("each meeting date is
    # tentative until confirmed at the meeting immediately preceding it"):
    # it lists eight meetings, the last on November 16-17 and none in
    # December, and labels October 26-27 "Monetary Policy Strategy Meeting".
    # Re-read that page in January. ISM's 2027 dates were read on 2026-12-30
    # from ismworld.org's release calendar (rob-report-calendar), which marks
    # January 5 as moved for the New Year's holiday.
    "2027-01-05": ("ism_manufacturing",),
    "2027-01-07": ("ism_services",),
    "2027-01-08": ("jobs",),
    "2027-01-13": ("cpi",),
    "2027-01-14": ("ppi",),
    "2027-01-27": ("fomc",),
    "2027-01-28": ("pce",),
    "2027-02-01": ("ism_manufacturing",),
    "2027-02-03": ("ism_services",),
    "2027-02-05": ("jobs",),
    "2027-02-11": ("cpi",),
    "2027-02-12": ("ppi",),
    "2027-02-25": ("pce",),
    "2027-03-01": ("ism_manufacturing",),
    "2027-03-03": ("ism_services",),
    "2027-03-05": ("jobs",),
    "2027-03-10": ("cpi",),
    "2027-03-12": ("ppi",),
    "2027-03-17": ("fomc",),
    "2027-03-31": ("pce",),
    "2027-04-01": ("ism_manufacturing",),
    "2027-04-02": ("jobs",),
    "2027-04-05": ("ism_services",),
    "2027-04-13": ("cpi",),
    "2027-04-14": ("ppi",),
    "2027-04-28": ("fomc",),
    "2027-04-29": ("pce",),
    "2027-05-03": ("ism_manufacturing",),
    "2027-05-05": ("ism_services",),
    "2027-05-07": ("jobs",),
    "2027-05-12": ("cpi",),
    "2027-05-13": ("ppi",),
    "2027-05-27": ("pce",),
    "2027-06-01": ("ism_manufacturing",),
    "2027-06-03": ("ism_services",),
    "2027-06-04": ("jobs",),
    "2027-06-09": ("fomc",),
    "2027-06-10": ("cpi",),
    "2027-06-11": ("ppi",),
    "2027-06-25": ("pce",),
    "2027-07-01": ("ism_manufacturing",),
    "2027-07-02": ("jobs",),
    "2027-07-06": ("ism_services",),
    "2027-07-14": ("cpi",),
    "2027-07-15": ("ppi",),
    "2027-07-28": ("fomc",),
    "2027-07-29": ("pce",),
    "2027-08-02": ("ism_manufacturing",),
    "2027-08-04": ("ism_services",),
    "2027-08-06": ("jobs",),
    "2027-08-10": ("ppi",),
    "2027-08-11": ("cpi",),
    "2027-08-25": ("pce",),
    "2027-09-01": ("ism_manufacturing",),
    "2027-09-03": ("jobs", "ism_services"),
    "2027-09-10": ("ppi",),
    "2027-09-14": ("cpi",),
    "2027-09-15": ("fomc",),
    "2027-09-30": ("pce",),
    "2027-10-01": ("ism_manufacturing",),
    "2027-10-05": ("ism_services",),
    "2027-10-08": ("jobs",),
    "2027-10-14": ("cpi",),
    "2027-10-15": ("ppi",),
    "2027-10-27": ("fomc",),
    "2027-10-28": ("pce",),
    "2027-11-01": ("ism_manufacturing",),
    "2027-11-03": ("ism_services",),
    "2027-11-05": ("jobs",),
    "2027-11-10": ("cpi",),
    "2027-11-12": ("ppi",),
    "2027-11-17": ("fomc",),
    "2027-11-24": ("pce",),
    "2027-12-01": ("ism_manufacturing",),
    "2027-12-03": ("jobs", "ism_services"),
    "2027-12-10": ("cpi",),
    "2027-12-15": ("ppi",),
    "2027-12-22": ("pce",),
}

# The OFFICIAL_RELEASES keys FRED's release schedule does not carry,
# with their New York release time and calendar name. The omni-calendar
# adds these to FRED's rows when the ForexFactory feed cannot serve a day.
OFFICIAL_RELEASES_NOT_ON_FRED: dict[str, tuple[str, str]] = {
    "ism_manufacturing": ("10:00", "ISM Manufacturing PMI"),
    "ism_services": ("10:00", "ISM Services PMI"),
    "fomc": ("14:00", "FOMC Statement"),
}
