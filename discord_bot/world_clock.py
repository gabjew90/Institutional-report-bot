"""Local time and session status of foreign exchanges, computed in code.

2026-10-26 audit A7/A8: asked whether Korea's market was open at 8:15 PM
ET (9:15 AM KST, 15 minutes into the session), the bot said "9:15 PM in
Seoul, markets are closed", and a later search retry replaced a correct
"KRX is live and open" with "closed". The prompt gives only ET and UTC, so
the model did the time-zone arithmetic itself, wrongly. This module does it,
and /ask injects the result whenever a question names a foreign market.

Regular hours only, weekdays; exchange holidays are not modelled, and the
note says so.

The US market has its own block since 2026-12-29 (`us_clock_note`), with its
holidays and early closes from world_context. On 2026-11-25 and twice on
2026-12-24 a right one-line draft ("1:00 PM ET today") was replaced by the
search-only retry with a longer one that listed "$ET and $PM" as tickers:
nothing in the turn supplied the hours, so the draft counted as unsourced.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import world_context as _wc

# name, zone, sessions [(start, end, label)], words that name it
EXCHANGES = [
    ("Korea Exchange (KRX)", "Asia/Seoul",
     [(time(9, 0), time(15, 30), "regular session"), (time(16, 0), time(20, 0), "after-hours session")],
     r"korea|korean|kospi|kosdaq|krx|seoul|kst"),
    ("Tokyo Stock Exchange", "Asia/Tokyo",
     [(time(9, 0), time(11, 30), "morning session"), (time(12, 30), time(15, 30), "afternoon session")],
     r"japan|japanese|tokyo|nikkei|topix|tse|jst"),
    ("Hong Kong Exchange", "Asia/Hong_Kong",
     [(time(9, 30), time(12, 0), "morning session"), (time(13, 0), time(16, 0), "afternoon session")],
     r"hong\s*kong|hang\s*seng|hkex|hkt"),
    ("Shanghai/Shenzhen exchanges", "Asia/Shanghai",
     [(time(9, 30), time(11, 30), "morning session"), (time(13, 0), time(15, 0), "afternoon session")],
     r"china|chinese|shanghai|shenzhen|csi\s*300"),
    ("Taiwan Stock Exchange", "Asia/Taipei",
     [(time(9, 0), time(13, 30), "regular session")], r"taiwan|taiex|twse"),
    ("India NSE/BSE", "Asia/Kolkata",
     [(time(9, 15), time(15, 30), "regular session")], r"india|indian|nifty|sensex|nse|bse"),
    ("Australian Securities Exchange", "Australia/Sydney",
     [(time(10, 0), time(16, 0), "regular session")], r"australia|asx|sydney"),
    ("London Stock Exchange", "Europe/London",
     [(time(8, 0), time(16, 30), "regular session")], r"london|lse|ftse|\buk\s+market"),
    ("Frankfurt (Xetra)", "Europe/Berlin",
     [(time(9, 0), time(17, 30), "regular session")], r"germany|german|frankfurt|xetra|dax"),
]
_NAMES = [(name, zone, sessions, re.compile(r"\b(?:" + words + r")\b", re.I))
          for name, zone, sessions, words in EXCHANGES]


def _status(local: datetime, sessions) -> str:
    if local.weekday() >= 5:
        return "CLOSED (weekend)"
    t = local.time()
    for start, end, label in sessions:
        if start <= t < end:
            return f"OPEN, {label} ({start:%H:%M}-{end:%H:%M} local)"
    nxt = next((s for s in sessions if t < s[0]), None)
    if nxt:
        return f"CLOSED now; next: {nxt[2]} opens {nxt[0]:%H:%M} local today"
    return "CLOSED for the day"


_TIME_WORDS = re.compile(
    r"\b(?:time|o'?clock|open|opens|opened|close|closes|closed|hours|session|right now|live|"
    r"trading now|market(?:s)? (?:is|are) (?:open|closed))\b", re.I)


def clock_note(question: str, now: datetime | None = None) -> str:
    """The WORLD CLOCK block for the exchanges a question names, or ''.
    Only when the question is about time or market hours."""
    if not _TIME_WORDS.search(question or ""):
        return ""
    now = now or datetime.now(ZoneInfo("UTC"))
    if now.tzinfo is None:
        now = now.replace(tzinfo=ZoneInfo("UTC"))
    lines = []
    for name, zone, sessions, rx in _NAMES:
        if not rx.search(question or ""):
            continue
        local = now.astimezone(ZoneInfo(zone))
        lines.append(f"- {name}: local time {local:%I:%M %p %a %b} {local.day} "
                     f"({local.tzname()}). {_status(local, sessions)}.")
    if not lines:
        return ""
    et = now.astimezone(ZoneInfo("America/New_York"))
    return ("WORLD CLOCK, computed by the system just now (authoritative; do not convert time "
            f"zones yourself). New York: {et:%I:%M %p %a %b} {et.day} ET.\n" + "\n".join(lines)
            + "\nExchange holidays are not modelled; say so if it could matter.")


# ---- the US market ---------------------------------------------------------

_US = r"(?:the\s+)?(?:(?:us|u\.s\.|american)\s+)?(?:stock\s+)?(?:markets?|nyse|nasdaq)"
_ASKS_US_RE = re.compile(
    # what time (does the) market close, when does the market open
    r"\b(?:when|what\s+time)\s+(?:(?:does|do|will|is|are)\s+)?" + _US
    + r"\s+(?:going\s+to\s+)?(?:open|close|opens|closes|opening|closing|closed)\b"
    # how long till the market closes, how many hours till market close
    r"|\bhow\s+(?:long|much\s+(?:more\s+)?time|many\s+(?:more\s+)?(?:hours?|hrs?|minutes?|mins?))\s+"
    r"(?:is\s+(?:it|left)\s+|left\s+)?(?:until|till?|before)\s+" + _US + r"\s+(?:open|close|opens|closes)\b"
    # is the market open tomorrow, does the market close early today
    r"|\b(?:is|are|will)\s+" + _US + r"\s+(?:be\s+)?(?:still\s+)?(?:open|closed|closing\s+early)\b"
    r"|\b(?:does|do|will)\s+" + _US + r"\s+(?:close|open)\s+(?:early|(?:at\s+(?:the\s+)?)?(?:normal|regular|usual)\s+time)\b"
    r"|\b(?:does|do)\s+" + _US + r"\s+(?:close|open)\s+(?:today|tomorrow|(?:on\s+)?\w+day)\b"
    # market open tomorrow?
    r"|^\W*(?:(?:us|stock)\s+)?markets?\s+(?:open|closed)\s+(?:today|tomorrow|(?:on\s+)?\w+day)\W*$", re.I)
# The rest of the question may hold only these words. A place, a product, a
# time zone, a date or a holiday past the listed days, or a second question
# is something the block does not answer, and keeps the search as before.
_REST_OK = frozenset("""
a at be bot clanker day early est et eastern exactly friday hey hi hours is it just left like lol man monday morning
mins minutes much my normal now ok okay omni omniwiz on pls please pm am regular right saturday so still sunday
the then this thursday time today tmmr tmr tmrw tomorrow tonight tuesday usual wait wednesday week will yo
""".split())


def asks_us_clock(question: str) -> bool:
    """True when the whole question is when the US stock market is open, on a
    day of the coming week."""
    q = re.sub(r"<@!?\d+>|@\w+", " ", question or "")
    m = _ASKS_US_RE.search(q)
    if not m or len(q) > 160:
        return False
    # "next friday" can be more than a week out: "next" is not on the list
    rest = re.findall(r"[^\W_]+", q[:m.start()] + " " + q[m.end():])
    return all(w.lower() in _REST_OK for w in rest) and not re.search(r"\bon\s+(?!\w+day\b)", m.group(0), re.I)


def _span(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    words = " ".join(w for w in (f"{h} hour{'s' if h != 1 else ''}" if h else "",
                                 f"{m} minute{'s' if m != 1 else ''}" if m or not h else "") if w)
    return words + (f" (about {round(minutes / 60, 1):g} hours)" if h and m else "")


def _clock(hm: tuple[int, int]) -> str:
    return f"{time(*hm):%I:%M %p}".lstrip("0") + " ET"


def _day_line(d: date) -> str:
    iso = d.isoformat()
    name = f"{d:%A %b} {d.day}"
    holiday = _wc.is_us_market_holiday(iso)
    if holiday:
        return f"{name}: closed all day ({holiday})"
    if d.weekday() >= 5:
        return f"{name}: closed (weekend)"
    close = _wc.market_close_time(iso)
    return f"{name}: 9:30 AM to {_clock(close)}" + (" (early close)" if close != (16, 0) else "")


def us_clock_note(question: str, now: datetime | None = None) -> str:
    """The US MARKET CLOCK block for a question about when US stocks trade in
    the regular session, or ''. Also '' on a day the holiday list does not
    cover: the search then answers, as before."""
    if not asks_us_clock(question):
        return ""
    now = now or datetime.now(ZoneInfo("UTC"))
    if now.tzinfo is None:
        now = now.replace(tzinfo=ZoneInfo("UTC"))
    et = now.astimezone(ZoneInfo("America/New_York"))
    today = et.date()
    days = [today + timedelta(days=i) for i in range(8)]
    if any(_wc.is_us_market_holiday(d.isoformat()) is None for d in days):
        return ""

    def at(d: date, hm) -> datetime:
        return datetime.combine(d, time(*hm), ZoneInfo("America/New_York"))

    def minutes_to(t: datetime) -> int:
        return max(1, round((t - et).total_seconds() / 60))

    opens, closes = at(today, (9, 30)), at(today, _wc.market_close_time(today.isoformat()))
    if _wc.is_trading_day(today.isoformat()) and opens <= et < closes:
        status = (f"OPEN. It closes at {_clock(_wc.market_close_time(today.isoformat()))} today, "
                  f"in {_span(minutes_to(closes))}.")
    else:
        nxt = next(d for d in days if _wc.is_trading_day(d.isoformat()) and at(d, (9, 30)) > et)
        gap = minutes_to(at(nxt, (9, 30)))
        status = (f"CLOSED. The next session opens {nxt:%A %b} {nxt.day} at 9:30 AM ET"
                  + (f", in {_span(gap)}." if gap < 24 * 60 else "."))
    return (f"US MARKET CLOCK, computed by the system just now (authoritative; do not work the time out yourself "
            f"and do not search for it). Now: {et:%I:%M %p %A %b} {et.day} ET. Regular session of US stocks "
            f"(NYSE and Nasdaq): {status}\n"
            + "\n".join("- " + _day_line(d) for d in days)
            + "\nAnswer only what was asked, in one or two lines. ET and PM are the time, never tickers.")
