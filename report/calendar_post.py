"""One omni-calendar post: what Discord and X are both given.

Builds the full day, reads what the room and the banks said about the
companies reporting, lets calendar_editorial choose, and prices only the
names it chose. Every job that posts the calendar calls `build` (owner,
2026-12-30). CALENDAR_FULL_SHEET=true returns the long sheet that ran before.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

import db
from report import calendar_data, news_data
from report.calendar_data import EarnRow
from report.calendar_editorial import BELLWETHERS, NOT_IN_FEED, ROOM_DAYS, Edition, edit, why_shown

log = logging.getLogger(__name__)

# Channels where a ticker-shaped word is a team, a player or something else.
_OFF_TOPIC_CHANNELS = (
    1537498564090134538,   # fantasy football
    1317744932974235658,   # gambling
    1410655131631878174,   # fitness
    1448522270535585912,   # cooking
)
# Sources that relay banks rather than being one ("ZeroHedge summarizing
# JPMorgan" is not JPMorgan's note).
_NOT_BANKS = ("the market ear", "market ear", "tme", "zerohedge", "zero hedge", "fx daily", "lseg",
              "london stock exchange", "reuters", "thomson reuters", "bloomberg")
# Openings of one bank's names, where the first word does not already do it.
_BANK_NAMES = (("j.p. morgan", "jpmorgan"), ("jp morgan", "jpmorgan"), ("jpm", "jpmorgan"), ("gs", "goldman"),
               ("ms", "morgan"), ("db", "deutsche"), ("citigroup", "citi"), ("citibank", "citi"),
               ("bank of america", "bofa"), ("baml", "bofa"), ("merrill", "bofa"), ("royal bank of canada", "rbc"),
               ("bank j. safra", "safra"), ("j. safra", "safra"))

# Seconds Yahoo gets for each round of report dates when Nasdaq is down.
DATE_CHECK_S = 30.0

_LINK_RE = re.compile(r"https?://\S+|<[^>]+>")
_LOWER_RE = re.compile(r"(?<![\w$@/.])[a-z]{3,5}(?!\w)")
_CAPS_RE = re.compile(r"(?<![\w$])[A-Z]{2,5}(?!\w)")
_EXPLICIT_RE = re.compile(r"\$([A-Za-z]{1,5})\b|^\s*fc\s+([A-Za-z]{1,5})\b", re.IGNORECASE)


def _named(text: str) -> tuple[set[str], set[str]]:
    """(every symbol a message names, those named as a cashtag or a chart
    command). A lowercase word counts when it is a listed symbol that is no
    English word, or one the room types as a ticker."""
    from discord_bot import ask_router as ar, listed_symbols as ls
    from scripts.profile_facts import tickers_named
    text = _LINK_RE.sub(" ", text or "")
    explicit = {(a or b).upper() for a, b in _EXPLICIT_RE.findall(text)}
    out = set(tickers_named([text])) | explicit
    for w in _LOWER_RE.findall(text) + _CAPS_RE.findall(text):
        low = w.lower()
        if ar.free_ticker(low) or (w == low and not ar._is_word(low)):
            if ls.is_listed(w.upper()):
                out.add(w.upper())
    return out, explicit


def room_members(now: datetime | None = None, days: int = ROOM_DAYS) -> dict[str, int]:
    """Symbol -> how many different members named it in chat, in a question to
    the bot or in a logged trade over the last `days`. A symbol nobody named
    as a cashtag, a chart command or a trade is left out ("ARR" is mostly
    revenue)."""
    from discord_bot.ask_router import asker_text
    now = now or datetime.now(timezone.utc)
    since, until = ((now - timedelta(days=d)).strftime("%Y-%m-%dT%H:%M:%S") for d in (days, 0))
    who: dict[str, set[int]] = {}
    sure: set[str] = set()
    conn = db.get_connection()
    marks = ",".join("?" * len(_OFF_TOPIC_CHANNELS))
    rows = conn.execute(
        "SELECT author_id, content FROM chat_messages WHERE posted_at >= ? AND posted_at < ? "
        f"AND content IS NOT NULL AND channel_id NOT IN ({marks})",
        (since, until, *_OFF_TOPIC_CHANNELS)).fetchall()
    for author, text in rows:
        named, explicit = _named(text)
        sure |= explicit
        for s in named:
            who.setdefault(s, set()).add(author)
    for author, text in conn.execute(
            "SELECT asker_user_id, question FROM ask_bot_answers WHERE answered_at >= ? AND answered_at < ? "
            f"AND channel_id NOT IN ({marks})",
            (since.replace("T", " "), until.replace("T", " "), *_OFF_TOPIC_CHANNELS)).fetchall():
        for s in _named(asker_text(text or ""))[0]:     # not the message replied to
            who.setdefault(s, set()).add(author)
    for author, ticker in conn.execute(
            "SELECT author_id, ticker FROM analyst_trades WHERE is_trade = 1 AND ticker IS NOT NULL "
            "AND posted_at >= ? AND posted_at < ?", (since, until)).fetchall():
        sure.add(ticker.upper())
        who.setdefault(ticker.upper(), set()).add(author)
    return {s: len(a) for s, a in who.items() if s in sure}


def _bank(source: str) -> str:
    """One name per bank: "Mizuho Securities USA" is Mizuho. "" for a source
    that is not a bank."""
    low = (source or "").strip().lower()
    if not low or low.startswith(_NOT_BANKS):
        return ""
    for start, bank in _BANK_NAMES:
        if re.match(re.escape(start) + r"\b", low):
            return bank
    words = low.split()
    return " ".join(words[:2]) if words[0] == "bank" else words[0]


def bank_coverage(days: int = calendar_data.EARN_COVERAGE_DAYS) -> dict[str, int]:
    """Symbol -> how many different banks wrote earnings content on it."""
    return {s: len({_bank(h) for h in houses} - {""})
            for s, houses in db.earnings_coverage(days=days).items()}


def _best_effort(what, fn) -> dict:
    try:
        return fn()
    except Exception as e:
        log.warning(f"calendar: {what} unavailable, chosen without it ({e})")
        return {}


def _price(edition: Edition, date_iso: str) -> None:
    """Implied moves and logos for the names shown. Neither is a condition:
    a name that will not price is on the sheet for another reason."""
    first = True
    for session, picks in (("bmo", edition.bmo), ("amc", edition.amc)):
        for p in picks:
            if not first and calendar_data._MOVE_PACE_S:
                time.sleep(calendar_data._MOVE_PACE_S)
            first = False
            try:
                p.implied_move = calendar_data._implied_move_fetch(p.symbol, date_iso, session)
            except Exception as e:
                log.info(f"calendar: implied move {p.symbol} raised ({e})")
    picks = edition.bmo + edition.amc
    logos = _best_effort("logos", lambda: calendar_data._resolve_logos([p.symbol for p in picks], {}))
    for p in picks:
        p.logo = logos.get(p.symbol) or b""


@dataclass
class Post:
    day: calendar_data.CalendarDay      # bmo and amc hold the names shown
    edition: Edition | None             # None = the long sheet
    png: bytes
    caption: str | None                 # None = nothing worth a post on X

    def signature(self) -> str:
        """Changes when what the sheet shows changes."""
        base = calendar_data.lineup_signature(self.day)
        if self.edition is None:
            return base
        import hashlib
        e = self.edition
        shown = [(v.time_et, v.title, v.detail) for v in e.events] + [p.symbol for p in e.tbd] + [e.econ_note, e.next_up]
        moves = [(p.symbol, p.implied_move) for p in e.bmo + e.amc]
        return hashlib.sha1(repr((e.date_iso, e.is_holiday, e.earnings_available, e.quiet, shown, moves,
                                  [p.symbol for p in e.bmo])).encode()).hexdigest()[:16]

    def lineup_json(self) -> str:
        """The stored record: the names shown under bmo and amc as before,
        every economic row the feeds gave, and what was left out and why."""
        import json
        data = json.loads(calendar_data.lineup_json(self.day))
        if self.edition is not None:
            e = self.edition
            data["edition"] = {
                "events": [asdict(v) for v in e.events], "tbd": [p.symbol for p in e.tbd],
                "reasons": {p.symbol: list(p.reasons) for p in e.bmo + e.amc + e.tbd},
                "quiet": e.quiet, "next_up": e.next_up, "econ_note": e.econ_note, "removed": e.removed}
        return json.dumps(data, default=str)


def _elsewhere(day) -> list[EarnRow]:
    """Companies that could belong on the sheet and that Finnhub does not have
    on this day: those it has within eight days, and the ones always shown,
    which it can lack altogether (TSMC). Nine of the 111 companies on the 60
    replayed sheets were there from Nasdaq's list alone."""
    mid = datetime.strptime(day.date_iso, "%Y-%m-%d")
    syms = set(BELLWETHERS) | set(news_data._MAJOR_TICKERS)
    # a few days at a time: Finnhub cuts a long answer at 1,500 rows
    for a in (-8, -4, 1, 5):
        span = [(mid + timedelta(days=n)).strftime("%Y-%m-%d") for n in (a, a + 3)]
        rows = news_data.fetch_earnings_calendar_all(*span) or []
        if len(rows) >= 1500:
            log.warning(f"calendar: Finnhub cut its list for {span}, a company on the wrong date can be missed")
        syms |= {(r.get("symbol") or "").strip() for r in rows}
    syms = sorted(syms - {""} - {r.symbol for r in day.bmo + day.amc})
    # Stored sizes only, old ones included: a company this large stays large,
    # and a season's two weeks hold over a thousand names to look up.
    caps = db.get_market_caps(syms, max_age_days=120)
    return [EarnRow(s, str((caps.get(s) or {}).get("name") or s), float((caps.get(s) or {}).get("cap") or 0))
            for s in syms]


def _date_by_yahoo(day, members: dict, houses: dict) -> None:
    """Nasdaq is the second source on a report's date and session. It stopped
    answering on 2026-12-29, and Finnhub alone had Delta a day early and
    JPMorgan after the close (both companies had announced otherwise). On such
    a day Yahoo decides for every name the sheet could show: one it does not
    date here is left out like any other unconfirmed one, one it does is added,
    and its session wins. When Yahoo answers for under half of them it is down
    too, and Finnhub's rows stand: a sheet with no companies would be the
    larger error."""
    def wanted(r):
        return why_shown(r.symbol, r.cap_musd, int(members.get(r.symbol, 0)), int(houses.get(r.symbol, 0)))
    ours = [(s, r) for s in ("bmo", "amc") for r in getattr(day, s) if wanted(r)]
    other = [("", r) for r in _best_effort("other report dates", lambda: _elsewhere(day)) if wanted(r)]
    listed, ask = [r.symbol for _, r in ours], {r.symbol for _, r in ours + other}
    # the day's own rows first, and once more for those Yahoo did not answer
    dates: dict[str, dict] = {}
    for syms in (listed, [r.symbol for _, r in other], listed):
        syms = [s for s in syms if s.upper() not in dates]
        dates.update(calendar_data.yahoo_report_dates(syms, budget_s=DATE_CHECK_S) if syms else {})
    if 2 * len(dates) < len(ask):
        log.warning(f"calendar: {day.date_iso}: Nasdaq down, Yahoo answered {len(dates)} of {len(ask)}, "
                    f"report dates are Finnhub's alone: {listed}")
        return
    since = (datetime.strptime(day.date_iso, "%Y-%m-%d") - timedelta(days=21)).strftime("%Y-%m-%d")
    unknown, refused, added, moved = [], {}, [], []
    for was, r in ours + other:
        here = dates.get(r.symbol.upper(), {})
        if day.date_iso not in here:
            near = [d for d in here if d >= since]
            if was and near:               # it reports on another day
                refused[r.symbol] = max(near)
                getattr(day, was).remove(r)
            elif was:
                unknown.append(r.symbol)
            continue
        now = here[day.date_iso]
        r.session_confirmed = bool(now) or r.session_confirmed
        if was:
            if now in ("", was):
                continue
            getattr(day, was).remove(r)
            moved.append(r.symbol)
        else:
            added.append(r.symbol)
        getattr(day, now or "amc").append(r)
    day.finnhub_only_kept = sorted({*day.finnhub_only_kept, *unknown})
    day.finnhub_only_refused = {**day.finnhub_only_refused, **refused}
    log.info(f"calendar: {day.date_iso}: Nasdaq down, {len(ask)} names dated by Yahoo. "
             f"On another day {refused}, no date {unknown}, added {added}, session changed {moved}")


def build(date_iso: str) -> Post:
    """Everything one calendar post needs. Network and database: run it off
    the event loop."""
    from config import settings
    from report import calendar_caption, calendar_render, calendar_sheet, x_client
    if settings.calendar_full_sheet:
        day = calendar_data.build_calendar_day(date_iso)
        return Post(day, None, calendar_render.render_calendar_png(day),
                    None if x_client.calendar_is_empty(day) else calendar_caption.calendar_caption(day))
    day = calendar_data.build_calendar_day(date_iso, full=True)
    members = _best_effort("room interest", room_members)
    houses = _best_effort("bank coverage", bank_coverage)
    if not day.nasdaq_checked:
        _date_by_yahoo(day, members, houses)
    e = edit(day, members, houses)
    _price(e, date_iso)
    for _, what, why in e.removed:
        if why == NOT_IN_FEED:
            log.warning(f"calendar: {date_iso}: the agency schedule in world_context lists {what} and the live "
                        "feed does not. Left out: check whether the agency moved it")
    pool = {r.symbol: r for r in day.bmo + day.amc}
    total = (len(day.bmo) + day.dropped_bmo, len(day.amc) + day.dropped_amc)
    for r in pool.values():
        r.implied_move, r.logo = None, b""
    for p in e.bmo + e.amc:
        pool[p.symbol].implied_move, pool[p.symbol].logo = p.implied_move, p.logo
    day.bmo = [pool[p.symbol] for p in e.bmo]
    tbd = {p.symbol for p in e.tbd}
    day.amc = [pool[p.symbol] for p in e.amc] + [r for s, r in pool.items() if s in tbd]
    day.dropped_bmo, day.dropped_amc = total[0] - len(day.bmo), total[1] - len(day.amc)
    log.info(f"calendar: {date_iso} shows {len(e.events)} event(s) and {len(day.bmo)}+{len(day.amc)} "
             f"companies of {sum(total)}, {len(e.removed)} row(s) left out{', quiet day' if e.quiet else ''}")
    something = bool(e.events or day.bmo or day.amc or e.quiet)
    return Post(day, e, calendar_sheet.render(e), calendar_sheet.caption(e) if something else None)
