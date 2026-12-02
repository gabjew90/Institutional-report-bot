"""Who holds what, read from the trade log as positions (2026-12-02, audit
run 15 A2).

2026-11-30: "what ACCH positions do people have and how are they
performing" was answered "Zero unclosed positions ... everyone who logged
an entry has already posted their exits" while three members held the
stock. Two things were wrong. The closes were screenshots of positions
still held (fixed 12-01, analyst_log/exit_evidence.py: they are marks).
And nothing read the log as positions for this question: the room tool
(db.get_room_positions) counted raw rows by ticker and member with a rule
of its own (an option that expired a week ago was still "held", one close
emptied every contract a member had in the name), and the model then
wrote SQL over the raw rows to fill in the rest.

`build` is the one reading: `analyst_log.positions.build` per trader, the
way the tally and the profile read the log. A position is held when no
close was posted for it and its contract has not expired. What the log
cannot know stays unsaid: an exit nobody posted, and how many shares or
contracts (no row records a size).

Pure functions over row dicts: no database access.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from analyst_log import positions as P
from analyst_log.tally import _ts, trader_of


def label(p: dict) -> str:
    """'175C Dec 19', '60P', 'shares'."""
    kind = p["key"][2]
    if not kind:
        # rows the extractor could not type are share posts, nearly always
        return "spot" if (p.get("contract_type") or "") == "crypto" else "shares"
    strike = p.get("strike")
    k = f"{strike:g}" if isinstance(strike, (int, float)) else ""
    out = f"{k}{kind.upper()}" if k else {"c": "calls", "p": "puts"}[kind]
    exp = p.get("expiry") or ""
    try:
        d = date.fromisoformat(exp[:10])
        out += f" {d:%b} {d.day}"
    except ValueError:
        pass
    return out


def _last_at(p: dict) -> str:
    return max((_ts(r.get("posted_at")) for r in p["rows"]), default="")


def _item(p: dict, trader, name: str) -> dict:
    entry = p.get("entry") or {}
    # a position the log first saw as a screenshot of it held
    from_mark = (entry.get("action") or "").lower() == P.MARK
    # The newest post that showed the position with a gain on it: a
    # screenshot of it held, or an open or add read from a screen. Nothing
    # when an exit came after it.
    shown, shown_gain = None, None
    for r in p["rows"]:
        if (r.get("action") or "").lower() not in (P.MARK, *P.OPENS):
            continue
        g = P.plausible_gain(r.get("gain_pct"), p.get("contract_type"))
        if g is not None and _ts(r.get("posted_at")) >= _ts((shown or {}).get("posted_at")):
            shown, shown_gain = r, g
    if shown is not None and any(
            _ts(e.get("posted_at")) > _ts(shown.get("posted_at")) for e in p.get("exits") or []):
        shown, shown_gain = None, None
    return {
        "trader": trader, "name": name, "ticker": p["ticker"], "label": label(p),
        "kind": {"c": "call", "p": "put"}.get(p["key"][2], "shares"),
        "strike": p.get("strike"), "expiry": p.get("expiry"), "status": p["status"],
        # False: the log has a trim of it and no open (the entry was never posted)
        "has_entry": bool(entry),
        "opened_at": _ts(entry.get("posted_at")) or None,
        "first_seen_held": from_mark,
        "entry_price": P.entry_price(p),
        "adds": sum(1 for o in p.get("opens") or [] if (o.get("action") or "").lower() == "add"),
        "trims": sum(1 for e in p.get("exits") or [] if (e.get("action") or "").lower() == "trim"),
        "shown_gain": shown_gain,
        "shown_at": _ts(shown.get("posted_at")) if shown is not None else None,
        "last_at": _last_at(p),
    }


def build(rows: list[dict], *, since: str, today: date | None = None) -> dict:
    """The room's positions from trade rows of any number of traders.

    `since` (UTC timestamp) bounds what is reported, never what is read:
    pass rows from before it so an exit finds its open.

      held      no close posted, not expired, with an event at or after
                `since`. Newest event first.
      closed    a close posted at or after `since`, with its logged gain
      expired   the contract expired at or after `since` with no close
      entered   traders with an open, add or first screenshot at or after
                `since`, per ticker (the crowding count)
    """
    today = today or datetime.now(timezone.utc).date()
    since = _ts(since)
    by_trader: dict = {}
    names: dict = {}
    for r in sorted(rows, key=lambda x: x.get("posted_at") or ""):
        t = trader_of(r)
        by_trader.setdefault(t, []).append(r)
        if r.get("author"):
            names[t] = r["author"]          # the newest name wins
    held, closed, expired = [], [], []
    entered: dict[str, set] = {}
    for trader, trows in by_trader.items():
        for p in P.build(trows, today):
            it = _item(p, trader, names.get(trader) or "")
            if any(_ts(o.get("posted_at")) >= since for o in p.get("opens") or []):
                entered.setdefault(p["ticker"], set()).add(trader)
            if p["status"] == "open":
                if it["last_at"] >= since:
                    held.append(it)
            elif p["status"] == "closed":
                close = next(e for e in reversed(p["exits"]) if (e.get("action") or "").lower() == "close")
                if _ts(close.get("posted_at")) >= since:
                    it["closed_at"] = _ts(close.get("posted_at"))
                    it["gain"] = P.plausible_gain(close.get("gain_pct"), p.get("contract_type"))
                    closed.append(it)
            elif (p.get("expiry") or "")[:10] >= since[:10]:
                expired.append(it)
    held.sort(key=lambda i: i["last_at"], reverse=True)
    closed.sort(key=lambda i: i["closed_at"], reverse=True)
    expired.sort(key=lambda i: i["expiry"] or "", reverse=True)
    return {"held": held, "closed": closed, "expired": expired, "entered": entered,
            "since": since, "traders": len(by_trader)}
