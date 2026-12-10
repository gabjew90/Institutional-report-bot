"""What a contract was worth at expiry, when no exit was posted (2026-11-20).

A position that expired with no trim or close posted has an unknown result
in the trade log: the trader may have sold it, or held it to zero. One part
is not unknown. The underlying's close on expiry day against the strike says
whether the contract finished out of the money, worth nothing to anyone
still holding it, or in the money.

Over the 45 days to 2026-11-20 the room had 157 such positions. For 155 the
close was available: 113 finished out of the money and 42 in the money.

This states a fact about the contract, not about the trader. A contract
that finished worthless may have been sold earlier at a gain or a loss that
was never posted. The record says "expired worthless with no exit posted",
never "lost".

The close is stored once, by the daily sweep, on the day after expiry
(`analyst_trades.expiry_close`). Reading it later would be wrong after a
stock split, because the price feed restates old closes and a stored strike
is never restated. For the same reason a close far from the strike (outside
strike_check.BAND) is not stored: it is more likely a restated price or a
misread strike than a result.

The volatility index is the exception to "the close" (2026-12-09). Its
options stop trading the day before expiry and settle on a quotation taken
at the open of expiry day, a Wednesday, which no feed here carries. The
figure stored for them is the index's open that morning, and only when the
strike is at least SETTLE_MARGIN away from it, so a contract near the money
stays unknown. A stored expiry that is not a Wednesday is not a real
volatility-index expiry (the one such row in the log carries its post date)
and is not priced.
"""
from __future__ import annotations

from datetime import date

WORTHLESS = "worthless"
IN_MONEY = "in_money"
# How far a volatility-index strike must sit from the expiry morning's open
# before the open decides the result. The settlement quotation has printed
# more than a point away from the open on a level in the teens.
SETTLE_MARGIN = 0.15
# The expiries whose stored close can be a stale read (2026-12-09). Until
# that day a bar read while its day was still running was kept under that
# day's key for the life of the process, so the next morning's sweep stored
# the close of the day before (a read before the open) or a price from the
# middle of the session. Closes were first stored on 11-20 and the cache
# was fixed on 12-09. Measured on 12-10 against the feed: of 260 stored
# symbol-and-day closes, 13 were the day before's (18 rows) and 4 sat
# inside the expiry day's range away from its close (8 rows), stocks as
# well as indexes.
RECHECK_FROM, RECHECK_TO = "2026-11-20", "2026-12-09"
# Two prices are the same figure within this share (the stored value is
# rounded to four places and an index's is scaled).
_SAME = 0.0006


def intrinsic(contract_type, strike, close) -> float | None:
    """The contract's value per share at expiry, None when it cannot be
    worked out (no close stored, no strike, not a call or a put)."""
    kind = (contract_type or "").strip().lower()[:1]
    try:
        k, px = float(strike), float(close)
    except (TypeError, ValueError):
        return None
    if kind not in ("c", "p") or k <= 0 or px <= 0:
        return None
    return max(0.0, px - k) if kind == "c" else max(0.0, k - px)


def state(contract_type, strike, close) -> str | None:
    """WORTHLESS, IN_MONEY, or None when unknown."""
    v = intrinsic(contract_type, strike, close)
    if v is None:
        return None
    return IN_MONEY if v > 0 else WORTHLESS


def _open_settled(tk: str, day: str, strike: float, open_on) -> float | None:
    """The figure a morning-settled contract is judged against, or None
    when it cannot be judged (see the module docstring)."""
    try:
        if date.fromisoformat(day).weekday() != 2:
            return None
        px = open_on(tk, day)
    except Exception:
        return None
    if not px or abs(strike - px) < SETTLE_MARGIN * px:
        return None
    return px


def closes_for(rows: list[dict], price_on=None, open_on=None) -> dict[int, float]:
    """row id -> the underlying's close on the row's expiry day, for rows
    with a ticker, a strike, an expiry and a call or put. Blocking (the
    price feed): call it from a worker thread.

    A row whose close cannot be found, or sits outside the plausible band
    around the strike, is left out and stays unknown. A morning-settled
    root gets the expiry morning's open under `_open_settled`'s limits."""
    from analyst_log import strike_check
    price_on = price_on or strike_check.price_on
    open_on = open_on or strike_check.open_on
    out: dict[int, float] = {}
    for r in rows:
        tk = (r.get("ticker") or "").strip().upper()
        day = str(r.get("expiry") or "")[:10]
        if not tk or len(day) != 10 or (r.get("contract_type") or "").lower() not in ("call", "put"):
            continue
        try:
            strike = float(r.get("strike"))
        except (TypeError, ValueError):
            continue
        if strike <= 0:
            continue
        if tk in strike_check.OPEN_SETTLED:
            px = _open_settled(tk, day, strike, open_on)
            if px:
                out[int(r["id"])] = round(float(px), 4)
            continue
        try:
            px = price_on(tk, day)
        except Exception:
            px = None
        if px and strike_check.fits(strike, px, strike_check.band_for(tk)):
            out[int(r["id"])] = round(float(px), 4)
    return out


def _same(a: float, b: float | None) -> bool:
    return bool(b) and abs(a - b) <= _SAME * abs(b)


def _window_bars(sym: str) -> list[dict]:
    from datetime import timedelta
    from report.market_data import fetch_price_history
    start = (date.fromisoformat(RECHECK_FROM) - timedelta(days=10)).isoformat()
    end = (date.fromisoformat(RECHECK_TO) + timedelta(days=2)).isoformat()
    # unadjusted: a dividend paid since would lower every earlier close
    return fetch_price_history(sym, start, end, adjust=False) or []


def corrections(rows: list[dict], bars_for=None) -> tuple[dict[int, tuple[float, float]], int]:
    """({row id: (stored close, the expiry day's close)}, rows that could
    not be read) for stored closes that are a stale read. Blocking (the
    price feed): call it from a worker thread.

    A stored close is corrected only when it carries the mark of the stale
    read: it equals the close of the session before expiry day, or expiry
    day traded and the stored figure sits inside that day's range. Any
    other difference is left alone, because it is more likely a price the
    feed has restated since (a split) than a stale read. The corrected
    close must also fit the plausible band around the strike, as a first
    store must. Morning-settled roots store an open and are not rechecked."""
    from analyst_log import strike_check
    bars_for = bars_for or _window_bars
    fixes: dict[int, tuple[float, float]] = {}
    unread = 0
    hist: dict[str, list[dict]] = {}
    for r in rows:
        tk = (r.get("ticker") or "").strip().upper()
        day = str(r.get("expiry") or "")[:10]
        if tk in strike_check.OPEN_SETTLED or tk in strike_check._UNPRICED:
            continue
        try:
            stored, strike = float(r.get("expiry_close")), float(r.get("strike"))
        except (TypeError, ValueError):
            continue
        sym, scale = strike_check._INDEX.get(tk, (tk, 1.0))
        if sym not in hist:
            try:
                hist[sym] = bars_for(sym)
            except Exception:
                hist[sym] = []
        bars = [b for b in hist[sym] if b.get("date", "") <= day and b.get("close")]
        if not bars:
            unread += 1
            continue
        bar = bars[-1]
        close = float(bar["close"]) * scale
        if _same(stored, close):
            continue
        before = float(bars[-2]["close"]) * scale if len(bars) > 1 else None
        in_range = (bar.get("date") == day and bar.get("low") and bar.get("high")
                    and float(bar["low"]) * scale * (1 - _SAME) <= stored
                    <= float(bar["high"]) * scale * (1 + _SAME))
        if not (_same(stored, before) or in_range):
            continue
        if strike > 0 and strike_check.fits(strike, close, strike_check.band_for(tk)):
            fixes[int(r["id"])] = (stored, round(close, 4))
    return fixes, unread
