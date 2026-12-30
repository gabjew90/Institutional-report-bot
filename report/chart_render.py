"""The /ask chart image, drawn with Pillow in one house style (2026-12-30).

Pure drawing: no network, no database, no model. `render(Chart)` returns PNG
bytes, 1200 x 960 (5:4), drawn at twice the size and scaled down. Everything
that fetches or checks data is in discord_bot/chart_tool.py.

Pillow and the Inter files in assets/fonts are already deployed for the
calendar sheet (report/calendar_render.py), so this adds no dependency.

The look: Discord's dark charcoal, one green for the subject, blue, amber
and a muted gray for comparisons. The title carries the finding, the line
under it what was measured, the footer the source and the date. Discord shows
the image about 400 points wide on a phone, a third of its size, so nothing is
set smaller than 25 pixels. Two series in different units get two panels on
one time axis, never two scales on one plot. The three series colors pass the
colorblind and contrast checks on this ground.
"""
from __future__ import annotations

import io
import math
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

_ASSETS = Path(__file__).resolve().parent.parent / "assets"
W, H = 1200, 960
_S = 2                      # drawn at 2x, scaled down at the end
_M = 56                     # outer margin

GROUND = "#1E1F22"
GRID = "#34363C"
AXIS = "#5A5D66"
TEXT = "#F2F3F5"
SUB = "#B5BAC1"
MUTED = "#8E9297"
GREEN, BLUE, AMBER = "#23A559", "#4C8DF0", "#C98A12"
GRAY = "#9AA0A8"
SERIES = (GREEN, BLUE, AMBER, GRAY)
CONTEXT = "#5F6570"         # bars that are not the point of the chart
DOWN = "#E0474C"            # a candle that closed lower

KINDS = ("bar", "line", "ranked", "scatter", "candles")
MAX_RANKED = 12


@dataclass
class Series:
    name: str
    values: list            # numbers, None for a gap
    unit: str = ""         # "$", "%" or ""
    scale: str = ""        # series that share a scale share a plot; others get panels
    joined: bool = False   # a price: the line runs on over days its market was closed


@dataclass
class Chart:
    kind: str
    title: str
    subtitle: str = ""
    labels: list = field(default_factory=list)
    series: list = field(default_factory=list)
    notes: list = field(default_factory=list)   # (label index, text)
    stat: str = ""                              # "r = 0.45, n = 12"
    footer: str = ""
    trend: bool = False
    log: bool = False
    candles: list = field(default_factory=list)  # {open, high, low, close, volume}
    short: set = field(default_factory=set)     # bars that cover part of their period: no fitted line reads them
    every: bool = False                         # labels are names, not dates: none is skipped


# ---------------------------------------------------------------- text

_KEEP = re.compile(r"[^\x20-\x7e\xa1-\xff\u0131\u0152\u0153\u2013\u2014\u2018-\u201a"
                   r"\u201c-\u201e\u2022\u2026\u2032\u2033\u20ac\u2122\u2191\u2193\u2212]")


def clean(text) -> str:
    """Only what the committed font can draw: an emoji or a styled letter in
    a member's name would come out as an empty box."""
    s = unicodedata.normalize("NFKC", str(text or ""))
    return re.sub(r"\s+", " ", _KEEP.sub("", s)).strip()


_font_cache: dict = {}


def _font(weight: str, px: int):
    key = (weight, px)
    if key not in _font_cache:
        path = _ASSETS / "fonts" / f"Inter-{weight}.ttf"
        _font_cache[key] = ImageFont.truetype(str(path), px * _S)
    return _font_cache[key]


def num(v, unit: str = "", short: bool = True) -> str:
    """A value as it is written on the chart."""
    if v is None:
        return ""
    sign = "-" if v < 0 else ""
    a = abs(float(v))
    if unit == "%" and 0 < a < 0.1:
        return f"{sign}{a:.2g}%"
    if unit == "%" and a < 10:                       # a yield of 5.06% is not 5.1%
        return f"{sign}{a:.2f}".rstrip("0").rstrip(".") + "%"
    if unit == "%":
        return f"{sign}{a:,.1f}%" if a < 100 and round(a, 1) != round(a) else f"{sign}{a:,.0f}%"
    pre = "$" if unit == "$" else ""
    if short and a >= 1e6:
        for div, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
            if a >= div:
                return f"{sign}{pre}{a / div:.3g}{suf}"
    if a >= 1000 or a == int(a):
        body = f"{a:,.0f}"
    elif a >= 1:
        body = f"{a:,.2f}" if unit == "$" else f"{a:,.4g}"
    else:
        body = f"{a:.2f}" if a >= 0.1 or a == 0 else f"{a:.{2 - math.floor(math.log10(a))}f}"
    return f"{sign}{pre}{body}"


class _Pen:
    """Drawing in final pixels: every coordinate is scaled here."""

    def __init__(self, d):
        self.d = d

    def width(self, text, font) -> float:
        return self.d.textlength(text, font=font) / _S

    def text(self, x, y, text, font, fill=TEXT, anchor="la"):
        self.d.text((x * _S, y * _S), text, font=font, fill=fill, anchor=anchor)

    def line(self, pts, fill, w=1.0):
        self.d.line([(x * _S, y * _S) for x, y in pts], fill=fill,
                    width=max(1, round(w * _S)), joint="curve")

    def dash(self, x1, y1, x2, y2, fill, w=2.0, on=10, off=8):
        length = math.hypot(x2 - x1, y2 - y1) or 1
        ux, uy, at = (x2 - x1) / length, (y2 - y1) / length, 0.0
        while at < length:
            end = min(length, at + on)
            self.line([(x1 + ux * at, y1 + uy * at), (x1 + ux * end, y1 + uy * end)], fill, w)
            at += on + off

    def dot(self, x, y, r, fill, ring=3.0):
        for rad, col in ((r + ring, GROUND), (r, fill)):
            self.d.ellipse([(x - rad) * _S, (y - rad) * _S, (x + rad) * _S, (y + rad) * _S], fill=col)

    def bar(self, x1, y1, x2, y2, fill, side="top"):
        """A bar with its data end rounded and its baseline end square."""
        x1, x2, y1, y2 = min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2)
        r = min(6.0, (x2 - x1) / 2, (y2 - y1) / 2) if side else 0
        corners = {"top": (True, True, False, False), "bottom": (False, False, True, True),
                   "right": (False, True, True, False), "left": (True, False, False, True)
                   }.get(side, (False,) * 4)
        box = [round(x1 * _S), round(y1 * _S), max(round(x2 * _S) - 1, round(x1 * _S)),
               max(round(y2 * _S) - 1, round(y1 * _S))]
        self.d.rounded_rectangle(box, radius=r * _S, fill=fill, corners=corners)

    def wrap(self, text, font, max_w, max_lines) -> list[str]:
        words, lines, cur = text.split(), [], ""
        for w in words:
            t = f"{cur} {w}".strip()
            if self.width(t, font) <= max_w or not cur:
                cur = t
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            lines[-1] += "\u2026"
        return [self.fit(ln, font, max_w) for ln in lines]

    def fit(self, text, font, max_w) -> str:
        if self.width(text, font) <= max_w:
            return text
        text = text.rstrip("\u2026")
        while text and self.width(text + "\u2026", font) > max_w:
            text = text[:-1].rstrip()
        return text + "\u2026"


# ---------------------------------------------------------------- scales

def ticks(lo: float, hi: float, want: int = 4) -> list[float]:
    """Round gridline values that cover lo to hi."""
    if hi <= lo:
        hi = lo + (abs(lo) or 1.0)
    raw = (hi - lo) / max(1, want)
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw * 0.999)
    first = math.floor(lo / step + 1e-9)
    last = math.ceil(hi / step - 1e-9)
    return [round(i * step, 10) for i in range(first, last + 1)]


def _numbers(values) -> list[float]:
    return [float(v) for v in values if v is not None]


class _Axis:
    """The value scale of one panel."""

    def __init__(self, values, top, bottom, zero=False, log=False, want=4):
        vals = _numbers(values) or [0.0, 1.0]
        lo, hi = min(vals), max(vals)
        self.log = log and lo > 0
        if self.log:
            a, b = math.floor(math.log10(lo)), math.ceil(math.log10(hi))
            self.ticks = [m * 10 ** e for e in range(a, b + 1) for m in (1, 2, 5)
                          if lo * 0.75 <= m * 10 ** e <= hi * 1.35][:7] or [lo, hi]
            self.lo, self.hi = math.log10(min(lo * 0.9, self.ticks[0])), math.log10(max(hi * 1.1, self.ticks[-1]))
        else:
            if zero:
                lo, hi = min(0.0, lo), max(0.0, hi)
            self.ticks = ticks(lo, hi, want)
            self.lo, self.hi = self.ticks[0], self.ticks[-1]
        self.top, self.bottom = top, bottom

    def y(self, v) -> float:
        v = math.log10(v) if self.log else v
        return self.bottom - (v - self.lo) / ((self.hi - self.lo) or 1) * (self.bottom - self.top)


def _tick_text(vals, unit) -> list[str]:
    big = max(abs(v) for v in vals) if vals else 0
    if 10_000 <= big < 1e6:
        pre = "$" if unit == "$" else ""
        return [("-" if v < 0 else "") + (f"{pre}{abs(v) / 1000:g}K" if v else f"{pre}0") for v in vals]
    step = min((abs(b - a) for a, b in zip(vals, vals[1:])), default=1)
    if step and big < 10_000:
        # as many decimals as the spacing needs, so no two lines read the same
        places = next((n for n in range(9) if abs(step * 10 ** n - round(step * 10 ** n)) < 1e-6), 9)
        if places:
            pre, post = ("$" if unit == "$" else ""), ("%" if unit == "%" else "")
            return [("-" if v < 0 else "") + f"{pre}{abs(v):,.{places}f}{post}" for v in vals]
    return [num(v, unit) for v in vals]


# ---------------------------------------------------------------- pieces

def _grid(p: _Pen, ax: _Axis, x1, x2, unit):
    f = _font("Regular", 26)
    for v, s in zip(ax.ticks, _tick_text(ax.ticks, unit)):
        y = ax.y(v)
        p.line([(x1, y), (x2, y)], AXIS if v == 0 and not ax.log else GRID, 1.5)
        p.text(x1 - 14, y, s, f, MUTED, "rm")


def _gutter(p: _Pen, axes) -> float:
    f = _font("Regular", 26)
    return _M + 14 + max(p.width(s, f) for ax, unit in axes for s in _tick_text(ax.ticks, unit))


def names_fit(labels) -> bool:
    """Whether every bar can carry its own name under it."""
    f = _font("Regular", 26)
    p = _Pen(ImageDraw.Draw(Image.new("RGB", (1, 1))))
    return max(p.width(clean(s), f) for s in labels) + 22 <= (W - 2 * _M - 90) / max(1, len(labels))


def _x_labels(p: _Pen, labels, xs, y, every=False):
    """As many labels as fit side by side, the last one always there. Names
    are shortened before one is skipped."""
    f = _font("Regular", 26)
    if not labels:
        return
    widest = max(p.width(s, f) for s in labels)
    gap = (xs[-1] - xs[0]) / max(1, len(xs) - 1) if len(xs) > 1 else W
    step = max(1, math.ceil((widest + 22) / max(gap, 0.1)))
    if every and step > 1 and gap >= 90:
        labels, step = [p.fit(s, f, gap - 16) for s in labels], 1
    for i in range(len(labels) - 1, -1, -step):
        half = p.width(labels[i], f) / 2
        x = min(max(xs[i], _M + half), W - _M / 2 - half)
        p.text(x, y, labels[i], f, SUB, "ma")


def _legend(p: _Pen, names, y, colors=SERIES) -> float:
    f, x = _font("SemiBold", 27), _M
    room = (W - 2 * _M) / max(1, len(names)) - 66
    names = names if sum(p.width(n, f) + 66 for n in names) <= W - 2 * _M else [p.fit(n, f, room) for n in names]
    for name, col in zip(names, colors):
        p.bar(x, y + 6, x + 22, y + 28, col)
        p.text(x + 32, y + 17, name, f, TEXT, "lm")
        x += 32 + p.width(name, f) + 34
    return y + 50


def _callout(p: _Pen, x, y, text, x1, x2, taken, below=False):
    """A short note beside a point, moved until it covers no other label."""
    f = _font("SemiBold", 27)
    text = p.fit(text, f, x2 - x1)
    w = p.width(text, f)
    left = min(max(x - w / 2, x1), x2 - w)
    order = (22, -52) if below else (-52, 22)
    for dy in (*order, order[0] * 1.8, order[1] * 1.9, order[0] * 2.6):
        box = (left - 6, y + dy, left + w + 6, y + dy + 34)
        if not any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in taken):
            break
    taken.append(box)
    p.text(left, y + dy, text, f, TEXT)


def _bars(p, ax, xs, slot, series, colors, cap_values, taken, point=None):
    n = len(series)
    each = min(76.0, slot * 0.72 / n)
    f = _font("SemiBold", 27)
    for k, s in enumerate(series):
        for i, v in enumerate(s.values):
            if v is None:
                continue
            x = xs[i] + (k - (n - 1) / 2) * (each + 3)
            col = colors[k] if point is None or i in point else CONTEXT
            y0, y = ax.y(max(ax.lo, min(0, ax.hi))), ax.y(v)
            if abs(y0 - y) >= 1:
                p.bar(x - each / 2, y0, x + each / 2, y, col, "top" if v >= 0 else "bottom")
            t = num(v, s.unit)
            if cap_values and p.width(t, f) <= max(each, slot * 0.98 / n):
                p.text(x, y - 8 if v >= 0 else y + 8, t, f, TEXT, "mb" if v >= 0 else "mt")
                taken.append((x - p.width(t, f) / 2, y - 42, x + p.width(t, f) / 2, y))


def _lines(p, ax, xs, series, colors, x2, name_ends, taken):
    f = _font("SemiBold", 27)
    ends = []
    for k, s in enumerate(series):
        run = []
        for i, v in enumerate(s.values):
            if v is None:
                if s.joined:
                    continue
                if len(run) > 1:
                    p.line(run, colors[k], 5)
                run = []
            else:
                run.append((xs[i], ax.y(v)))
        if len(run) > 1:
            p.line(run, colors[k], 5)
        last = next((i for i in range(len(s.values) - 1, -1, -1) if s.values[i] is not None), None)
        if last is not None:
            if len(xs) <= 16:
                for i, v in enumerate(s.values):
                    if v is not None:
                        p.dot(xs[i], ax.y(v), 6, colors[k])
            p.dot(xs[last], ax.y(s.values[last]), 9, colors[k])
            ends.append([ax.y(s.values[last]), xs[last], num(s.values[last], s.unit), s.name])
    if name_ends:
        # the values at the right edge, pushed apart when two lines end together
        ends.sort()
        for a, b in zip(ends, ends[1:]):
            if b[0] - a[0] < 34:
                b[0] = a[0] + 34
        for y, x, text, _ in ends:
            p.text(x + 18, y, text, f, TEXT, "lm")
            taken.append((x + 14, y - 18, x + 18 + p.width(text, f), y + 18))


def _notes(p, c, xs, ys, x1, x2, taken):
    for i, text in c.notes[:3]:
        if 0 <= i < len(xs) and ys[i] is not None:
            _callout(p, xs[i], ys[i], text, x1, x2, taken)


def _highest(series, i, ax):
    vals = _numbers(s.values[i] for s in series if i < len(s.values))
    return ax.y(max(vals)) if vals else None


# ---------------------------------------------------------------- forms

def _plot_time(p: _Pen, c: Chart, top, bottom):
    """Bars or lines over time or categories, one unit on one scale."""
    bars = c.kind == "bar"
    if len(c.series) > 1:
        top = _legend(p, [s.name for s in c.series], top)
    unit = c.series[0].unit
    under = 34 if bars and any(v < 0 for s in c.series for v in _numbers(s.values)) else 0
    ax = _Axis([v for s in c.series for v in s.values], top + 44, bottom - 52 - under, zero=bars, log=c.log and not bars)
    x1 = _gutter(p, [(ax, unit)])
    f = _font("SemiBold", 27)
    tail = 0 if bars else max((p.width(num(_numbers(s.values)[-1], s.unit), f) for s in c.series
                               if _numbers(s.values)), default=0) + 24
    x2 = W - _M
    _grid(p, ax, x1, x2, unit)
    n = len(c.labels)
    if bars:
        slot = (x2 - x1) / n
        xs = [x1 + slot * (i + 0.5) for i in range(n)]
    else:
        slot = (x2 - tail - x1 - 16) / max(1, n - 1)
        xs = [x1 + 16 + slot * i for i in range(n)]
    taken: list = []
    if bars:
        noted = {i for i, _ in c.notes} or None
        _bars(p, ax, xs, slot, c.series, SERIES, n * len(c.series) <= 16, taken,
              point=noted if len(c.series) == 1 else None)
    else:
        _lines(p, ax, xs, c.series, SERIES, x2, True, taken)
    if c.trend:
        for k, s in enumerate(c.series):
            pts = [(i, v) for i, v in enumerate(s.values) if v is not None and i not in c.short]
            if len(pts) > 2:
                m, b = fit_line([i for i, _ in pts], [v for _, v in pts])
                lo, hi = pts[0][0], pts[-1][0]
                ends = [m * lo + b, m * hi + b]
                if not ax.log and all(ax.lo <= e <= ax.hi for e in ends):
                    p.dash(xs[lo], ax.y(ends[0]), xs[hi], ax.y(ends[1]), SUB, 3)
    ys = [_highest(c.series, i, ax) for i in range(n)]
    if bars and n * len(c.series) <= 16:
        ys = [y - 34 if y is not None else None for y in ys]
    _notes(p, c, xs, ys, x1, x2, taken)
    _x_labels(p, c.labels, xs, bottom - 38, c.every)


def _axis_of(s: Series) -> tuple:
    """Two series with the same one are read against one axis."""
    return s.unit, s.scale


def _plot_panels(p: _Pen, c: Chart, top, bottom):
    """Two or three series in different units: one panel each, one time axis."""
    k = len(c.series)
    area = bottom - 48 - top
    each = area / k
    axes = []
    for j, s in enumerate(c.series):
        bars = c.kind == "bar" and _axis_of(s) == _axis_of(c.series[0])
        # two counts are read against one scale even in two panels
        same = [v for o in c.series if _axis_of(o) == _axis_of(s) for v in o.values]
        axes.append(_Axis(same, top + j * each + 78, top + (j + 1) * each - 16, zero=bars, want=3))
    x1 = _gutter(p, [(ax, s.unit) for ax, s in zip(axes, c.series)])
    x2, n = W - _M, len(c.labels)
    f = _font("SemiBold", 28)
    slot = (x2 - x1) / n
    xs = [x1 + slot * (i + 0.5) for i in range(n)]
    for j, (s, ax) in enumerate(zip(c.series, axes)):
        head = top + j * each
        p.bar(_M, head + 7, _M + 22, head + 29, SERIES[j])
        p.text(_M + 32, head + 18, s.name, f, TEXT, "lm")
        _grid(p, ax, x1, x2, s.unit)
        taken: list = []
        if c.kind == "bar" and _axis_of(s) == _axis_of(c.series[0]):
            noted = {i for i, _ in c.notes if j == 0} or None
            _bars(p, ax, xs, slot, [s], SERIES[j:], n <= 13, taken, point=noted)
            ys = [_highest([s], i, ax) for i in range(n)]
            if j == 0:
                _notes(p, c, xs, [y - 34 if y is not None and n <= 13 else y for y in ys], x1, x2, taken)
        else:
            _lines(p, ax, xs, [s], SERIES[j:], x2, False, taken)
            vals = [(v, i) for i, v in enumerate(s.values) if v is not None]
            for v, i in {min(vals), max(vals), vals[-1]} if vals else ():
                _callout(p, xs[i], ax.y(v), num(v, s.unit), x1, x2, taken, below=v == min(vals)[0])
    _x_labels(p, c.labels, xs, bottom - 38, c.every)


def _plot_ranked(p: _Pen, c: Chart, top, bottom):
    s = c.series[0]
    rows = [(lab, v, i) for i, (lab, v) in enumerate(zip(c.labels, s.values)) if v is not None][:MAX_RANKED]
    f, fv = _font("SemiBold", 31), _font("Bold", 31)
    # a long name gets a second line while the rows are tall enough for two
    two = (bottom - top) / len(rows) >= 76
    small = _font("SemiBold", 28)
    names = [[lab] if p.width(lab, f) <= 330 else p.wrap(lab, small, 360, 2) if two else [p.fit(lab, f, 360)]
             for lab, _, _ in rows]
    vals = [num(v, s.unit) for _, v, _ in rows]
    lo, hi = min(0.0, min(v for _, v, _ in rows)), max(0.0, max(v for _, v, _ in rows))
    side = max(p.width(t, fv) for t in vals) + 20
    x1 = _M + max(p.width(ln, f if len(n) < 2 else small) for n in names for ln in n) + 24 + (side if lo < 0 else 0)
    x2 = W - _M - (side if hi > 0 else 0)
    slot = min((bottom - top) / len(rows), 128)
    thick = min(60.0, slot * 0.6)
    # the biggest loss among losses, else the leader
    noted = {i for i, _ in c.notes} or {(min if hi <= 0 else max)(rows, key=lambda r: r[1])[2]}
    text = dict(c.notes)
    fn = _font("SemiBold", 26)
    zero = x1 + (0 - lo) / ((hi - lo) or 1) * (x2 - x1)
    for r, ((_, v, i), name, t) in enumerate(zip(rows, names, vals)):
        y = top + slot * (r + 0.5)
        end = x1 + (v - lo) / ((hi - lo) or 1) * (x2 - x1)
        for k, ln in enumerate(name):
            p.text(_M, y + (k - (len(name) - 1) / 2) * 34, ln, f if len(name) < 2 else small, TEXT, "lm")
        if abs(end - zero) >= 1:
            p.bar(zero, y - thick / 2, end, y + thick / 2, GREEN if i in noted else CONTEXT,
                  "right" if v >= 0 else "left")
        p.text(end + (12 if v >= 0 else -12), y, t, fv, TEXT, "lm" if v >= 0 else "rm")
        if i in text:
            note = text[i]
            after = end + 12 + p.width(t, fv) + 18
            if v >= 0 and abs(end - zero) > p.width(note, fn) + 40:
                p.text(zero + 18, y, note, fn, "#FFFFFF", "lm")
            elif v >= 0 and after + p.width(note, fn) < W - _M / 2:
                p.text(after, y, note, fn, SUB, "lm")
    p.line([(zero, top), (zero, top + slot * len(rows))], AXIS, 2)


def _plot_scatter(p: _Pen, c: Chart, top, bottom):
    sx, sy = c.series[0], c.series[1]
    both = [(float(a), float(b), i) for i, (a, b) in enumerate(zip(sx.values, sy.values))
            if a is not None and b is not None]
    pts = [p for p in both if p[2] not in c.short]
    pts = pts if len(pts) > 1 else both
    f, fl = _font("Regular", 26), _font("SemiBold", 27)
    ax = _Axis([b for _, b, _ in pts], top + 66, bottom - 96)
    x1, x2 = _gutter(p, [(ax, sy.unit)]), W - _M
    _grid(p, ax, x1, x2, sy.unit)
    tx = ticks(min(a for a, _, _ in pts), max(a for a, _, _ in pts), 5)
    fx = lambda v: x1 + 20 + (v - tx[0]) / ((tx[-1] - tx[0]) or 1) * (x2 - x1 - 60)
    for v, t in zip(tx, _tick_text(tx, sx.unit)):
        p.text(fx(v), bottom - 82, t, f, MUTED, "ma")
    p.text(_M, top + 4, p.fit(sy.name, fl, W - 2 * _M), fl, SUB)
    p.text(x2, bottom - 42, p.fit(sx.name, fl, W - 2 * _M), fl, SUB, "ra")
    if len(pts) > 2:
        m, b = fit_line([a for a, _, _ in pts], [v for _, v, _ in pts])
        lo, hi = min(a for a, _, _ in pts), max(a for a, _, _ in pts)
        # the fitted line, cut where it leaves the plot
        if m:
            cut = sorted(((ax.lo - b) / m, (ax.hi - b) / m))
            lo, hi = max(lo, cut[0]), min(hi, cut[1])
        p.dash(fx(lo), ax.y(m * lo + b), fx(hi), ax.y(m * hi + b), SUB, 3)
    taken = [(fx(a) - 14, ax.y(v) - 14, fx(a) + 14, ax.y(v) + 14) for a, v, _ in pts]
    text = dict(c.notes)
    for a, v, i in pts:
        p.dot(fx(a), ax.y(v), 11, GREEN if not text or i in text else CONTEXT)
    for a, v, i in pts:
        if i in text or len(pts) <= 14:
            _callout(p, fx(a), ax.y(v), text.get(i) or c.labels[i], x1, x2, taken)


def _plot_candles(p: _Pen, c: Chart, top, bottom):
    bars = c.candles
    vol = [b.get("volume") or 0 for b in bars]
    has_vol = any(vol)
    split = bottom - 52 - (150 if has_vol else 0)
    ax = _Axis([b["low"] for b in bars] + [b["high"] for b in bars], top + 46, split - 20, log=c.log)
    unit = c.series[0].unit if c.series else "$"
    x1 = _gutter(p, [(ax, unit)])
    f = _font("SemiBold", 27)
    last = num(bars[-1]["close"], unit)
    x2 = W - _M
    _grid(p, ax, x1, x2, unit)
    plot_r = x2 - p.width(last, f) - 24
    slot = (plot_r - x1 - 10) / len(bars)
    xs = [x1 + 10 + slot * (i + 0.5) for i in range(len(bars))]
    body = max(1.0, min(30.0, slot * 0.7))
    vmax = max(vol) or 1
    for x, b, v in zip(xs, bars, vol):
        col = GREEN if b["close"] >= b["open"] else DOWN
        p.line([(x, ax.y(b["high"])), (x, ax.y(b["low"]))], col, max(1.0, min(3.0, slot * 0.16)))
        y1, y2 = sorted((ax.y(b["open"]), ax.y(b["close"])))
        p.bar(x - body / 2, y1, x + body / 2, max(y2, y1 + 2), col, "")
        if has_vol:
            p.bar(x - body / 2, bottom - 52 - v / vmax * 116, x + body / 2, bottom - 52, col, "")
    if has_vol:
        p.line([(x1, bottom - 52), (plot_r, bottom - 52)], AXIS, 1.5)
        p.text(x1 - 14, bottom - 52 - 100, "Vol", _font("Regular", 25), MUTED, "rm")
    p.dash(x1, ax.y(bars[-1]["close"]), plot_r + 6, ax.y(bars[-1]["close"]), MUTED, 2)
    p.text(plot_r + 14, ax.y(bars[-1]["close"]), last, f, TEXT, "lm")
    taken: list = []
    hi = max(range(len(bars)), key=lambda i: bars[i]["high"])
    lo = min(range(len(bars)), key=lambda i: bars[i]["low"])
    _callout(p, xs[hi], ax.y(bars[hi]["high"]), f"High {num(bars[hi]['high'], unit)}", x1, plot_r, taken)
    _callout(p, xs[lo], ax.y(bars[lo]["low"]), f"Low {num(bars[lo]['low'], unit)}", x1, plot_r, taken, below=True)
    # a note may not sit on the candles
    taken += [(x - slot / 2, ax.y(b["high"]), x + slot / 2, ax.y(b["low"])) for x, b in zip(xs, bars)]
    _notes(p, c, xs, [ax.y(b["high"]) for b in bars], x1, plot_r, taken)
    _x_labels(p, c.labels, xs, bottom - 38, c.every)


def fit_line(xs, ys) -> tuple[float, float]:
    """Least-squares slope and intercept."""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    var = sum((x - mx) ** 2 for x in xs)
    m = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var if var else 0.0
    return m, my - m * mx


# ---------------------------------------------------------------- sheet

def _brand(img, p: _Pen) -> float:
    """The mark and the name, bottom right. Returns where it starts."""
    f = _font("SemiBold", 26)
    x = W - _M - p.width("Omnibeta", f)
    p.text(x, H - 46, "Omnibeta", f, SUB, "lm")
    try:
        mark = Image.open(_ASSETS / "brand" / "omnibeta-mark.png").convert("RGBA")
        mark.thumbnail((38 * _S, 38 * _S), Image.LANCZOS)
        x -= mark.width / _S + 10
        img.paste(mark, (round(x * _S), round((H - 46) * _S - mark.height / 2)), mark)
    except OSError:
        pass                # the name alone is enough
    return x


def render(c: Chart) -> bytes:
    """The chart as PNG bytes. Raises ValueError when there is nothing to draw."""
    if c.kind not in KINDS:
        raise ValueError(f"unknown kind {c.kind}")
    if c.kind == "candles":
        if not c.candles:
            raise ValueError("no bars")
    elif not c.series or not c.labels or not any(_numbers(s.values) for s in c.series):
        raise ValueError("no data")
    if c.kind == "scatter" and len(c.series) < 2:
        raise ValueError("a scatter needs two series")
    img = Image.new("RGB", (W * _S, H * _S), GROUND)
    p = _Pen(ImageDraw.Draw(img))
    c = Chart(**{**c.__dict__, "labels": [clean(x) for x in c.labels],
                 "series": [Series(clean(s.name), s.values, s.unit, s.scale, s.joined) for s in c.series[:4]],
                 "notes": [(i, clean(t)) for i, t in c.notes if clean(t)]})
    y = 44
    ft = _font("Bold", 50)
    for ln in p.wrap(clean(c.title), ft, W - 2 * _M, 2):
        p.text(_M, y, ln, ft)
        y += 60
    y += 4
    fs = _font("Regular", 30)
    for ln in p.wrap(clean(c.subtitle), fs, W - 2 * _M, 2):
        p.text(_M, y, ln, fs, SUB)
        y += 40
    if c.stat:
        fb = _font("SemiBold", 28)
        t = clean(c.stat)
        y += 10
        p.d.rounded_rectangle([_M * _S, y * _S, (_M + p.width(t, fb) + 32) * _S, (y + 46) * _S],
                              radius=10 * _S, fill=GRID)
        p.text(_M + 16, y + 23, t, fb, TEXT, "lm")
        y += 50
    top, bottom = y + 20, H - 92
    scales = {_axis_of(s) for s in c.series}
    if c.kind == "candles":
        _plot_candles(p, c, top, bottom)
    elif c.kind == "ranked":
        _plot_ranked(p, c, top, bottom)
    elif c.kind == "scatter":
        _plot_scatter(p, c, top, bottom)
    elif len(scales) > 1:
        _plot_panels(p, c, top, bottom)
    else:
        _plot_time(p, c, top, bottom)
    p.line([(_M, H - 80), (W - _M, H - 80)], GRID, 1.5)
    x = _brand(img, p)
    ff = _font("Regular", 25)
    p.text(_M, H - 46, p.fit(clean(c.footer), ff, x - _M - 24), ff, MUTED, "lm")
    out = io.BytesIO()
    img.resize((W, H), Image.LANCZOS).save(out, "PNG", optimize=True)
    return out.getvalue()

