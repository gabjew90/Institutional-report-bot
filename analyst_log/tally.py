"""The trade log read as a record: one count, for one trader, a channel
or the whole room (2026-11-20, audit run 13 design 3).

On 2026-11-19 the room was given three records for one trader in one day:
"4W / 6L, 40% win rate" from the caller tally, "45W/15L" on his profile
line, and his rows hold 61 winning closes and 1 losing. Each reader
counted its own way:

  - the caller tally read only rows posted in the caller's alert channel,
    so an alert whose exit he posted in the main chat counted as an open
    that expired with no exit, a loss;
  - the member record counted closes and trims with no opens at all;
  - the profile line read the points ledger, which pairs entries and
    closes by its own rule;
  - "the win rate of the member channel" was answered with the two
    callers, and "returns on puts this month" with row counts from a
    query the model wrote ("67 wins and 4 losses", room: "that has to be
    inaccurate").

`build` is the one count. Positions come from `analyst_log/positions.py`,
built per trader from every row that trader posted in any channel, so an
exit is matched to its open wherever each was posted.

Three things are counted apart (2026-12-31, owner: "selling a quarter of a
position four times shouldn't earn four wins"). Until then every close with
a gain above 0 was a win.

  realized exit    a confirmed sale, a partial one (trim) included
  winning trade    one completed position with a positive result (`wins`)
  winning callout  a winning trade whose entry was posted before its first
                   exit (`callout_wins`)

A position is completed by a close. Position sizes are not in the log, so
the result of one sold in parts is known only as far as its exits agree:

  win       every exit has a gain and none is below 0
  loss      every exit has a loss and none is above 0
  unsettled its exits point both ways, or some carry no result: the whole
            is unknown and is in no win rate
  flat      no exit carries a result
  sold in   trims posted and no close, and the contract has expired: the
  part      rest is unknown (`sold_in_part`)

The size of a win is stated (`gain_pct`) only when the position had one
exit result. Averages leave the others out.

  expired   a position opened in the window that passed its expiry with
            no trim or close posted. The outcome is unknown: it counts
            with the losses in the win rate and is always its own figure.
            Where the sweep stored the underlying's close on expiry day,
            the contract is also counted as `expired_worthless` or
            `expired_in_money` (expiry_outcome.py), and
            `win_rate_worthless_pct` counts only the worthless ones as
            losses, once every such expiry is priced.
  shown up  a position that expired with no exit posted, whose newest
            event is a screenshot of it held at a gain (`shown_up_no_exit`,
            2026-12-01). Until then those screenshots were stored as
            winning closes: 150 of the room's 227 "wins" over 30 days. The
            outcome is unknown either way, so the owner's rule is its own
            figure, in no win rate.
  open      a position opened in the window, not expired, not closed

A trade is counted by the day of its last exit, an expiry and an open by
the day the position was opened. A gain that cannot be a result
(positions.plausible_gain) is left out and counted in `discarded`.

Pure functions over row dicts: no database access.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from statistics import median

from analyst_log import expiry_outcome as X
from analyst_log import positions as P
from analyst_log import trade_gate as G

KINDS = ("call", "put", "other")


def _ts(s) -> str:
    """A timestamp as 'YYYY-MM-DDTHH:MM:SS': stored rows carry 'T' and an
    offset, SQLite's datetime('now') a space."""
    return (s or "")[:19].replace(" ", "T")


def trader_of(r: dict):
    """Who a row belongs to: the Discord id, never a display name."""
    if r.get("_trader") is not None:
        return r["_trader"]
    if r.get("author_id") is not None:
        return int(r["author_id"])
    return "name:" + (r.get("caller") or r.get("author") or "").strip().lower()


def _kind(p: dict) -> str:
    return {"c": "call", "p": "put"}.get(p["key"][2], "other")


def _zero() -> dict:
    return {"exits": 0, "winning_exits": 0, "losing_exits": 0, "wins": 0, "losses": 0, "callout_wins": 0,
            "unsettled": 0, "sold_in_part": 0, "flat": 0, "expired_no_exit": 0, "expired_worthless": 0,
            "expired_in_money": 0, "shown_up_no_exit": 0, "open": 0, "opened": 0}


def _expiry_of(r: dict) -> str | None:
    """A row's expiry, unless it lies before the post (a misread year)."""
    x = (r.get("expiry") or "")[:10]
    return x if len(x) == 10 and x >= (r.get("posted_at") or "")[:10] else None


def trades_of(p: dict) -> list[dict]:
    """The trades one position holds: its exits, split where they name
    different expiries. The contract key leaves expiry out, so the same
    strike sold on two expiry days is one position there and two trades
    here. Each: `exits` in order, `entries` the opens that can belong to
    it."""
    named = [x for x in dict.fromkeys(_expiry_of(e) for e in p["exits"]) if x]
    if len(named) < 2 or p["key"][2] == "":
        groups = [(named[0] if named else None, list(p["exits"]))]
    else:
        by: dict = {x: [] for x in named}
        last = named[0]
        for e in p["exits"]:
            last = _expiry_of(e) or last
            by[last].append(e)
        groups = list(by.items())
    opens = [r for r in p["opens"] if (r.get("action") or "").lower() in P.OPENS]
    return [{"expiry": x, "exits": ex,
             "entries": [o for o in opens if not x or not _expiry_of(o) or _expiry_of(o) == x]}
            for x, ex in groups if ex]


def _gain(r: dict, contract_type, has_entry: bool) -> float | None:
    """A row's gain when it can be a result: possible at all, and not an
    option gain over the writer's cap with no entry logged, which older
    rows and partial sales can still carry."""
    return P.plausible_gain(G.gain_or_none(r.get("gain_pct"), contract_type, has_entry), contract_type)


def result_of(exits: list[dict], contract_type=None, has_entry: bool = True) -> dict:
    """The result of a completed trade from its exits: `kind` win, loss,
    unsettled, flat or discarded, and `gain_pct` when one figure covers the
    whole trade."""
    gains, blank, bad = [], 0, 0
    for e in exits:
        if e.get("gain_pct") is None:
            blank += 1
            continue
        g = _gain(e, contract_type, has_entry)
        if g is None:
            bad += 1
        else:
            gains.append(g)
    if bad and not gains:
        return {"kind": "discarded", "gain_pct": None}
    if not any(gains):
        return {"kind": "flat", "gain_pct": None}
    if blank or bad or min(gains) < 0 < max(gains):
        return {"kind": "unsettled", "gain_pct": None}
    return {"kind": "win" if max(gains) > 0 else "loss",
            "gain_pct": gains[0] if len(set(gains)) == 1 else None,
            "gain_range": (min(gains), max(gains))}


def _posted_before(entries: list[dict], exits: list[dict]) -> bool:
    first = min(_ts(e.get("posted_at")) for e in exits)
    return any(_ts(o.get("posted_at")) < first for o in entries)


def _trade(p: dict, t: dict | None, res: dict | None, trader) -> dict:
    last = t["exits"][-1] if t else None
    ref = last or p["entry"]
    # the entry price of this trade, never of another expiry's
    ep = P.entry_price(p if t is None else {"entry": (t["entries"] or [None])[0], "opens": t["entries"]})
    out = {
        "trader": trader,
        "ticker": p["ticker"] or None,
        "contract_type": p["contract_type"],
        "strike": p["strike"],
        "expiry": (t or {}).get("expiry") or p["expiry"],
        "posted_at": ref.get("posted_at"),
        "entry_price": ep,
    }
    if t is not None:
        one = len(t["exits"]) == 1
        out["gain_pct"] = res["gain_pct"]
        out["gain_range"] = res.get("gain_range")
        out["exits"] = len(t["exits"])
        out["exit_price"] = (last.get("price") or None) if one else None
        out["usd_per_contract"] = (P.dollars_per_contract({**p, "entry": (t["entries"] or [None])[0],
                                                           "opens": t["entries"]}, last, res["gain_pct"])
                                   if one else None)
        out["callout"] = _posted_before(t["entries"], t["exits"])
    return out


def _rate(c: dict) -> float | None:
    decided = c["wins"] + c["losses"] + c["expired_no_exit"]
    return round(100.0 * c["wins"] / decided, 1) if decided else None


def _rate_worthless(c: dict) -> float | None:
    """Wins over the trades with a result plus the positions whose contract
    expired worthless with no exit posted. None unless every such expiry
    has its outcome, so the figure never mixes known and unknown."""
    if not c["expired_no_exit"] or c["expired_worthless"] + c["expired_in_money"] != c["expired_no_exit"]:
        return None
    decided = c["wins"] + c["losses"] + c["expired_worthless"]
    return round(100.0 * c["wins"] / decided, 1) if decided else None


def build(rows: list[dict], *, since: str, until: str | None = None, today: date | None = None,
          contract_type: str | None = None, ticker: str | None = None, in_scope=None) -> dict:
    """The record of the positions in `rows`.

    `rows` reach back before `since` so an exit inside the window finds
    its open. `since` and `until` are UTC timestamps. `contract_type`
    'call' or 'put' and `ticker` keep only those positions. `in_scope`
    takes a position and says whether it belongs (a channel, a caller's
    alerts). Positions are still built from all of a trader's rows.
    """
    today = today or datetime.now(timezone.utc).date()
    lo, hi = _ts(since), _ts(until) if until else None

    def _in(r: dict | None) -> bool:
        t = _ts((r or {}).get("posted_at"))
        return bool(t) and t > lo and (hi is None or t <= hi)

    by_trader: dict = {}
    for r in rows:
        by_trader.setdefault(trader_of(r), []).append(r)

    want = (contract_type or "").lower()[:1]
    tick = (ticker or "").upper()
    total = _zero()
    kinds = {k: _zero() for k in KINDS}
    traders: dict = {}
    wins, losses, silent, shown_up, exits = [], [], [], [], []
    discarded = no_entry = 0

    for trader, trows in by_trader.items():
        for p in P.build(trows, today):
            if want and p["key"][2] != want:
                continue
            if tick and p["ticker"] != tick:
                continue
            if in_scope is not None and not in_scope(p):
                continue
            buckets = (total, kinds[_kind(p)], traders.setdefault(trader, _zero()))

            def add(field: str) -> None:
                for b in buckets:
                    b[field] += 1

            entered = _in(p["entry"])
            if entered:
                add("opened")
            for e in p["exits"]:
                if _in(e):
                    add("exits")
                    g = _gain(e, p["contract_type"], bool(p["opens"]))
                    if g:
                        add("winning_exits" if g > 0 else "losing_exits")
                        exits.append({"trader": trader, "ticker": p["ticker"] or None,
                                      "contract_type": p["contract_type"], "strike": p["strike"],
                                      "expiry": _expiry_of(e), "posted_at": e.get("posted_at"),
                                      "gain_pct": g})
            for t in trades_of(p):
                if not _in(t["exits"][-1]):
                    continue
                if not any((e.get("action") or "").lower() == "close" for e in t["exits"]):
                    # its own expiry: another expiry of the strike may run on
                    if (t["expiry"] < today.isoformat()) if t["expiry"] else p["expired"]:
                        add("sold_in_part")
                    continue
                res = result_of(t["exits"], p["contract_type"], bool(t["entries"]))
                if res["kind"] == "discarded":
                    discarded += 1
                    continue
                if res["kind"] in ("flat", "unsettled"):
                    add(res["kind"])
                    continue
                won = res["kind"] == "win"
                trade = _trade(p, t, res, trader)
                add("wins" if won else "losses")
                if won and trade["callout"]:
                    add("callout_wins")
                (wins if won else losses).append(trade)
                if not t["entries"]:
                    no_entry += 1
            shown = P.last_mark_gain(p) if entered and p["status"] == "expired_no_exit" else None
            if shown is not None and shown > 0:
                # last seen on a screenshot at a gain, no exit ever posted
                # (owner, 2026-12-01): its own count, in no win rate
                add("shown_up_no_exit")
                shown_up.append({**_trade(p, None, None, trader), "last_shown_gain_pct": shown})
            elif entered and p["status"] == "expired_no_exit":
                add("expired_no_exit")
                # what the contract was worth at expiry, when the sweep
                # stored the underlying's close (expiry_outcome.py)
                close = next((r.get("expiry_close") for r in p["opens"] if r.get("expiry_close")), None)
                at = X.state(p["contract_type"], p["strike"], close)
                if at:
                    add("expired_worthless" if at == X.WORTHLESS else "expired_in_money")
                silent.append({**_trade(p, None, None, trader), "expiry_close": close, "at_expiry": at})
            elif entered and p["status"] == "open":
                add("open")

    # a trader with a position in scope and nothing inside the window is
    # not one of the traders counted
    traders = {k: c for k, c in traders.items() if any(c.values())}
    win_gains = [t["gain_pct"] for t in wins if t["gain_pct"] is not None]
    loss_gains = [t["gain_pct"] for t in losses if t["gain_pct"] is not None]
    scored = win_gains + loss_gains
    for c in (*kinds.values(), *traders.values()):
        c["win_rate_pct"] = _rate(c)
        c["win_rate_worthless_pct"] = _rate_worthless(c)
    return {
        **total,
        "decided": total["wins"] + total["losses"] + total["expired_no_exit"],
        "win_rate_pct": _rate(total),
        "win_rate_worthless_pct": _rate_worthless(total),
        "discarded": discarded,
        "closes_without_entry": no_entry,
        "avg_win_pct": round(sum(win_gains) / len(win_gains), 1) if win_gains else None,
        "median_win_pct": round(median(win_gains), 1) if win_gains else None,
        # how many trades each average covers: a win sold at several
        # percentages is counted and has no one figure to average
        "avg_win_of": len(win_gains), "avg_loss_of": len(loss_gains), "avg_close_of": len(scored),
        "avg_loss_pct": round(sum(loss_gains) / len(loss_gains), 1) if loss_gains else None,
        "avg_close_pct": round(sum(scored) / len(scored), 1) if scored else None,
        "by_kind": kinds,
        "by_trader": traders,
        "exit_results": exits,
        "win_trades": sorted(wins, key=lambda t: _ts(t["posted_at"]), reverse=True),
        "loss_trades": sorted(losses, key=lambda t: _ts(t["posted_at"]), reverse=True),
        "silent_expiry_trades": sorted(silent, key=lambda t: t["expiry"] or "", reverse=True),
        "shown_up_trades": sorted(shown_up, key=lambda t: t["expiry"] or "", reverse=True),
    }


def biggest(tally: dict, *, loss: bool = False, callouts: bool = False, limit: int = 3) -> dict:
    """The largest single results in a tally, by percentage, never an
    average (2026-12-31: "the biggest individual callout win on average").

    `trades`   completed trades with one known result, largest first
    `callout`  the largest whose entry was posted before its first exit,
               when that is not the first of `trades`
    `exit`     a larger single exit out of a position whose overall result
               is unknown, or None

    `callouts` keeps only trades whose entry was posted first, with the
    largest of the others, when it is larger, as `uncalled`."""
    sign = -1 if loss else 1

    def size(t):
        return sign * t["gain_pct"]
    known = sorted((t for t in tally["loss_trades" if loss else "win_trades"] if t["gain_pct"] is not None),
                   key=lambda t: (-size(t), _ts(t.get("posted_at"))))
    called = [t for t in known if t.get("callout")]
    if callouts:
        first = known[0] if known and not known[0].get("callout") else None
        return {"trades": called[:limit], "callout": None, "exit": None, "uncalled": first}
    part = max((e for e in tally["exit_results"] if size(e) > 0), key=size, default=None)
    if part and known and size(part) <= size(known[0]):
        part = None
    return {"trades": known[:limit], "uncalled": None,
            "callout": called[0] if called and called[0] is not known[0] else None,
            "exit": part}
