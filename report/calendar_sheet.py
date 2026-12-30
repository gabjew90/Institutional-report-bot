"""The short calendar sheet: draws a calendar_editorial.Edition for a phone.

Discord and X show the 1080 px image at about 390 px on a phone, so a size
here is about 2.8 times what the reader sees: 40 px reads as 14 px. Nothing
a reader needs is under 30 px.

Proposed 2026-12-30, NOT WIRED (see calendar_editorial). The palette, the
fonts and the logo mark are calendar_render's.
"""
from __future__ import annotations

import io
from datetime import date

from PIL import Image, ImageDraw

from report.calendar_data import time_12h
from report.calendar_editorial import Edition, Pick
from report.calendar_render import (_MARK, _S, GOLD, GROUND, SAGE, TEAL, TEXT, WHITE, _dim, _font,
                                    _tracked, _wrap)

W = 1080 * _S
M = 64 * _S
GAP = 48 * _S
_cache: dict = {}


def _f() -> dict:
    if not _cache:
        _cache.update({
            "word": _font("Inter-SemiBold.ttf", 34), "wday": _font("Inter-Bold.ttf", 76),
            "band": _font("Inter-SemiBold.ttf", 30), "side": _font("Inter-SemiBold.ttf", 34),
            "time": _font("Inter-SemiBold.ttf", 40), "tile": _font("Inter-Bold.ttf", 26), "event": _font("Inter-Bold.ttf", 46),
            "detail": _font("Inter-Regular.ttf", 34), "sym": _font("JetBrainsMono-Bold.ttf", 50),
            "move": _font("JetBrainsMono-Bold.ttf", 46), "quiet": _font("Inter-Bold.ttf", 52),
            "note": _font("Inter-Regular.ttf", 32), "foot": _font("Inter-Regular.ttf", 30),
        })
    return _cache


def _date_label(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.strftime('%A').upper()} · {d.strftime('%b').upper()} {d.day}"


def _band(d, f, label, y) -> int:
    d.text((M, y), label, font=f["band"], fill=GOLD)
    y += 46 * _S
    d.rectangle([M, y, W - M, y + 2 * _S], fill=_dim(GOLD, 0.45))
    return y + 26 * _S


def _logo(img, d, f, p: Pick, x: int, y: int, px: int) -> None:
    try:
        tile = Image.open(io.BytesIO(p.logo)).convert("RGBA").resize((px, px), Image.LANCZOS)
        img.paste(tile, (int(x), int(y)), tile)
    except Exception:   # no artwork, or artwork that does not read: its initial
        d.ellipse([x, y, x + px, y + px], fill=_dim(SAGE, 0.35))
        d.text((x + px / 2, y + px / 2), p.symbol[:1], font=f["tile"], fill=TEXT, anchor="mm")


def _column(img, d, f, label, rows: list[Pick], x: int, w: int, y: int) -> int:
    if label:
        d.text((x, y), label, font=f["side"], fill=SAGE)
        y += 60 * _S
    for p in rows:
        _logo(img, d, f, p, x, y + 8 * _S, 44 * _S)
        d.text((x + 62 * _S, y), p.symbol, font=f["sym"], fill=WHITE)
        # a name that would not price gets no figure and no filler dash
        if p.implied_move is not None:
            mv = f"±{p.implied_move:.1f}%"
            d.text((x + w - d.textlength(mv, font=f["move"]), y + 3 * _S), mv, font=f["move"], fill=GOLD)
        y += 76 * _S
    return y


def _earnings(img, d, f, e: Edition, y: int) -> int:
    y = _band(d, f, "EARNINGS", y)
    half = (W - 2 * M - GAP) // 2
    if e.bmo and e.amc:
        y = max(_column(img, d, f, "Before open", e.bmo, M, half, y),
                _column(img, d, f, "After close", e.amc, M + half + GAP, half, y))
    elif e.bmo or e.amc:
        rows = e.bmo or e.amc
        d.text((M, y), "Before open" if e.bmo else "After close", font=f["side"], fill=SAGE)
        y += 60 * _S
        k = (len(rows) + 1) // 2 if len(rows) > 3 else len(rows)
        y = max(_column(img, d, f, "", rows[:k], M, half, y),
                _column(img, d, f, "", rows[k:], M + half + GAP, half, y))
    if e.tbd:
        d.text((M, y + 6 * _S), "Time TBD", font=f["side"], fill=SAGE)
        for line in _wrap(d, "  ".join(p.symbol for p in e.tbd), f["time"], W - 2 * M - 190 * _S):
            d.text((M + 190 * _S, y + 4 * _S), line, font=f["time"], fill=TEXT)
            y += 56 * _S
        y += 10 * _S
    return y


def _draw(e: Edition, height: int):
    f = _f()
    img = Image.new("RGB", (W, height), GROUND)
    d = ImageDraw.Draw(img)
    y = 40 * _S
    # mark and wordmark on one line
    word_w = sum(d.textlength(c, font=f["word"]) for c in "OMNIBETA") + 7 * 10 * _S
    mh = 58 * _S
    mw = 0
    if _MARK.exists():
        mark = Image.open(_MARK).convert("RGBA")
        mw = int(mark.width * mh / mark.height)
        img.paste(mark.resize((mw, mh), Image.LANCZOS), (M, y), mark.resize((mw, mh), Image.LANCZOS))
        mw += 18 * _S
    _tracked(d, y + 8 * _S, "OMNIBETA", f["word"], WHITE, 10 * _S, M + mw + word_w / 2)
    y += 84 * _S
    d.text((M, y), _date_label(e.date_iso), font=f["wday"], fill=TEXT)
    y += 100 * _S
    facts = [t for t in ("Stocks close early, " + time_12h(e.early_close) if e.early_close else "",
                         "Bond market closed" if e.bond_closed else "") if t]
    if facts:
        d.text((M, y), " · ".join(facts), font=f["detail"], fill=TEAL)
        y += 54 * _S
    y += 22 * _S

    if e.is_holiday:
        d.text((M, y), "Markets closed", font=f["quiet"], fill=GOLD)
        y += 74 * _S
        if isinstance(e.is_holiday, str):
            d.text((M, y), e.is_holiday, font=f["detail"], fill=TEXT)
            y += 60 * _S
    if e.quiet:
        d.text((M, y), "No major scheduled catalysts", font=f["quiet"], fill=TEXT)
        y += 100 * _S
        if e.next_up:
            y = _band(d, f, "NEXT UP", y)
            for iso, title in e.next_up:
                dd = date.fromisoformat(iso)
                d.text((M, y + 5 * _S), f"{dd.strftime('%a')} {dd.month}/{dd.day}", font=f["time"], fill=SAGE)
                d.text((M + 236 * _S, y), title, font=f["event"], fill=TEXT)
                y += 74 * _S
    if e.events:
        y = _band(d, f, "KEY EVENTS", y)
        x = M + 222 * _S
        for ev in e.events:
            d.text((M, y + 5 * _S), time_12h(ev.time_et) if ev.time_et else "Time TBA",
                   font=f["time"], fill=SAGE if ev.time_et else _dim(SAGE, 0.7))
            for line in _wrap(d, ev.title, f["event"], W - M - x):
                d.text((x, y), line, font=f["event"], fill=WHITE)
                y += 58 * _S
            if ev.detail:
                d.text((x, y), ev.detail, font=f["detail"], fill=_dim(TEXT, 0.78))
                y += 46 * _S
            y += 18 * _S
        y += 24 * _S
    names = e.bmo + e.amc + e.tbd
    if names:
        y = _earnings(img, d, f, e, y) + 12 * _S
    missing = [t for t in (e.econ_note, "" if e.earnings_available else "Earnings calendar unavailable") if t]
    if missing and (e.events or names):
        y += 14 * _S
    for t in missing:
        for line in _wrap(d, t, f["note"], W - 2 * M):
            d.text((M, y), line, font=f["note"], fill=_dim(TEXT, 0.8))
            y += 42 * _S
    y += 18 * _S
    foot = (["± options-implied move"] if any(p.implied_move is not None for p in names) else []) + (
        ["All times Eastern"] if e.events else [])
    if foot:
        d.text((M, y), " · ".join(foot), font=f["foot"], fill=_dim(TEXT, 0.7))
        y += 44 * _S
    return img, y + 36 * _S


def render(e: Edition) -> bytes:
    height = 1800 * _S
    img, bottom = _draw(e, height)
    if bottom > height:
        img, bottom = _draw(e, bottom)
    h = max(608 * _S, bottom)          # 16:9 at the shortest, so X does not crop it
    img = img.crop((0, 0, W, h)).resize((1080, h // _S), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


# ---- the X caption ------------------------------------------------------
CAPTION_EVENTS = 4
CAPTION_NAMES = 5


def _short_time(t: str | None) -> str:
    return time_12h(t).replace(":00 ", " ") if t else "Time TBA"


def caption(e: Edition, today_iso: str | None = None) -> str:
    """The sheet's own selection, shorter. One cashtag, on the largest
    company shown (X refuses more), and nothing added because it fits."""
    from report.calendar_caption import X_LIMIT, _heading, x_length
    head = _heading(e, today_iso)
    if e.is_holiday:
        return head + "\n\nMarkets closed" + (f" · {e.is_holiday}" if isinstance(e.is_holiday, str) else "")
    blocks = []
    if e.early_close:
        blocks.append(["Stocks close early, " + _short_time(e.early_close) + " ET"])
    if e.quiet:
        blocks.append(["No major scheduled catalysts"])
        if e.next_up:
            blocks.append(["Next up: " + ", ".join(
                f"{t} {date.fromisoformat(i).strftime('%a')} {date.fromisoformat(i).month}/{date.fromisoformat(i).day}"
                for i, t in e.next_up)])
    names = e.bmo + e.amc
    for n_ev, n_nm in ((CAPTION_EVENTS, CAPTION_NAMES), (3, 4), (3, 3), (2, 2)):
        shown = e.bmo[:n_nm] + e.amc[:n_nm]
        lead = max(shown, key=lambda p: p.cap_musd).symbol if shown else None
        evs = sorted(sorted(e.events, key=lambda v: v.tier)[:n_ev], key=e.events.index)
        body = [f"{_short_time(v.time_et)}{' ET' if i == 0 and v.time_et else ''} · {v.title}" for i, v in enumerate(evs)]
        earn = [f"{lab} · " + ", ".join(("$" if p.symbol == lead else "") + p.symbol for p in rows[:n_nm])
                for lab, rows in (("Before open", e.bmo), ("After close", e.amc)) if rows]
        if e.tbd:
            earn.append("Time TBD · " + ", ".join(("" if lead else "$" if i == 0 else "") + p.symbol
                                                  for i, p in enumerate(e.tbd[:n_nm])))
        note = [] if e.quiet or e.events or names else [e.econ_note]
        if not e.earnings_available:
            note.append("Earnings calendar unavailable")
        note = [t for t in note if t]
        text = "\n\n".join("\n".join(b) for b in [[head]] + blocks + [body, earn, note] if b)
        if x_length(text) <= X_LIMIT:
            return text
    return head + "\n\nThe full list is on the sheet."
