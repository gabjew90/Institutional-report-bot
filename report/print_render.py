"""The alert as Discord shows it (2026-10-28 redesign, spec
docs/superpowers/specs/2026-10-28-print-alerts-deterministic-design.md).

The message text is the lock-screen line ("Sep CPI: Hotter than
expected"). The embed has no title: the primary numbers, a blank line,
the secondary ones, a blank line, the takeaway. One metric per line and
no column alignment, since Discord's font is proportional and most of
the room reads on a phone.

CPI, PPI and PCE are shorter (owner, 2026-12-15): the two monthly rates
with a dot each (red above the forecast, green below, white in line), the
two yearly rates, the catch when a revision changes the read, and what it
means. The lines left out of the post (shelter, food, energy, spending, the
3-month rate) stay in `Alert.facts`, the plain text the ledger keeps for
/ask.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from report.print_data import CORE_MOM, Release, tenths
from report.print_templates import INFLATION, catch_sentence, month_name, pct
from report.print_verdict import Verdict, row_signal

# A data line longer than this wraps on a phone (tests check it).
MAX_DATA_LINE = 60

_PRIMARY = {
    "cpi": ["Core CPI m/m", "Core CPI y/y", "CPI m/m", "CPI y/y"],
    "ppi": ["Core PPI m/m", "Core PPI y/y", "PPI m/m", "PPI y/y"],
    "pce": ["Core PCE m/m", "Core PCE y/y", "PCE m/m", "PCE y/y"],
}
_SECONDARY = {
    "cpi": ["Shelter m/m", "Food m/m", "Energy m/m"],
    "ppi": ["PPI ex trade m/m"],
    "pce": ["Real Consumer Spending m/m", "Personal Spending m/m", "Personal Income m/m", "Saving Rate"],
    "jobs": ["Participation Rate", "Avg Weekly Hours"],
}
_THREE_M = {"cpi": "Core CPI, last 3 months annualized:", "pce": "Core PCE, last 3 months annualized:"}
_SHORT_MONTH = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


@dataclass
class Alert:
    content: str                     # the message text, without the mention
    lines: list[str] = field(default_factory=list)
    footer: str = ""
    # every figure in plain words, for the ledger: what /ask reads
    facts: list[str] = field(default_factory=list)


# The span a rate covers, after the figure: "MoM" and "YoY" were desk
# shorthand the room does not read (owner, 2026-11-06).
_SPAN = {"mom": " on the month", "yoy": " over the year"}


def metric_line(row: dict) -> str:
    """'Core CPI +0.3% on the month vs +0.2% expected'. A yearly rate or a
    level with no forecast is set against the month before instead
    ('Headline PCE 3.6% over the year, up from 3.4%'), since a bare level
    does not say which way it moved (owner, 2026-10-29). The unrounded
    figure is not shown (owner, 2026-11-06): the verdict is read at the
    published precision, and the extra decimal only raised the question
    why it was there."""
    line = f"{row['display']} {row['actual']}{_SPAN.get(row.get('transform'), '')}"
    if row.get("consensus") is not None:
        line += f" vs {row['consensus']} expected"
    elif row.get("transform") in ("yoy", "level") and row.get("prior") is not None:
        if row["prior"] == row["actual"]:
            line += ", unchanged"
        else:
            line += f", {'up' if row['actual_value'] > row['prior_value'] else 'down'} from {row['prior']}"
    return line


def _rows(rel: Release, labels: list[str]) -> list[str]:
    out = []
    for label in labels:
        row = rel.rows.get(label)
        if not row or row.get("actual") is None or row.get("hidden"):
            continue
        # nominal spending only when the feed forecast it: real spending
        # is the measure, and the forecast is for the nominal one
        if label == "Personal Spending m/m" and row.get("consensus") is None:
            continue
        out.append(metric_line(row))
    return out


def _revised(month: str, now: str, was: str, what: str = "") -> str:
    return f"{month}{' ' + what if what else ''} revised to {now} from {was}"


def _yearly_revised(r: dict) -> str:
    """'Sep hourly pay over the year revised to +3.2% from +3.0%': last
    month's yearly rate as the agency now has it, against what this alert
    posted. Without it, 'down from +3.2%' contradicted last month's 3.0%
    (2026-11-06 jobs alert)."""
    d = r["display"]
    d = d[:1].lower() + d[1:] if d[1:2].islower() else d
    return f"{_SHORT_MONTH[int(r['period'][5:7]) - 1]} {d} over the year revised to {r['now']} from {r['was']}"


def _payroll_revision_lines(rev: dict) -> list[str]:
    """Shown once, under the headline numbers: the months' total, then each
    month (owner, 2026-11-06; the total used to sit in the top block as
    '2-month revision +84K' and the takeaway said it a third time)."""
    months = rev.get("months") or []
    if len(months) == 1:
        m = months[0]
        return [_revised(month_name(m["period"]), f"{m['now']:+,.0f}K", f"{m['was']:+,.0f}K")]
    if not months:
        return []
    names = " and ".join(month_name(m["period"]) for m in months)
    net = rev.get("net") or 0
    head = (f"{names} revised {'up' if net > 0 else 'down'} {abs(net):,.0f}K in total" if net
            else f"{names} revised, no net change")
    return [head] + [f"{month_name(m['period'])} {m['now']:+,.0f}K, was {m['was']:+,.0f}K" for m in months]


def _clock(release_et: str) -> str:
    t = datetime.strptime(release_et, "%H:%M")
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def _names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _dissent_line(g: dict) -> str:
    size = {0.25: "quarter-point ", 0.5: "half-point "}.get(round(g["size"], 2) if g.get("size") else None, "")
    what = "no change" if g["move"] == "hold" else f"a {size}{g['move']}"
    return f"Dissent: {_names(g['names'])} wanted {what}"


def _projection_lines(proj: dict | None, year: str) -> list[str]:
    """This year, next year and the longer run, each against the previous
    projection meeting: 'End of 2027: 4.1%, was 3.6%'."""
    if not proj:
        return []
    prev = proj.get("prev_median") or {}
    lines = []
    for col in (year, str(int(year) + 1), "Longer run"):
        now = proj["median"].get(col)
        if now is None:
            continue
        name = "Longer run" if col == "Longer run" else f"End of {col}"
        was = prev.get(col) if proj.get("prev_label") else None
        if was is None:
            lines.append(f"{name}: {now:.1f}%")
        elif round(now - was, 4) == 0:
            lines.append(f"{name}: {now:.1f}%, unchanged")
        else:
            lines.append(f"{name}: {now:.1f}%, was {was:.1f}%")
    if not lines:
        return []
    head = f"Median rate projections vs {proj['prev_label']}:" if proj.get("prev_label") else "Median rate projections:"
    return [head] + lines


def _fomc_blocks(rel: Release, v: Verdict) -> tuple[list[str], list[str]]:
    f = rel.fomc or {}
    word = f["action"].capitalize()
    decision = v.signals.get("decision")
    if decision == 0:
        first = f"Decision: {word}, as expected"
    elif decision is not None and f.get("expected_action"):
        first = f"Decision: {word}, expected {f['expected_action']}"
    elif decision is not None:
        first = f"Decision: {word}, not expected"
    else:
        first = f"Decision: {word}"
    primary = [first, f"Target range: {f['low']:.2f}% to {f['high']:.2f}%"]
    if f.get("vote"):
        primary.append(f"Vote: {f['vote']}")
    secondary = [_dissent_line(g) for g in f.get("dissents") or []]
    secondary += _projection_lines(f.get("projections"), rel.period[:4])
    changes = f.get("changes") or []
    if changes:
        secondary.append("Statement changes:")
        for was, now in changes:
            if was:
                secondary.append(f"Was: {was}")
            secondary.append(f"Now: {now}" if now else "Now: removed")
    return primary, secondary


def _data_blocks(rel: Release) -> tuple[list[str], list[str]]:
    yearly = [_yearly_revised(r) for r in rel.yoy_revisions]
    if rel.key == "jobs":
        primary = _rows(rel, ["Non Farm Payrolls", "Unemployment Rate",
                              "Avg Hourly Earnings m/m", "Avg Hourly Earnings y/y"])
        secondary = _payroll_revision_lines(rel.payroll_revisions or {}) + yearly
        secondary += _rows(rel, _SECONDARY["jobs"])
        return primary, secondary
    primary = _rows(rel, _PRIMARY[rel.key])
    if rel.three_m is not None and rel.key in _THREE_M:
        primary.append(f"{_THREE_M[rel.key]} {rel.three_m:.1f}%")
    secondary = _rows(rel, _SECONDARY[rel.key])
    secondary += [_revised(month_name(r["period"]), pct(tenths(r["now"])), pct(tenths(r["was"])), "core")
                  for r in rel.prior_revisions]
    secondary += yearly
    return primary, secondary


_DOT = {1: "\U0001F534", -1: "\U0001F7E2", 0: "\u26AA"}


def _forecast_line(row: dict, name: str) -> str:
    """'🔴 Core **+0.4%** vs +0.2% expected', or the figure alone."""
    if row.get("consensus") is None:
        return f"{name} **{row['actual']}**"
    return f"{_DOT[row_signal(row)]} {name} **{row['actual']}** vs {row['consensus']} expected"


def _yearly_line(rel: Release, row: dict, name: str) -> str:
    """'Headline **5.7%**, down from 6.3%'. When last month's rate is no
    longer the one we posted, both are given: 'Core **4.9%** (Oct 4.7%,
    first 5.0%)', since 'up from 4.7%' contradicts the last alert."""
    line = f"{name} **{row['actual']}**"
    if row.get("prior") is None:
        return line
    rev = next((r for r in rel.yoy_revisions if r["label"] == row["label"]), None)
    if rev:
        return f"{line} ({_SHORT_MONTH[int(rev['period'][5:7]) - 1]} {rev['now']}, first {rev['was']})"
    if row["prior"] == row["actual"]:
        return f"{line}, unchanged"
    return f"{line}, {'up' if row['actual_value'] > row['prior_value'] else 'down'} from {row['prior']}"


def _inflation_lines(rel: Release, takeaway: str) -> list[str]:
    core, core_y, head, head_y = (rel.rows.get(label) or {} for label in _PRIMARY[rel.key])
    has = lambda row: row.get("actual") is not None
    month = [_forecast_line(r, n) for r, n in ((core, "Core"), (head, "Headline")) if has(r)]
    # the yearly forecast is shown only when it is what decided the title
    decides = core.get("consensus") is None and core_y.get("consensus") is not None
    year = [_forecast_line(r, n) if decides and n == "Core" else _yearly_line(rel, r, n)
            for r, n in ((core_y, "Core"), (head_y, "Headline")) if has(r)]
    catch = catch_sentence(rel)
    blocks = [("On the month", month), ("Over the year", year), ("The catch", [catch] if catch else []),
              ("What it means", [takeaway] if takeaway else [])]
    out: list[str] = []
    for head_text, body in blocks:
        if body:
            out += ([""] if out else []) + [f"**{head_text}**"] + body
    return out


def footer(spec, rel: Release, release_et: str) -> str:
    when = f"released {_clock(release_et)} ET"
    if rel.key == "fomc":
        return f"Federal Reserve statement · {when}"
    forecast = " · forecast: ForexFactory" if rel.has_consensus else ""
    return f"{spec.agency}{forecast} · {when}"


def render(spec, rel: Release, v: Verdict, takeaway: str, release_et: str) -> Alert:
    """`spec` is the release's print_watch.ReleaseSpec."""
    primary, secondary = _fomc_blocks(rel, v) if rel.key == "fomc" else _data_blocks(rel)
    lines = list(primary)
    if secondary:
        lines += [""] + secondary
    if takeaway:
        lines += ["", f"Takeaway: {takeaway}"]
    content = f"{_SHORT_MONTH[int(rel.period[5:7]) - 1]} {spec.name}: {v.label}"
    facts = list(lines)
    if rel.key in INFLATION:
        catch = catch_sentence(rel)
        facts = [ln for ln in primary + secondary + ([f"Catch: {catch}"] if catch else [])
                 + ([f"Takeaway: {takeaway}"] if takeaway else []) if ln]
        lines = _inflation_lines(rel, takeaway)
    return Alert(content=content, lines=lines, footer=footer(spec, rel, release_et), facts=facts)
