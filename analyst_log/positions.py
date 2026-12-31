"""The trade log read as positions: one reading, used by every reader.

2026-11-11 audit (run 11). On that morning the bot told the room Abe had
gone 13 wins and 11 losses over 30 days. The log held 13 winning closes
and 6 opens with no exit posted. Five winners were counted a second time
as losses, because each reader worked out a trade's outcome from the raw
rows by its own rule:

  - the daily sweep marked every row past its expiry `expired_unknown`,
    closes included, and opens whose close was logged;
  - the W/L tally counted every open carrying that mark as a loss;
  - the /ask trade block printed "[expired, no close alert]" beside an
    open that had its close on the next line;
  - only the profile's Recent trades matched exits to their opens.

`build` is that matching, moved here. A position is one contract from
its first open to its last exit. The sweep, the tally, the trade block
and the profile all read it, so they cannot disagree about whether a
trade was closed.

Pure functions over row dicts: no database access.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import world_context

OPENS = ("open", "add")
EXITS = ("trim", "close")
# A screenshot of a position still held (analyst_log/exit_evidence.py,
# 2026-12-01). It is never an exit. It starts a position when none is open
# for that contract, because it shows the position was opened, and is
# otherwise part of the position it shows.
MARK = "mark"


# A broker's screen names an index option by its weekly root and the member
# by the index: one position was read as two (an entry on SPX that expired
# unsold and a sale on SPXW with no entry).
_WEEKLY_ROOTS = {"SPXW": "SPX", "NDXP": "NDX", "RUTW": "RUT", "VIXW": "VIX"}


def root(ticker: str | None) -> str:
    t = (ticker or "").strip().upper()
    return _WEEKLY_ROOTS.get(t, t)


def symbols_of(ticker: str | None) -> list[str]:
    """Every symbol the log can hold `ticker`'s contracts under."""
    r = root(ticker)
    return [r, *(w for w, t in _WEEKLY_ROOTS.items() if t == r)]


def contract_key(r: dict) -> tuple:
    """(TICKER, strike, 'c' | 'p' | ''). Calls and puts by their letter;
    shares under whatever type the extractor gave them ("stock",
    "unclear", blank) are one key. Expiry is left out here, because a close
    read from a P&L card often has none: `build` tells expiries apart."""
    strike = r.get("strike")
    try:
        strike = float(strike) if strike is not None else None
    except (TypeError, ValueError):
        strike = None
    ct = (r.get("contract_type") or "").lower()
    return (root(r.get("ticker")), strike, ct[:1] if ct in ("call", "put") else "")


def _iso(s) -> date | None:
    try:
        return date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


_NY = ZoneInfo("America/New_York")


def _posted_day(r: dict) -> date | None:
    """The New York day a row was posted (stored times are UTC)."""
    try:
        t = datetime.fromisoformat((r.get("posted_at") or "").replace(" ", "T"))
    except ValueError:
        return _iso(r.get("posted_at"))
    return t.replace(tzinfo=t.tzinfo or timezone.utc).astimezone(_NY).date()


def _session_day(day: date) -> str:
    """The day itself, or the next session on a weekend or a holiday."""
    d = day.isoformat()
    return d if world_context.is_trading_day(d) else world_context.next_trading_day(d)


def _expires_on(day: date) -> date:
    """The day itself, or the session before a weekend or a holiday.
    January 1 is how the reader stores "Jan 2027": the third Friday."""
    if (day.month, day.day) == (1, 1):
        return day + timedelta(days=(4 - day.weekday()) % 7 + 14)
    while day.weekday() > 4 or world_context.is_us_market_holiday(day.isoformat()):
        day -= timedelta(days=1)
    return day


_SAME_DAY_RE = re.compile(r"\b(?:0|zero)\s?-?dte|\btoday|\btonight|\beod\b|\bdail(?:y|ies)\b", re.I)


def expiry_of(r: dict) -> tuple[str | None, bool]:
    """(expiry, stated). A misread expiry before the post is None. One that
    falls on a weekend or a market holiday is the trading day before it.

    `stated` is False for a text post stored as expiring in its own session
    when its words do not say so: the reader's rule for a post that names no
    expiry is "today" (ocr.py, "0DTE default"), so that date is a guess."""
    x, posted = _iso(r.get("expiry")), _posted_day(r)
    if x is None:
        return None, False
    day = _expires_on(x)
    if posted and day < posted:
        if x < posted:
            return None, False
        day = x
    # the reader's "today" is the UTC date, a day on in the evening and no
    # session at a weekend
    default = posted and {posted.isoformat(), _session_day(posted), (r.get("posted_at") or "")[:10]}
    if default and x.isoformat() in default and r.get("extraction_source") == "text" \
            and not _SAME_DAY_RE.search(r.get("caption") or "") and not _says(r, x):
        return _session_day(x), False
    return day.isoformat(), True


def _says(r: dict, x: date) -> bool:
    return bool(re.search(rf"\b0?{x.month}/0?{x.day}\b", r.get("caption") or ""))


def _told_late(r: dict) -> str | None:
    """The expiry of an exit posted after it, when the post itself shows
    one: a screenshot, or words that name the date. A text with neither was
    given the expiry of an older contract when it was stored."""
    x, posted = _iso(r.get("expiry")), _posted_day(r)
    if x is None or posted is None or _expires_on(x) >= posted:
        return None
    return _expires_on(x).isoformat() if r.get("extraction_source") != "text" or _says(r, x) else None


def distinct(events: list[dict]) -> list[dict]:
    """The events without repeats: the same action on the same day with
    the same gain and price is one post read twice (as text and as a
    screenshot, or two screenshots in one message)."""
    seen, out = set(), []
    for e in events:
        k = ((e.get("action") or "").lower(), (e.get("posted_at") or "")[:10],
             e.get("gain_pct"), e.get("price"))
        if k in seen:
            continue
        seen.add(k)
        out.append(e)
    return out


def _expired(expiry: str | None, today: date) -> bool:
    if not expiry or len(expiry) < 10:
        return False
    try:
        return date.fromisoformat(expiry[:10]) < today
    except ValueError:
        return False


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f else None


def plausible_gain(gain, contract_type=None) -> float | None:
    """A logged gain that can be a real result, else None.

    Below -100% is impossible for a long position. A share position does
    not gain more than +300% inside the few weeks this ledger covers:
    those rows are a dollar profit read as a percent (2026-10-09 audit:
    Monsoon's APLD share close stored as +2009% printed his record as
    "0W/14L · avg +245% on closes"). Only a row logged as a call or put
    keeps a larger gain, since a same-day lotto can return 20x; rows the
    extractor could not type ("unclear", blank) are mostly share posts."""
    if gain is None:
        return None
    try:
        g = float(gain)
    except (TypeError, ValueError):
        return None
    if g < -100:
        return None
    if (contract_type or "").lower() not in ("call", "put") and g > 300:
        return None
    return g


# An exit posted within this many days of a trade's end, naming no other
# expiry, is that trade told again or sold in one more part. Later than
# that it belongs to a trade whose entry was not posted.
RETOLD_DAYS = 4
# An exit that names an expiry this close to the one held is the held
# contract with its date misread (12/18 for 12/21). A week apart is the next
# weekly, sold with no entry posted.
MISREAD_DAYS = 6
# How long an option whose expiry was never stated can still be running: it
# is taken as a weekly at most.
UNSTATED_DAYS = 7


class _Lot:
    """One position while it is being built."""

    def __init__(self, key: tuple):
        self.key = key
        self.entry: dict | None = None
        self.opens: list[dict] = []
        self.exits: list[dict] = []
        self.rows: list[dict] = []
        self.stated: set[str] = set()       # the expiries its rows state
        self.guessed: set[str] = set()      # and those only the default gave

    @property
    def closed(self) -> bool:
        return any(_act(e) == "close" for e in self.exits)

    def days_since(self, e: dict) -> int:
        a, b = _posted_day(self.rows[-1]), _posted_day(e)
        return (b - a).days if a and b else 0

    def running(self, e: dict) -> bool:
        """The contract can still be held when `e` is posted."""
        if self.key[2] == "":
            return True
        day = _posted_day(e)
        if self.stated and day:
            return max(self.stated) >= day.isoformat()
        return self.days_since(e) <= UNSTATED_DAYS

    def misread(self, x: str) -> bool:
        return any(abs((_iso(x) - _iso(s)).days) <= MISREAD_DAYS for s in self.stated)

    def add(self, e: dict, act: str) -> None:
        x, stated = expiry_of(e)
        if x:
            (self.stated if stated else self.guessed).add(x)
        self.rows.append(e)
        if act == MARK:
            return
        if act in EXITS:
            i = next((i for i, k in enumerate(self.exits) if _same_exit(k, e)), None)
            if i is None:
                self.exits.append(e)
            elif self.exits[i].get("gain_pct") is None and e.get("gain_pct") is not None:
                # the text gave the price and the screenshot the result
                self.exits[i] = {**self.exits[i], "gain_pct": e["gain_pct"]}
            return
        if self.entry is None:
            self.entry = e
        if not any((_act(o), (o.get("posted_at") or "")[:10], o.get("gain_pct"), o.get("price"))
                   == (act, (e.get("posted_at") or "")[:10], e.get("gain_pct"), e.get("price"))
                   for o in self.opens):
            self.opens.append(e)


def _act(r: dict) -> str:
    return (r.get("action") or "").lower()


def _same_exit(a: dict, b: dict) -> bool:
    """`b` is the sale `a` posted again: the same result or the same price
    out of the same position, on whatever day. A trim and the close after
    it are two sales even at one price."""
    if _act(a) != _act(b) and _act(a) != "close":
        return False
    ga, gb, pa, pb = a.get("gain_pct"), b.get("gain_pct"), _num(a.get("price")), _num(b.get("price"))
    if ga is not None and gb is not None:
        return ga == gb and (pa is None or pb is None or pa == pb)
    if pa is not None and pb is not None:
        return pa == pb
    return (ga, gb, pa, pb) == (None,) * 4 and (a.get("posted_at") or "")[:10] == (b.get("posted_at") or "")[:10]


def _lot_for(lots: list[_Lot], e: dict, act: str) -> _Lot | None:
    """The position `e` belongs to, or None when it starts one.

    Newest first: a position still held whose expiry is the one `e` names,
    then one still held that `e` does not contradict. An exit with neither
    can be a finished trade told again (RETOLD_DAYS)."""
    x, stated = expiry_of(e)
    held = [t for t in reversed(lots) if not t.closed and t.running(e)]
    if act == "open" and lots and lots[0].key[2]:
        # an option bought again after a partial sale has a result of its
        # own. Shares are one holding until a close
        held = [t for t in held if not t.exits]
    if x and stated:
        same = next((t for t in held if x in t.stated), None) or \
            next((t for t in held if not t.stated), None)
        if same is None and act not in OPENS:
            # an entry that names another expiry is another contract; an
            # exit or a screenshot of the position is more likely misread
            same = next((t for t in held if t.misread(x)), None)
    else:
        # a guessed date rules nothing out where the real one is known, but
        # two days' same-day lottos on one strike are two trades
        same = next((t for t in held if t.stated or act not in OPENS
                     or x is None or not t.guessed or x in t.guessed), None)
    if same is not None or act not in EXITS:
        return same
    late = _told_late(e)
    for t in reversed(lots):
        named = t.stated | t.guessed
        if (x or late) in named:
            return t
        if t.exits and not late and (x is None or not named or (not stated and t.stated)) \
                and t.days_since(e) <= RETOLD_DAYS:
            return t
    return None


def build(rows: list[dict], today: date | None = None) -> list[dict]:
    """Positions from one trader's trade rows, oldest first.

    A position is one contract, expiry included, from its first open to the
    close that ends it. `_lot_for` decides which one a row belongs to:
    opens, adds, trims and screenshots join the position held. An open
    after a close starts the next one (for an option, after any sale), and
    so does a row that names another expiry or comes after the contract has
    expired. Exits with no open
    before them are a position with `entry` None (a result posted without
    its entry). Shares carry no expiry, so their position runs until a
    close. A sale posted twice is one exit (`_same_exit`).

    Until 2026-12-31 expiry played no part: a strike bought in October and
    sold in December on another expiry was one trade, so an entry that
    expired unsold read as closed, and shares sold in September and again
    in November were one sale in two parts.

    Rows need `caption` and `extraction_source` for `expiry_of` to tell a
    stated expiry from a guessed one.

    Each position:
      key, ticker, contract_type, strike, expiry
      entry      the first open row, or None
      opens      every open and add row of the position
      exits      every trim and close, in order, each sale once
      rows       every row of the position, repeats of one post included
      marks      the screenshots of it held (action 'mark'), oldest first
      closed     True when one of the exits is a close
      expired    the expiry has passed
      status     "closed" | "open" | "expired_no_exit" | "expired_after_trim"
    """
    today = today or datetime.now(timezone.utc).date()
    lots: dict[tuple, list[_Lot]] = {}
    for r in sorted(rows, key=lambda x: x.get("posted_at") or ""):
        act = _act(r)
        if act not in OPENS and act not in EXITS and act != MARK:
            continue
        key = contract_key(r)
        mine = lots.setdefault(key, [])
        lot = _lot_for(mine, r, act)
        if lot is None:
            lot = _Lot(key)
            mine.append(lot)
            if act == MARK:
                act = "open"        # the screen shows a position not in the log
        lot.add(r, act)

    out = [_position(t, today) for mine in lots.values() for t in mine]
    out.sort(key=lambda p: ((p["entry"] or p["exits"][0]).get("posted_at") or ""))
    return out


def _position(t: _Lot, today: date) -> dict:
    ref = t.entry or t.exits[-1]
    # the expiry most of its rows agree on, the first of them on a tie
    named = [x for x, said in map(expiry_of, [r for r in (t.entry, *t.exits, *t.rows) if r]) if x and said]
    expiry = (max(dict.fromkeys(named), key=named.count) if named
              else next((x for r in (t.entry, *reversed(t.exits), *t.rows) if r
                         for x in [expiry_of(r)[0] or _told_late(r)] if x),
                        # an entry posted after its contract had expired
                        (t.entry or {}).get("expiry") or None))
    expired = _expired(expiry, today)
    if t.closed:
        status = "closed"
    elif expired:
        status = "expired_after_trim" if t.exits else "expired_no_exit"
    else:
        status = "open"
    return {
        "key": t.key, "ticker": t.key[0], "strike": t.key[1],
        "contract_type": (ref.get("contract_type") or "").lower() or None,
        "expiry": expiry, "entry": t.entry, "opens": t.opens, "exits": t.exits,
        "rows": t.rows, "marks": [r for r in t.rows if _act(r) == MARK],
        "closed": t.closed, "expired": expired, "status": status,
    }


def position_of(positions: list[dict]) -> dict[int, dict]:
    """Row id -> the position that row belongs to."""
    out: dict[int, dict] = {}
    for p in positions:
        for r in p["rows"]:
            if r.get("id") is not None:
                out[int(r["id"])] = p
    return out


def entry_price(p: dict, before: str | None = None) -> float | None:
    """The price of the position's first open that carries one. A caller's
    alert and his mention of the same trade in the main chat are one
    position, and the mention often comes first with no price. `before`
    leaves out what was posted after an exit.

    The price on a screenshot of an option held is what it was worth then,
    and the return beside it says what was paid (replayed 2026-12-31: 28 of
    31 screens with a logged entry gave that entry to within 5 points)."""
    entry = p.get("entry") or {}
    for o in [entry, *(p.get("opens") or [])]:
        if before and (o.get("posted_at") or "") > before:
            continue
        # an add at a later price is not the entry
        if _act(o) == MARK or (o is not entry and _act(o) != "open"):
            continue
        px = _num(o.get("price"))
        if px is not None and not _is_level(px, p):
            return px
    for m in p.get("marks") or []:
        px, g = _num(m.get("price")), plausible_gain(m.get("gain_pct"), p.get("contract_type"))
        if px and g is not None and g > -100 and p.get("contract_type") in ("call", "put") \
                and not (before and (m.get("posted_at") or "") > before) and not _is_level(px, p):
            return round(px / (1 + g / 100), 2) or None
    return None


def _is_level(price: float, p: dict) -> bool:
    """An option "price" near its strike is the stock's price, not the
    premium ("buying the 410c at 401")."""
    return bool((p.get("contract_type") or "") in ("call", "put") and p.get("strike")
                and price >= 0.8 * abs(p["strike"]))


def dollars_per_contract(p: dict, exit_row: dict, gain: float | None) -> float | None:
    """What one option contract made or lost on this exit, from the logged
    entry and exit prices, or from the entry price and the logged gain.
    None for shares and when the entry price was never logged."""
    if (p.get("contract_type") or "") not in ("call", "put"):
        return None
    ep = entry_price(p)
    if ep is None:
        return None
    xp = _num(exit_row.get("price"))
    if xp is not None:
        return round((xp - ep) * 100, 2)
    if gain is None:
        return None
    return round(ep * gain, 2)


def last_mark_gain(p: dict) -> float | None:
    """The gain on the newest screenshot of the position held, when it is
    the newest event of the position (no trim or close after it)."""
    marks = p.get("marks") or []
    if not marks:
        return None
    last = marks[-1]
    after = [e for e in p.get("exits") or [] if (e.get("posted_at") or "") > (last.get("posted_at") or "")]
    if after:
        return None
    return plausible_gain(last.get("gain_pct"), p.get("contract_type"))


def should_be_marked_expired(rows: list[dict], today: date | None = None) -> set[int]:
    """The ids of open and add rows whose position expired with no exit
    posted, and of a mark that started such a position. These, and only
    these, carry `inferred_status = 'expired_unknown'`."""
    ids: set[int] = set()
    for p in build(rows, today):
        if p["status"] != "expired_no_exit":
            continue
        ids.update(int(r["id"]) for r in p["opens"] if r.get("id") is not None)
        ids.update(int(r["id"]) for r in p["rows"]
                   if r.get("id") is not None and (r.get("action") or "").lower() in OPENS)
    return ids


def distinct_trades(rows: list[dict]) -> list[dict]:
    """Rows across contracts without repeats: `distinct` per contract."""
    by_key: dict[tuple, list[dict]] = {}
    for r in rows:
        by_key.setdefault(contract_key(r), []).append(r)
    return [e for events in by_key.values() for e in distinct(events)]
