"""The alert's takeaway, built from fixed sentences filled with the
release's own figures (2026-10-28 redesign, owner-approved text in
docs/superpowers/specs/2026-10-28-print-alerts-deterministic-design.md).

No model call: the alert posts the moment the agency's number is read,
and the same verdict always reads the same way. Jobs and the FOMC get two
or three sentences: what came in stronger or weaker, the supporting facts,
then what it means for the Fed and the first market effect. CPI, PPI and
PCE (owner, 2026-12-15) get one or two under "What it means", plus the
"catch" when last month's revision changes the read. Sentences state facts
and never say a component "drove" the result, since contributions are not
computed.

Only CPI says which way Treasury yields tend to go. Replayed over 2014 to
2026, the 2-year yield rose 5.1 basis points on average the day CPI came in
hotter (30 days up, 11 down) and 0.3 on PPI (22 and 19) and 0.6 on PCE (7
and 9), so the line was not true of those two.
"""
from __future__ import annotations

from datetime import date

from report.print_data import CORE_MOM, Release, tenths
from report.print_verdict import CANCEL_MIN_TENTHS, DOVISH, HAWKISH, MONTHS, Verdict, core_gap

# Net payroll revisions this size are worth a sentence, in thousands.
REVISION_SENTENCE_K = 50

# Plain words, not desk shorthand ("leans hawkish"), owner 2026-11-06.
_FED = {
    (HAWKISH, "tightening"): "That supports another rate hike",
    (HAWKISH, "easing"): "That makes another rate cut less likely",
    (HAWKISH, "neutral"): "That points toward higher rates",
    (DOVISH, "tightening"): "That eases pressure on the Fed to hike again",
    (DOVISH, "easing"): "That supports another rate cut",
    (DOVISH, "neutral"): "That points toward lower rates",
}
_YIELDS = {HAWKISH: "push Treasury yields up", DOVISH: "pull Treasury yields down"}
NO_SIGNAL = "The report gives the Fed no clear new signal."
# CPI, PPI and PCE use the shorter form the owner approved (2026-12-15).
NO_SIGNAL_SHORT = "No clear new signal for the Fed."
INCOMPLETE = "The initial release is incomplete."
_COUNT = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}


def month_name(period: str) -> str:
    return MONTHS[int(period[5:7]) - 1]


def fed_sentence(direction: str | None, policy: dict) -> str:
    if direction not in (HAWKISH, DOVISH):
        return NO_SIGNAL
    base = _FED[(direction, policy.get("direction") or "neutral")]
    return f"{base}, and reports like this tend to {_YIELDS[direction]}."


def _moved(value: float) -> str:
    if round(value, 1) == 0:
        return "was flat"
    return f"{'rose' if value > 0 else 'fell'} {abs(value):.1f}%"


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _point_phrase(size: float | None) -> str:
    return {0.25: "a quarter point", 0.5: "half a point", 0.75: "three quarters of a point",
            1.0: "a full point"}.get(round(size, 2) if size is not None else None,
                                     f"{size:.2f} point" if size else "")


# ------------------------------------------------------------ inflation

INFLATION = ("cpi", "ppi", "pce")
_SUBJECT = {"cpi": "Core inflation", "ppi": "Core producer prices", "pce": "Core inflation"}


def pct(t: int) -> str:
    """Tenths of a point as a signed monthly rate. Zero carries no sign
    (2026-12-15: "revised to -0.0%")."""
    return "0.0%" if t == 0 else f"{t / 10:+.1f}%"


def catch_sentence(rel: Release) -> str:
    """What a revision to last month's core rate does to the picture: the
    revision, then the two months together against what the first figure and
    the forecast implied. '' below CANCEL_MIN_TENTHS."""
    gap, rev = core_gap(rel)
    if abs(rev) < CANCEL_MIN_TENTHS:
        return ""
    r = rel.prior_revisions[0]
    now, was = tenths(r["now"]), tenths(r["was"])
    out = f"{month_name(r['period'])} core was revised to {pct(now)} from {pct(was)}."
    if gap is None:
        return out
    row = rel.rows[CORE_MOM[rel.key]]
    total, implied = tenths(row["actual_value"]) + now, tenths(row["consensus_value"]) + was
    where = "matching" if total == implied else "above" if total > implied else "below"
    return (f"{out} Over the two months core {_moved(total / 10)}, {where} the "
            f"{pct(implied).lstrip('+')} forecasters implied.")


def goal_sentence(rel: Release) -> str | None:
    """Where core PCE, the gauge the Fed's 2% goal is set on,
    stands over the year (owner review, 2026-10-29)."""
    yoy = rel.value("Core PCE y/y")
    return None if yoy is None else f"Core PCE is running at {yoy:.1f}% a year, against the Fed's 2% goal."


def next_release(key: str, today_iso: str) -> str:
    """'Wed Nov 25' for the next scheduled release of `key`, or ''."""
    from world_context import OFFICIAL_RELEASES
    for day in sorted(OFFICIAL_RELEASES):
        if day > today_iso and key in OFFICIAL_RELEASES[day]:
            d = date.fromisoformat(day)
            return f"{d.strftime('%a %b')} {d.day}"
    return ""


def _context(rel: Release, today_iso: str) -> str:
    """The sentence a report with no direction for the Fed ends on."""
    if rel.key == "pce":
        return goal_sentence(rel) or NO_SIGNAL_SHORT
    when = next_release("pce", today_iso) if rel.key == "ppi" else ""
    return f"PPI matters mostly for what it implies for core PCE, out {when}." if when else NO_SIGNAL_SHORT


def _inflation(rel: Release, v: Verdict, policy: dict, today_iso: str) -> str:
    subject, core = _SUBJECT[rel.key], rel.value(CORE_MOM[rel.key])
    if v.kind == "cancelled":
        hot = v.signals.get("cancelled") == 1
        return f"A {'hot' if hot else 'cool'} month on top of a {'softer' if hot else 'hotter'} one. {NO_SIGNAL_SHORT}"
    if v.kind == "mixed":
        return f"Core and headline pointed in opposite directions. {_context(rel, today_iso)}"
    if v.kind == "no_forecast":
        return f"{subject} {_moved(core)} on the month." if core is not None else (goal_sentence(rel) or "")
    if v.kind == "in_line":
        head = v.signals.get("headline")
        also = f", and headline came in {'above' if head > 0 else 'below'} it" if head else ""
        return f"{subject} matched the forecast{also}. {_context(rel, today_iso)}"
    first = f"{subject} came in {'above' if v.kind == 'hotter' else 'below'} the forecast."
    if rel.key == "cpi":
        return f"{first} {fed_sentence(v.direction, policy)}"
    context = _context(rel, today_iso)      # a surprise is never followed by "no signal"
    return first if context == NO_SIGNAL_SHORT else f"{first} {context}"


# ----------------------------------------------------------------- jobs

def _jobs(rel: Release, v: Verdict) -> list[str]:
    s = v.signals
    rev = rel.payroll_revisions or {}
    net = rev.get("net")
    phrases = {
        ("unemployment", 1): "unemployment came in lower than expected",
        ("unemployment", -1): "unemployment came in higher than expected",
        ("wages", 1): "pay growth was faster than expected",
        ("wages", -1): "pay growth was slower than expected",
        ("payrolls", 1): "payroll growth beat expectations",
        ("payrolls", -1): "payroll growth fell short of expectations",
    }
    others = [(k, s.get(k)) for k in ("unemployment", "wages") if s.get(k)]
    if v.kind == "no_forecast":
        pay, unemp = rel.value("Non Farm Payrolls"), rel.value("Unemployment Rate")
        facts = []
        if pay is not None:
            facts.append(f"payrolls {'rose' if pay >= 0 else 'fell'} by {abs(pay):,.0f}K")
        if unemp is not None:
            facts.append(f"unemployment was {unemp:.1f}%")
        return [_cap(_join(facts)) + "."] if facts else []
    if s.get("cancelled"):
        beat = s["cancelled"] > 0
        first = (f"Payroll growth {'beat' if beat else 'fell short of'} expectations, but "
                 f"{'downward' if beat else 'upward'} revisions to the prior two months cancel it out.")
        out = [first]
        if others:
            out.append(_cap(_join([phrases[o] for o in others])) + ".")
        return out
    named = [(k, s.get(k)) for k in ("payrolls", "unemployment", "wages") if s.get(k)]
    if not named:
        out = ["Hiring, unemployment and pay all matched expectations."]
    elif len(named) == 3 and len({n[1] for n in named}) == 1:
        out = [f"Hiring, unemployment and pay all came in {'stronger' if named[0][1] > 0 else 'weaker'} "
               "than expected."]
    else:
        stronger = [phrases[n] for n in named if n[1] > 0]
        weaker = [phrases[n] for n in named if n[1] < 0]
        text = _join(stronger) if stronger else ""
        if weaker:
            text = f"{text}, but {_join(weaker)}" if text else _join(weaker)
        out = [_cap(text) + "."]
    if net is not None and abs(net) >= REVISION_SENTENCE_K and len(rev.get("months") or []) == 2:
        # the total is in the lines above; the takeaway says only which way
        out[0] = out[0][:-1] + f", and the two months before were revised {'lower' if net < 0 else 'higher'}."
    else:
        part = rel.rows.get("Participation Rate")
        a, p = (part or {}).get("actual_value"), (part or {}).get("prior_value")
        if a is not None and p is not None and round(a, 1) != round(p, 1):
            out.append(f"Participation {'rose' if a > p else 'fell'} to {a:.1f}%.")
    return out


# ----------------------------------------------------------------- FOMC

_TOPICS = (("growth", ("activity", "growth", "spending", "investment", "productivity")),
           ("inflation", ("inflation", "price")),
           ("jobs", ("job", "unemployment", "labor", "employment")))


def statement_topics(changes: list[tuple[str | None, str | None]]) -> list[str]:
    text = " ".join(f"{a or ''} {b or ''}" for a, b in changes).lower()
    return [name for name, words in _TOPICS if any(w in text for w in words)]


def _dissent_clause(dissents: list[dict]) -> str:
    bits = []
    for g in dissents:
        n = len(g["names"])
        what = {"hike": "a hike", "cut": "a cut", "hold": "no change"}[g["move"]]
        bits.append(f"{_COUNT.get(n, str(n))} official{'s' if n > 1 else ''} voted for {what}")
    return _join(bits)


def projection_sentence(proj: dict | None, year: str) -> str | None:
    """Next year's median rate projection against the previous projection
    meeting's: 'Officials now see rates at 3.6% at the end of 2027, up
    from 3.4% in September.'"""
    if not proj:
        return None
    nxt = str(int(year) + 1)
    now, was = proj["median"].get(nxt), proj["prev_median"].get(nxt)
    if now is None:
        return None
    if was is None or not proj.get("prev_label"):
        return f"Officials see rates at {now:.1f}% at the end of {nxt}."
    if round(now - was, 4) == 0:
        return f"Officials still see rates at {now:.1f}% at the end of {nxt}, as in {proj['prev_label']}."
    way = "up" if now > was else "down"
    return (f"Officials now see rates at {now:.1f}% at the end of {nxt}, "
            f"{way} from {was:.1f}% in {proj['prev_label']}.")


def _fomc(rel: Release, v: Verdict) -> list[str]:
    f = rel.fomc or {}
    rng = f"{f['low']:.2f}% to {f['high']:.2f}%"
    by = _point_phrase(f.get("size"))
    if f["action"] == "hold":
        s1 = f"The Fed held rates at {rng}"
    else:
        verb = "raised" if f["action"] == "hike" else "cut"
        s1 = f"The Fed {verb} rates {'by ' + by + ' ' if by else ''}to {rng}"
    decision = v.signals.get("decision")
    if decision == 0:
        s1 += ", as expected"
    elif decision is not None:
        s1 += ", which was not expected"
    if f.get("dissents"):
        s1 += f", and {_dissent_clause(f['dissents'])}"
    out = [s1 + "."]
    # at projection meetings the rate outlook takes the second sentence,
    # otherwise the statement's changed topics do
    outlook = projection_sentence(f.get("projections"), rel.period[:4])
    topics = statement_topics(f.get("changes") or [])
    if outlook:
        out.append(outlook)
    elif topics:
        out.append(f"The statement changed how it describes {_join(topics)}.")
    if v.direction in (HAWKISH, DOVISH):
        out.append(f"Decisions like this tend to {_YIELDS[v.direction]}.")
    elif decision == 0:
        out.append("With the decision expected, the press conference at 2:30 PM ET is the next test.")
    else:
        out.append("The press conference at 2:30 PM ET is the next test.")
    return out


# ---------------------------------------------------------------- entry

def takeaway(rel: Release, v: Verdict, policy: dict, today_iso: str) -> str:
    """The takeaway text, without its 'Takeaway:' label."""
    if v.kind == "incomplete":
        return INCOMPLETE
    if rel.key == "fomc":
        return " ".join(_fomc(rel, v))
    if rel.key in INFLATION:
        return _inflation(rel, v, policy, today_iso)
    body = [b for b in _jobs(rel, v) if b]
    if v.kind != "no_forecast":
        body = body[:2] + [fed_sentence(v.direction, policy)]
    return " ".join(body[:3])
