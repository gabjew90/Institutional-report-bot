"""The words of a chart: code writes the title, the subtitle and the facts
from the drawn figures, and the model writes only the joke (2026-12-30,
owner's pick after three live tests).

In those tests nearly every plotted figure was right and the words over them
were not: "crypto spent the back half of the year getting dragged straight
down" over a Bitcoin that was 1% below its start in September, a $234 peak
over candles that print $243. A second model call that read the words against
the figures caught none of it. So a chart of real figures gets its facts from
`facts`, and `words` keeps of the model's reply only what claims nothing.

A chart whose values are all invented is a joke from end to end: its title
and its words are the model's.
"""
from __future__ import annotations

import re
from datetime import date

from report import chart_render as cr

MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|"
         r"nov(?:ember)?|dec(?:ember)?)")          # a member called Mark is no month
_PERIOD_RE = re.compile(rf"^(?:Q[1-4]\b|[FC]Y\s?'?\d\d|(?:19|20)\d\d\b|{MONTH}\b)", re.I)
_MONTHS = "janfebmaraprmayjunjulaugsepoctnovdec"
_EVERY = {"day": "Daily", "week": "Weekly", "month": "Monthly", "year": "Yearly"}
ESTIMATE = "Those numbers are my rough estimate, no source verified."


def _day(iso: str, year: bool = False) -> str:
    try:
        d = date.fromisoformat(str(iso)[:10])
    except ValueError:
        return ""
    return f"{d:%b} {d.day}" + (f", {d.year}" if year or d.year != date.today().year else "")


def _at(label: str, by: str) -> str:
    return f"the week of {label}" if by == "week" else str(label)


def _pct(v: float) -> str:
    return f"{'up' if v > 0 else 'down'} **{cr.num(abs(v), '%')}**" if round(v, 2) else "**flat**"


def _and(parts: list) -> str:
    return parts[0] if len(parts) < 2 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def _when(label) -> tuple | None:
    """(year or 0, place in the year) of "Q1 FY27", "2025", "Nov 2025", "Nov"."""
    t = str(label).strip().lower()
    if not _PERIOD_RE.search(t):
        return None
    y, q = re.search(r"(?:19|20)(\d\d)\b|[fc]y\s?'?(\d\d)\b|'(\d\d)\b", t), re.search(r"\bq([1-4])\b", t)
    return int(next(g for g in y.groups() if g)) if y else 0, int(q[1]) if q else _MONTHS.find(t[:3]) // 3 + 1


def ordered(rows: list, spec: dict) -> bool:
    """Bars whose labels are quarters, years or month names, oldest first: a
    time order the labels do not date."""
    if spec.get("kind") not in ("bar", "line"):
        return False
    for r in rows:
        at = [_when(p[0]) for p in r.get("points") or []]
        if len(at) < 2 or None in at:
            return False
        turned = not any(y for y, _ in at) and all((b[1] - a[1]) in (1, -11, -3) for a, b in zip(at, at[1:]))   # Nov, Dec, Jan
        if not turned and not all(a < b for a, b in zip(at, at[1:])):
            return False
    return True


def below(r: dict) -> bool:
    """Every value is a loss: the one that matters is the lowest."""
    return r["lowest"][1] < 0 and r["highest"][1] <= 0


def _row(r: dict, by: str, brief: bool = False, since: str = "", ended: bool = False) -> str:
    """One series over time, in a sentence. `brief` beside another series."""
    u, name = r["unit"], f"**{r['name']}**"
    hi, lo = r["highest"], r["lowest"]
    whole = r.get("last_full") or r["last"]
    if hi[1] == lo[1]:
        return f"{name} stayed at **{cr.num(hi[1], u)}** " + (
            f"through {_at(whole[0], by)}." if r["last"][1] != hi[1] else "throughout.")
    if "total" in r or r.get("counted"):
        total = f"**{r['total']:,}**" if "total" in r else ""       # people counted in each month do not add up
        top = f"{name} peaked at **{cr.num(hi[1], u)}** in {_at(hi[0], by)}"
        if brief:
            return f"{top}, {total} in total." if total else f"{top}."
        low = f", with a low of **{cr.num(lo[1], u)}** in {_at(lo[0], by)}" if lo[1] else ""
        return f"{top}{low}." + (f" The total is {total}." if total else "")
    a, b = r.get("first_full") or r["first"], whole      # an unfinished last month is no fall
    if since and r.get("base") and b[1] and u != "%":
        # from the last close before the window, like every change here
        be, until = ("was", f"from {since} to {_at(b[0], by)}") if ended else ("is", f"since {since}")
        return (f"{name} {be} {_pct((b[1] / r['base'] - 1) * 100)} {until}, from **{cr.num(r['base'], u)}** to "
                f"**{cr.num(b[1], u)}**.")
    pc = r.get("change_first_full_to_last_full_pct", r.get("change_first_to_last_pct"))
    # 4% to 4.5% is no "up 12.5%"
    moved = f", {_pct(pc)}" if pc is not None and a[1] > 0 and u != "%" else ""
    return (f"{name} went from **{cr.num(a[1], u)}** ({_at(a[0], by)}) to **{cr.num(b[1], u)}** ({_at(b[0], by)}){moved}.")


def _link(c: dict, by: str) -> str:
    size, r = abs(c["r"]), c["r"]
    unit = {"day": "days", "week": "weeks", "month": "months", "year": "years"}.get(by, "points")
    text = ("There is next to no link between them" if size < 0.3 else
            f"There is only a loose link: when one was high the other tended to be {'high too' if r > 0 else 'low'}" if size < 0.5 else
            f"When one was high the other was usually {'high too' if r > 0 else 'low'}")
    return f"{text} (r = {r:.2f} over {c['n']} {unit})" + (", and that few points prove nothing." if c["n"] < 12 else ".")


def facts(figs: dict | None, spec: dict | None) -> list[str]:
    """What the chart shows, in sentences built from its figures."""
    figs, spec = figs or {}, spec or {}
    rows, by = [dict(r) for r in figs.get("series") or []], figs.get("by") or ""
    if not rows or spec.get("invented"):
        return []
    out = []
    if by == "category" and ordered(rows, spec):
        by = ""                                  # quarters and month names, in the order they were given
        for r in rows:
            r.setdefault("first", r["points"][0])
            r.setdefault("last", r["points"][-1])
            a, b = r["first"][1], r["last"][1]
            if a and a > 0 and r["unit"] != "%":
                r.setdefault("change_first_to_last_pct", round((b / a - 1) * 100, 1))
    if by == "category":
        for r in rows[:3]:
            down = below(r)
            top = r.get("top") or sorted(r.get("points") or [], key=lambda p: p[1] if down else -p[1])
            u = r["unit"]
            if len(rows) == 1 and len(top) > 1:
                rest = [f"{k} at {cr.num(v, u)}" for k, v in top[1:3]]
                out.append(f"**{top[0][0]}** {'is lowest at' if down else 'leads with'} **{cr.num(top[0][1], u)}**, then {_and(rest)}.")
            elif top:
                out.append(f"**{r['name']}** is {'lowest' if down else 'highest'} for **{top[0][0]}**, at **{cr.num(top[0][1], u)}**.")
    else:
        moved = [r for r in rows if r.get("measured_from")]
        since = _day(figs.get("since") or "")
        if moved:
            span = lambda r: "" if since and r is not moved[-1] else (
                f" from {since or _at(r['first'][0], by)} to {_at(r['last'][0], by)}" if spec.get("end")
                else f" since {since or _at(r['first'][0], by)}")
            be = "was" if spec.get("end") else "is"
            out.append(_and([f"**{r['name']}** {be} {_pct(r['last'][1])}{span(r)}" for r in moved]) + ".")
            if len(moved) < 4 and not figs.get("correlation"):
                far = []
                for r in moved:
                    end = r["last"][1]
                    k = max(("highest", "lowest"), key=lambda k: abs(r[k][1] - end))
                    v = r[k][1]
                    if abs(v - end) >= 1:
                        far.append(f"{r['name']} got as {'high' if k == 'highest' else 'low'} as {'+' if v > 0 else ''}"
                                   f"{cr.num(v, '%')} ({_at(r[k][0], by)})")
                if far:
                    out.append(_and(far) + ".")
        out += [_row(r, by, len(rows) > 1, since, bool(spec.get("end"))) for r in rows if r not in moved]
        if len(rows) == 1 and figs.get("wicks"):
            u, (hi, lo) = rows[0]["unit"], figs["intraday_high_low"]
            out.append(f"The high was **{cr.num(hi, u)}** ({_at(figs['wicks'][0], by)}) and the low "
                       f"**{cr.num(lo, u)}** ({_at(figs['wicks'][1], by)}).")
        elif len(rows) == 1 and not moved and not rows[0].get("counted") and "total" not in rows[0] and rows[0]["highest"][1] != rows[0]["lowest"][1]:
            r, u = rows[0], rows[0]["unit"]
            ends = {(r.get("first_full") or r["first"])[0], (r.get("last_full") or r["last"])[0]}
            if not {r["highest"][0], r["lowest"][0]} <= ends:
                out.append(f"It was highest at **{cr.num(r['highest'][1], u)}** ({_at(r['highest'][0], by)}) and lowest at "
                           f"**{cr.num(r['lowest'][1], u)}** ({_at(r['lowest'][0], by)}).")
        if figs.get("rough"):
            out.append("The percentages are approximate: the feed has no close for the day before the start.")
        if len(rows) == 1 and not moved and figs.get("by") != "category" and ("total" in rows[0] or rows[0].get("counted") or "last_full" in rows[0]) and "not over" in str(figs.get("last_period")):
            out.append(f"{_at(rows[0]['last'][0], by)[:1].upper()}{_at(rows[0]['last'][0], by)[1:]} is not over yet.")
    if figs.get("correlation"):
        out.append(_link(figs["correlation"], by))
    if figs.get("log_from"):
        out.append(f"The chat log starts {_day(figs['log_from'])}, so nothing before that is counted.")
    if figs.get("estimate"):
        out.append(ESTIMATE)
    caveat = " ".join(str(spec.get("caveat") or "").split())[:200]
    if caveat and not re.search(rf"%|\$\d|\d\.\d|\b(?:peak|correlat)\w*|{_DOWN}|{_UP}", caveat, re.I):
        out.append(caveat.rstrip(".") + ".")
    return out


def subtitle(figs: dict, spec: dict, kind: str) -> str:
    """What is drawn. The model's own line stays on a query or on typed
    values, where it says what is counted, unless it also claims something."""
    rows, by = figs.get("series") or [], figs.get("by") or ""
    own = str(spec.get("subtitle") or "").strip()
    data = [d for d in spec.get("data") or [] if isinstance(d, dict)]
    priced = data and all(d.get("symbol") and not d.get("sql") and not d.get("values") for d in data)
    if own and not priced and not _CLAIM_RE.search(own) and not re.search(r"\d", _LABEL_NUMBER_RE.sub("", own)):
        return own
    if by == "category" or not rows:
        return "" if priced or not rows else ", ".join(r["name"] for r in rows)
    a, b = rows[0]["first"][0], rows[0]["last"][0]
    if not priced:
        return f"{_EVERY[by]}, {a} to {b}"
    changed = sum(bool(r.get("measured_from")) for r in rows)
    what = "candles" if kind == "candles" else "closes"
    since = _day(figs.get("since") or "", True) or a
    return f"{_EVERY[by]} {what}" + (f", % change since {since}" if changed == len(rows) else f", {a} to {b}")


# ---------------------------------------------------------------- the joke

_WHEN = (r"\b(?:jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)(?:uary|ruary|ch|il|e|y|ust|tember|ober|ember)?\b|"
         r"\b(?:(?:last|this|first|second|third|fourth)\s+quarter|(?:first|second|back|front)\s+half|summer|autumn|fall|winter|spring|year-?end|q[1-4]|h[12])\b")
# "up" and "down" beside a verb of moving: "shut up" and "calm down" are no claim
_GO = r"(?:went|go(?:es|ing|ne)?|headed|trending|trends?|moved|moves|straight|only|finished|ended|closed|is|was|are|were|been)"
_DOWN = (r"\b(?:drop(?:ped|ping|s)|fell|falling|falls|slid\w*|slump\w*|crash\w*|crater\w*|plung\w*|dump(?:ed|ing|s)|tank(?:ed|ing|s)|"
         r"bled|bleed\w*|nuk(?:ed|ing|es)|implod\w*|collaps\w*|sank|sunk|sinks|sinking|tumbl\w*|declin\w*|sell-?off|dragged|lower|" + _GO + r"\s+down)\b")
_UP = (r"\b(?:climb\w*|surg\w*|soar\w*|jump(?:ed|ing|s)|moon(?:ed|ing|s)|rall(?:y|ied|ies|ying)|rose|rising|rises?|pump(?:ed|ing|s)|"
       r"higher|gain(?:ed|s)|" + _GO + r"\s+up)\b")
_CLAIM = (r"\b(?:halv\w*|mirror\w*|lockstep|in\s+sync|in\s+tandem|opposite|relationship|according\s+to|peak\w*|trough\w*|bottom(?:ed|ing|s)?|correlat\w*|decoupl\w*|diverg\w*|invers\w*|trend\w*|"
          r"spik\w*|highs|lows|drawdown\w*|volatil\w*|steady|steadily|straight\s+(?:up|down|line)|flat(?:lin\w+)?|"
          r"waterfall|volume|track(?:s|ed|ing)|follow(?:s|ed|ing)|(?:out|under)perform\w*|on\s+average|doubl(?:ed|ing|es)|"
          r"tripl(?:ed|ing|es)|because|caus(?:ed|es|ing)|due\s+to|driv(?:es|en|ing|ers?)\b(?=\s+(?:by|the))|"
          r"recover(?:ed|ing|y)|rebound\w*|outpac\w*|lagg?(?:ed|ing|s)|consecutive|in\s+a\s+row|every\s+(?:day|week|month|year))\b")
_CLAIM_RE = re.compile(rf"%|{_CLAIM}|{_DOWN}|{_UP}", re.I)
_JOKE_BAR_RE = re.compile(rf"\d|%|{_WHEN}|{_CLAIM}", re.I)
_WHEN_RE = re.compile(_WHEN, re.I)
_DOWN_RE, _UP_RE = re.compile(_DOWN, re.I), re.compile(_UP, re.I)
# the numbers a label may carry: dates, "top 10", "last 6 quarters", an index's own name
_LABEL_NUMBER_RE = re.compile(r"\b(?:19|20)\d\d\b(?:-\d\d){0,2}|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\b|"
                              r"\b(?:top|last|past|over|first)\s+\d+\b|\b(?:S&P\s+500|Nasdaq[\s-]100|Russell\s+2000)\b|\b(?:Q[1-4]|H[12]|[FC]Y\s?\d\d)\b", re.I)
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=\S)")
# the message asks for more than the drawing
_MORE_RE = re.compile(r"\b(?:why|explain|when\s+(?:do|does|did|is|are|will)|what\s+(?:happened|caused|does|do\s+you|should|would)|should\s+(?:i|we)|thoughts|"
                      r"tell\s+me|your\s+take|opinion|analy[sz]e|analysis|technicals|(?:over|under)valued|a\s+(?:buy|sell|short|hold)|"
                      r"worth\s+(?:it|buying|holding|a)|(?:is|are|will|does)\s+(?:it|this|that|they|he|she|we|there))\b", re.I)
# a second question after the chart is asked for: "chart MU and what's its P/E".
# One in front of it ("who posts the most? graph it") is what the chart answers
_ASKS_RE = re.compile(r"\b(?:chart|graph|plot|draw)\w*\b.*?(?:\band|[,.?!;\n])\s*(?:also\s+)?(?:what|which|how|who|compare)(?:'?s|'?re)?\b", re.I | re.S)
# digits that claim nothing: a tagged member, a custom emoji, the room's own words
_NO_FIGURE_RE = re.compile(r"<@!?&?\d+>|<#\d+>|<a?:\w+:\d+>|\b0-?dtes?\b|\b401\(?k\)?s?|\b(?:69|420)\b", re.I)


def way(figs: dict | None) -> int:
    """1 when every series on the chart ended higher, -1 when every one ended
    lower, 0 otherwise. A room's count has no direction."""
    signs = set()
    for r in (figs or {}).get("series") or []:
        move = 0 if "total" in r or r.get("counted") or not r.get("first") else r["last"][1] if r.get("measured_from") else (
            (r["last"][1] / r["base"] - 1) * 100 if r.get("base") else r.get("change_first_to_last_pct") or 0)
        signs.add((move >= 2) - (move <= -2))
    return signs.pop() if len(signs) == 1 else 0


def claims(text: str, figs: dict | None = None) -> bool:
    """The words state a figure, a date, a pattern or a cause, or a direction
    the whole chart did not take."""
    went, text = way(figs), _NO_FIGURE_RE.sub(" ", text)
    return bool(_JOKE_BAR_RE.search(text) or went >= 0 and _DOWN_RE.search(text) or went <= 0 and _UP_RE.search(text))


_FILLER_RE = re.compile(r"^\s*(?:here(?:'s|\s+is|\s+are)\b|(?:those|these)\s+numbers\s+are\s+my\b|(?:ok(?:ay)?|done)\W*$|(?:data|sources?)\s*:)", re.I)


def _split(text: str) -> list[str]:
    return [s.strip() for ln in text.split("\n") for s in _SENTENCE_RE.split(ln.strip()) if re.search(r"[A-Za-z]{2}", s)]


def joke(answer: str, figs: dict | None = None) -> str:
    """Of the model's reply, the last one or two sentences that claim nothing."""
    text = re.sub(r"[*→]+|(?<!\w)_+|_+(?!\w)", "", answer or "")
    kept = [s for s in _split(text) if not claims(s, figs) and not _FILLER_RE.match(s)]
    return " ".join(kept[-2:])


def words(answer: str, turn, settled: str = "", posted=()) -> tuple[str, list[str]]:
    """(the reply, labels) under a chart of real figures: the facts from code,
    then the joke. `posted` are lines code wrote for this turn, which stay.
    `settled` is the reply with its unsourced lines cut, kept whole when the
    member also asked a question, or asked no chart and got one beside an
    analysis."""
    if not turn or not turn.png or (turn.spec or {}).get("invented"):
        return answer, []
    said = " ".join(facts(turn.figures, turn.spec))
    if not said:
        return answer, []
    lines = [ln for block in posted for ln in str(block).split("\n") if ln.strip() and ln in (answer or "")]
    rest, kept = answer or "", settled or ""
    for ln in (*lines, said):                    # the caption stands in for an empty reply
        rest, kept = rest.replace(ln, ""), kept.replace(ln, "")
    if not turn.wanted or _MORE_RE.search(turn.question or ""):
        more = "" if (settled or "").strip() == said else (settled or "").strip()
        return f"{said}\n\n{more}".strip(), ["chart-words:with-answer"]
    if _ASKS_RE.search(turn.question or ""):
        # an answer may carry figures the turn has seen, and still says nothing of the chart's course
        more = " ".join(s for s in _split(re.sub(r"[→]+", "", kept)) if not _CLAIM_RE.search(s) and not _WHEN_RE.search(s)
                        and not _FILLER_RE.match(s))
    else:
        more = joke(rest, turn.figures)
    return "\n\n".join(x for x in ("\n".join(lines), said, more) if x), ["chart-words:joke" if more else "chart-words:facts-only"]
