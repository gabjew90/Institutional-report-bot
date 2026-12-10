"""Economic print alerts built with no model call (2026-10-28 redesign,
spec docs/superpowers/specs/2026-10-28-print-alerts-deterministic-design.md).

The golden replays are the five prints the bot posted between 2026-09-16
and 2026-10-28 (tests/fixtures/print_alerts/, copied from the worker's
/data/print-alerts ledger), rendered under the new rules. The scenario
cases cover, for every release: clearly above, clearly below, in line,
mixed, a large revision, missing secondary data and missing primary data."""
import asyncio
import json
import re
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from report import print_data as PD
from report import print_render as PR
from report import print_templates as PT
from report import print_verdict as PV
from report import print_watch as PW

LEDGER = json.loads(Path("tests/fixtures/print_alerts/ledger_2026-09-16_to_10-28.json").read_text(encoding="utf-8"))
SPEC = {s.key: s for s in PW.SPECS}
TIGHTENING = {"last_action": "hold", "direction": "tightening"}


def release(key, values, period="2026-09", **kw):
    """A Release from {label: (actual, consensus, prior)}, rows built the
    way build_rows builds them."""
    spec = SPEC[key]
    rows = {}
    for ln in spec.lines:
        if ln.label in values:
            a, c, p = (list(values[ln.label]) + [None, None])[:3]
            rows[ln.label] = PW.make_row(ln, period, a, c, p)
    return PD.Release(key=key, period=period, rows=rows, **kw)


def alert(rel, today="2026-10-14", policy=TIGHTENING, release_et="08:30"):
    v = PV.verdict_for(rel)
    take = PT.takeaway(rel, v, policy, today)
    return PR.render(SPEC[rel.key], rel, v, take, release_et), v


def takeaway_of(a):
    return next(ln for ln in a.lines if ln.startswith("Takeaway: "))[len("Takeaway: "):]


def _voice_clean(a):
    from ai_analysis.voice_rules import compose_lint_patterns
    pats = [(re.compile(rx, re.I), kind) for rx, kind in compose_lint_patterns()]
    # the Fed's own wording is quoted as it stands
    own = [a.content, a.footer] + [ln for ln in a.lines if not ln.startswith(("Was: ", "Now: "))]
    return [(kind, ln) for ln in own for p, kind in pats if p.search(ln)]


def _data_lines(a):
    out = []
    for ln in a.lines:
        if ln.startswith("Takeaway: "):
            break
        if ln and not ln.startswith(("Was: ", "Now: ", "Dissent: ", "Statement changes")):
            out.append(ln)
    return out


# ------------------------------------------------------------ verdicts

@pytest.mark.parametrize("core,head,label,direction", [
    ((0.4, 0.3), (0.4, 0.3), "Hotter than expected", PV.HAWKISH),
    ((0.4, 0.3), (0.3, 0.3), "Hotter than expected", PV.HAWKISH),
    ((0.4, 0.3), None, "Hotter than expected", PV.HAWKISH),
    ((0.2, 0.3), (0.2, 0.3), "Cooler than expected", PV.DOVISH),
    ((0.2, 0.3), (0.3, 0.3), "Cooler than expected", PV.DOVISH),
    ((0.4, 0.3), (0.2, 0.3), "Mixed", None),
    ((0.2, 0.3), (0.4, 0.3), "Mixed", None),
    ((0.3, 0.3), (0.5, 0.3), "In line with expectations", None),
    ((0.3, 0.3), (0.3, 0.3), "In line with expectations", None),
    ((0.3, None), (0.3, 0.3), "Released, no forecast to compare", None),
])
def test_inflation_truth_table(core, head, label, direction):
    vals = {"Core CPI m/m": core}
    if head:
        vals["CPI m/m"] = head
    v = PV.verdict_for(release("cpi", vals))
    assert (v.label, v.direction) == (label, direction)


def test_the_verdict_uses_the_published_precision_not_the_unrounded_figure():
    """+0.34% publishes as +0.3%: against a +0.3% forecast that is in line,
    and the unrounded figure is shown as context only."""
    rel = release("cpi", {"Core CPI m/m": (0.3, 0.3), "CPI m/m": (0.3, 0.3)})
    rel.unrounded["Core CPI m/m"] = 0.34
    a, v = alert(rel)
    assert v.label == "In line with expectations"
    assert a.lines[0] == "Core CPI +0.3% on the month vs +0.3% expected"


def test_core_yoy_decides_when_core_mom_has_no_forecast():
    v = PV.verdict_for(release("pce", {"Core PCE m/m": (0.3,), "Core PCE y/y": (3.1, 3.0)}))
    assert v.label == "Hotter than expected"


@pytest.mark.parametrize("pay,unemp,wages,net,label", [
    ((225, 170), (4.0, 4.1), (0.4, 0.3), None, "Stronger than expected"),
    ((225, 170), (4.1, 4.1), (0.4, 0.3), None, "Stronger than expected"),
    ((60, 170), (4.3, 4.1), (0.2, 0.3), None, "Weaker than expected"),
    ((225, 170), (4.2, 4.1), (0.3, 0.3), None, "Mixed"),
    ((225, 170), (4.1, 4.1), (0.3, 0.3), None, "Slightly stronger than expected"),
    ((150, 170), (4.2, 4.1), (0.3, 0.3), None, "Slightly weaker than expected"),
    ((140, 150), (4.1, 4.1), (0.3, 0.3), None, "In line with expectations"),
    ((230, 170), (4.1, 4.1), (0.3, 0.3), -70, "In line with expectations"),   # revisions cancel the beat
    ((230, 170), (4.1, 4.1), (0.3, 0.3), -40, "Slightly stronger than expected"),
    ((220, None), (4.1, 4.1), (0.3, 0.3), None, "Released, no forecast to compare"),
])
def test_jobs_truth_table(pay, unemp, wages, net, label):
    rel = release("jobs", {"Non Farm Payrolls": pay, "Unemployment Rate": unemp,
                           "Avg Hourly Earnings m/m": wages})
    if net is not None:
        rel.payroll_revisions = {"months": [{"period": "2026-07", "now": 0, "was": 0},
                                            {"period": "2026-08", "now": net, "was": 0}], "net": net}
    assert PV.verdict_for(rel).label == label


def test_payrolls_within_the_band_are_in_line():
    for actual in (120, 170, 220):
        v = PV.verdict_for(release("jobs", {"Non Farm Payrolls": (actual, 170)}))
        assert v.signals["payrolls"] == 0
    assert PV.verdict_for(release("jobs", {"Non Farm Payrolls": (221, 170)})).signals["payrolls"] == 1


def _fomc(action="hold", high=4.0, expected=4.0, dissent_net=0, prev_net=0, projection=None):
    return PD.Release(key="fomc", period="2026-10", fomc={
        "action": action, "low": high - 0.25, "high": high, "size": 0.25 if action != "hold" else 0.0,
        "prior_high": high if action == "hold" else high - 0.25, "expected": expected,
        "expected_action": None, "vote": "12-0", "dissents": [], "dissent_net": dissent_net,
        "prev_dissent_net": prev_net, "changes": [], "projection_signal": projection, "url": ""})


@pytest.mark.parametrize("kw,label,direction", [
    (dict(action="hike", high=4.25, expected=4.0), "Surprise hike, hawkish", PV.HAWKISH),
    (dict(action="hold", high=4.0, expected=4.25), "Surprise hold, dovish", PV.DOVISH),
    (dict(dissent_net=2, prev_net=0), "Hawkish hold", PV.HAWKISH),
    (dict(dissent_net=-1, prev_net=0), "Dovish hold", PV.DOVISH),
    (dict(dissent_net=2, prev_net=2), "Hold as expected", None),
    # the projections outrank the dissents (owner, 2026-12-09)
    (dict(dissent_net=2, prev_net=0, projection=-1), "Dovish hold", PV.DOVISH),
    (dict(action="hike", high=4.25, expected=4.25, dissent_net=0, prev_net=1, projection=1),
     "Hawkish hike", PV.HAWKISH),          # the 12-09 meeting, titled "Hike, mixed signals"
    (dict(dissent_net=0, prev_net=1, projection=0), "Dovish hold", PV.DOVISH),   # medians unchanged
    (dict(projection=1), "Hawkish hold", PV.HAWKISH),
    (dict(expected=None, dissent_net=1, prev_net=0), "Hawkish hold", PV.HAWKISH),
    (dict(expected=None), "Hold", None),
    (dict(prev_net=None, dissent_net=2), "Hold as expected", None),   # no earlier vote to compare
])
def test_fomc_truth_table(kw, label, direction):
    v = PV.verdict_for(_fomc(**kw))
    assert (v.label, v.direction) == (label, direction)


@pytest.mark.parametrize("actions,direction", [
    (["hold", "hike"], "tightening"),
    (["cut", "hold"], "easing"),
    (["hold", "hold", "hold", "hold", "hike"], "neutral"),     # the hike is five decisions back
    ([], "neutral"),
    ([None, "hike"], "tightening"),
])
def test_policy_state_reads_the_last_move(actions, direction):
    assert PV.policy_state(actions)["direction"] == direction


@pytest.mark.parametrize("direction,policy,text", [
    (PV.HAWKISH, "tightening", "That supports another rate hike, and reports like this tend to push Treasury yields up."),
    (PV.HAWKISH, "easing", "That makes another rate cut less likely, and reports like this tend to push Treasury yields up."),
    (PV.DOVISH, "tightening", "That eases pressure on the Fed to hike again, and reports like this tend to pull Treasury yields down."),
    (PV.DOVISH, "easing", "That supports another rate cut, and reports like this tend to pull Treasury yields down."),
    (PV.DOVISH, "neutral", "That points toward lower rates, and reports like this tend to pull Treasury yields down."),
    (None, "tightening", "The report gives the Fed no clear new signal."),
])
def test_fed_sentence_follows_the_regime(direction, policy, text):
    assert PT.fed_sentence(direction, {"direction": policy}) == text


# ------------------------------------------------------- golden replays

@pytest.fixture
def ledger_dir():
    """The real ledger up to each print, so the policy state is read the
    way the worker reads it."""
    with tempfile.TemporaryDirectory() as td:
        base = Path(td) / "print-alerts"
        base.mkdir()
        for day, d in LEDGER.items():
            (base / f"{day}.json").write_text(json.dumps(d), encoding="utf-8")
        with patch("config.settings.db_path", str(Path(td) / "reports.db")):
            yield


def test_golden_sep16_fomc_hike(ledger_dir):
    parsed = {"action": "raise", "low": 3.75, "high": 4.0, "size": 0.25, "vote": "12-0", "text": ""}
    rel = PD.fomc_release(parsed, [{"event": "FOMC Interest Rate Decision", "estimate": 4.0}], None, "2026-09-16")
    a, v = PW.compose_alert(PW.FOMC, rel, "2026-09-16", "14:00")
    assert a.content == "Sep FOMC: Hike as expected"
    assert a.lines == [
        "Decision: Hike, as expected",
        "Target range: 3.75% to 4.00%",
        "Vote: 12-0",
        "",
        "Takeaway: The Fed raised rates by a quarter point to 3.75% to 4.00%, as expected. "
        "With the decision expected, the press conference at 2:30 PM ET is the next test.",
    ]
    assert a.footer == "Federal Reserve statement · released 2:00 PM ET"


def test_golden_sep30_pce(ledger_dir):
    rel = release("pce", {"Core PCE m/m": (0.2, 0.3), "Core PCE y/y": (3.0,), "PCE m/m": (0.3,),
                          "PCE y/y": (3.4,)}, period="2026-08")
    a, v = PW.compose_alert(PW.PCE, rel, "2026-09-30", "08:30")
    assert a.content == "Aug PCE: Cooler than expected"
    assert a.lines == [
        "Core PCE +0.2% on the month vs +0.3% expected",
        "Core PCE 3.0% over the year",
        "Headline PCE +0.3% on the month",
        "Headline PCE 3.4% over the year",
        "",
        "Takeaway: Core PCE, the Fed's preferred inflation gauge, rose less than expected. "
        "That eases pressure on the Fed to hike again, and reports like this "
        "tend to pull Treasury yields down.",
    ]
    assert a.footer == "BEA · forecast: ForexFactory · released 8:30 AM ET"


def test_golden_oct2_jobs(ledger_dir):
    rel = release("jobs", {"Non Farm Payrolls": (29, 89), "Unemployment Rate": (4.2, 4.1),
                           "Avg Hourly Earnings m/m": (0.1, 0.3), "Avg Hourly Earnings y/y": (3.0, None, 3.1),
                           "Participation Rate": (61.8, None, 61.6)})
    rel.payroll_revisions = {"months": [{"period": "2026-07", "now": -10, "was": 21},
                                        {"period": "2026-08", "now": 133, "was": 162}], "net": -60}
    a, v = PW.compose_alert(PW.JOBS, rel, "2026-10-02", "08:30")
    assert a.content == "Sep Jobs: Weaker than expected"
    assert a.lines == [
        "Nonfarm payrolls +29K vs +89K expected",
        "Unemployment 4.2% vs 4.1% expected",
        "Hourly pay +0.1% on the month vs +0.3% expected",
        "Hourly pay +3.0% over the year, down from +3.1%",
        "",
        "July and August revised down 60K in total",
        "July -10K, was +21K",
        "August +133K, was +162K",
        "Participation 61.8%, up from 61.6%",
        "",
        "Takeaway: Hiring, unemployment and pay all came in weaker than expected, and the two "
        "months before were revised lower. That eases pressure on the Fed to hike again, "
        "and reports like this tend to pull Treasury yields down.",
    ]


def test_golden_nov6_jobs_reads_once_and_names_a_yearly_revision(ledger_dir):
    # 2026-11-06: the revision total sat in the top block, the monthly lines
    # and the takeaway, and "down from +3.2%" contradicted the 3.0% we posted
    # for September a month earlier (owner: confusing)
    rel = release("jobs", {"Non Farm Payrolls": (165, 65), "Unemployment Rate": (4.1, 4.2),
                           "Avg Hourly Earnings m/m": (0.4, 0.3), "Avg Hourly Earnings y/y": (3.1, None, 3.2),
                           "Participation Rate": (61.9, None, 61.8), "Avg Weekly Hours": (34.4, None, 34.4)},
                  period="2026-10")
    rel.payroll_revisions = {"months": [{"period": "2026-08", "now": 186, "was": 133},
                                        {"period": "2026-09", "now": 60, "was": 29}], "net": 84}
    prev = {"rows": [{"label": "Avg Hourly Earnings y/y", "actual_value": 3.0, "period": "2026-09"}]}
    rel.yoy_revisions = PD.yoy_revisions(list(rel.rows.values()), rel.period, prev)
    a, v = PW.compose_alert(PW.JOBS, rel, "2026-11-06", "08:30")
    assert a.content == "Oct Jobs: Stronger than expected"
    assert a.lines == [
        "Nonfarm payrolls +165K vs +65K expected",
        "Unemployment 4.1% vs 4.2% expected",
        "Hourly pay +0.4% on the month vs +0.3% expected",
        "Hourly pay +3.1% over the year, down from +3.2%",
        "",
        "August and September revised up 84K in total",
        "August +186K, was +133K",
        "September +60K, was +29K",
        "Sep hourly pay over the year revised to +3.2% from +3.0%",
        "Participation 61.9%, up from 61.8%",
        "Weekly hours 34.4, unchanged",
        "",
        "Takeaway: Hiring, unemployment and pay all came in stronger than expected, and the two "
        "months before were revised higher. That supports another rate hike, and reports like "
        "this tend to push Treasury yields up.",
    ]
    assert all(len(ln) <= PR.MAX_DATA_LINE for ln in a.lines if not ln.startswith("Takeaway"))


def test_golden_oct14_cpi(ledger_dir):
    rel = release("cpi", {"Core CPI m/m": (0.3, 0.2), "Core CPI y/y": (2.6, 2.5), "CPI m/m": (0.6, 0.6),
                          "CPI y/y": (3.7, 3.6), "Shelter m/m": (0.4,), "Energy m/m": (5.2,),
                          "Food m/m": (0.0,)}, three_m=3.4)
    a, v = PW.compose_alert(PW.CPI, rel, "2026-10-14", "08:30")
    assert a.content == "Sep CPI: Hotter than expected"
    assert a.lines == [
        "Core CPI +0.3% on the month vs +0.2% expected",
        "Core CPI 2.6% over the year vs 2.5% expected",
        "Headline CPI +0.6% on the month vs +0.6% expected",
        "Headline CPI 3.7% over the year vs 3.6% expected",
        "Core CPI, last 3 months annualized: 3.4%",
        "",
        "Shelter +0.4% on the month",
        "Food 0.0% on the month",
        "Energy +5.2% on the month",
        "",
        "Takeaway: Core inflation rose more than expected. Shelter rose 0.4% and energy 5.2% on "
        "the month. That supports another rate hike, and reports like "
        "this tend to push Treasury yields up.",
    ]


def test_golden_oct28_fomc_hawkish_hold(ledger_dir):
    """Today's decision: an expected hold with two dissents for a hike,
    after a unanimous September vote."""
    stored = LEDGER["2026-10-28"]["fomc"]["statement"]
    parsed = PW.parse_fomc_statement("<p>" + stored + "</p>")
    prev = PW.previous_post("fomc", before="2026-10-28")
    assert prev["lines"][0].startswith("**Fed hikes**")
    rel = PD.fomc_release(parsed, [{"event": "FOMC Interest Rate Decision", "estimate": 4.0}], prev, "2026-10-28")
    a, v = PW.compose_alert(PW.FOMC, rel, "2026-10-28", "14:00")
    assert a.content == "Oct FOMC: Hawkish hold"
    assert a.lines == [
        "Decision: Hold, as expected",
        "Target range: 3.75% to 4.00%",
        "Vote: 10-2",
        "",
        "Dissent: Cook and Hammack wanted a quarter-point hike",
        "",
        "Takeaway: The Fed held rates at 3.75% to 4.00%, as expected, and two officials voted "
        "for a hike. Decisions like this tend to push Treasury yields up.",
    ]


def test_the_next_fomc_compares_with_todays_stored_statement(ledger_dir):
    """December reads October's statement from the ledger: the changed
    sentence shows as was / now, the decision and vote sentences never."""
    stored = LEDGER["2026-10-28"]["fomc"]["statement"]
    dec = stored.replace("10 - 2 vote", "12 - 0 vote").replace(
        "Economic activity is expanding at a strong pace.", "Economic activity has slowed.").split(" Voting against")[0]
    parsed = PW.parse_fomc_statement("<p>" + dec + "</p>")
    prev = PW.previous_post("fomc", before="2026-12-09")
    rel = PD.fomc_release(parsed, [{"event": "FOMC Interest Rate Decision", "estimate": 4.0}], prev, "2026-12-09")
    a, v = PW.compose_alert(PW.FOMC, rel, "2026-12-09", "14:00")
    assert a.lines[4:7] == ["Statement changes:", "Was: Economic activity is expanding at a strong pace.",
                            "Now: Economic activity has slowed."]
    # two dissents for a hike in October, none now: the dissent signal turns dovish
    assert v.label == "Dovish hold"
    assert "The statement changed how it describes growth." in takeaway_of(a)


# ----------------------------------------------- scenarios, every release

def _scenarios():
    cpi = {
        "hotter": {"Core CPI m/m": (0.5, 0.3), "Core CPI y/y": (3.1, 3.0), "CPI m/m": (0.6, 0.4), "CPI y/y": (3.4, 3.3),
                   "Shelter m/m": (0.4,), "Food m/m": (0.1,), "Energy m/m": (1.4,)},
        "cooler": {"Core CPI m/m": (0.1, 0.3), "Core CPI y/y": (2.9, 3.0), "CPI m/m": (0.1, 0.3), "CPI y/y": (3.1, 3.2)},
        "in_line": {"Core CPI m/m": (0.3, 0.3), "Core CPI y/y": (3.0, 3.0), "CPI m/m": (0.5, 0.3), "CPI y/y": (3.2, 3.2)},
        "mixed": {"Core CPI m/m": (0.4, 0.3), "CPI m/m": (0.1, 0.3)},
        "missing_secondary": {"Core CPI m/m": (0.4, 0.3), "Core CPI y/y": (3.1, 3.0), "CPI m/m": (0.4, 0.3), "CPI y/y": (3.3, 3.3)},
        "missing_primary": {"Core CPI m/m": (0.4,), "CPI m/m": (0.4,)},
    }
    return {
        "cpi": cpi,
        "ppi": {
            "hotter": {"Core PPI m/m": (0.5, 0.2), "Core PPI y/y": (3.0, 2.8), "PPI m/m": (0.6, 0.2), "PPI y/y": (3.1, 2.9),
                       "PPI ex trade m/m": (0.3,)},
            "cooler": {"Core PPI m/m": (-0.1, 0.2), "PPI m/m": (-0.2, 0.2)},
            "in_line": {"Core PPI m/m": (0.2, 0.2), "PPI m/m": (0.2, 0.2)},
            "mixed": {"Core PPI m/m": (0.4, 0.2), "PPI m/m": (0.0, 0.2)},
            "missing_secondary": {"Core PPI m/m": (0.4, 0.2), "PPI m/m": (0.3, 0.2)},
            "missing_primary": {"Core PPI m/m": (0.4,)},
        },
        "pce": {
            "hotter": {"Core PCE m/m": (0.4, 0.2), "Core PCE y/y": (3.1,), "PCE m/m": (0.4,), "PCE y/y": (3.3,),
                       "Real Consumer Spending m/m": (0.6,), "Personal Income m/m": (0.3, 0.4), "Saving Rate": (4.1, None, 4.4)},
            "cooler": {"Core PCE m/m": (0.1, 0.2), "Core PCE y/y": (2.8,)},
            "in_line": {"Core PCE m/m": (0.2, 0.2)},
            "mixed": {"Core PCE m/m": (0.3, 0.2), "Core PCE y/y": (2.9,)},
            "missing_secondary": {"Core PCE m/m": (0.3, 0.2), "PCE m/m": (0.3,)},
            "missing_primary": {"Core PCE y/y": (2.9,)},
        },
        "jobs": {
            "hotter": {"Non Farm Payrolls": (225, 170), "Unemployment Rate": (4.0, 4.1), "Avg Hourly Earnings m/m": (0.4, 0.3),
                       "Avg Hourly Earnings y/y": (3.9,), "Participation Rate": (62.7, None, 62.6), "Avg Weekly Hours": (34.3,)},
            "cooler": {"Non Farm Payrolls": (40, 150), "Unemployment Rate": (4.3, 4.1), "Avg Hourly Earnings m/m": (0.2, 0.3)},
            "in_line": {"Non Farm Payrolls": (160, 150), "Unemployment Rate": (4.1, 4.1), "Avg Hourly Earnings m/m": (0.3, 0.3)},
            "mixed": {"Non Farm Payrolls": (225, 170), "Unemployment Rate": (4.2, 4.1), "Avg Hourly Earnings m/m": (0.3, 0.3)},
            "missing_secondary": {"Non Farm Payrolls": (225, 170), "Unemployment Rate": (4.1, 4.1)},
            "missing_primary": {"Non Farm Payrolls": (225,), "Unemployment Rate": (4.1,)},
        },
    }


EXPECT = {
    "cpi": {"hotter": "Hotter than expected", "cooler": "Cooler than expected", "in_line": "In line with expectations",
            "mixed": "Mixed", "missing_secondary": "Hotter than expected", "missing_primary": "Released, no forecast to compare"},
    "ppi": {"hotter": "Hotter than expected", "cooler": "Cooler than expected", "in_line": "In line with expectations",
            "mixed": "Mixed", "missing_secondary": "Hotter than expected", "missing_primary": "Released, no forecast to compare"},
    "pce": {"hotter": "Hotter than expected", "cooler": "Cooler than expected", "in_line": "In line with expectations",
            "mixed": "Hotter than expected", "missing_secondary": "Hotter than expected",
            "missing_primary": "Released, no forecast to compare"},
    "jobs": {"hotter": "Stronger than expected", "cooler": "Weaker than expected", "in_line": "In line with expectations",
             "mixed": "Mixed", "missing_secondary": "Slightly stronger than expected",
             "missing_primary": "Released, no forecast to compare"},
}
CASES = [(k, s) for k, cases in _scenarios().items() for s in cases]


@pytest.mark.parametrize("key,scenario", CASES)
def test_every_release_in_every_scenario(key, scenario):
    rel = release(key, _scenarios()[key][scenario])
    a, v = alert(rel, today="2026-11-13")
    assert v.label == EXPECT[key][scenario]
    assert a.content.endswith(f"{SPEC[key].name}: {v.label}")
    take = takeaway_of(a)
    assert 1 <= len(re.findall(r"[.!?](?:\s|$)", take)) <= 3, take
    assert all(len(ln) <= PR.MAX_DATA_LINE for ln in _data_lines(a)), _data_lines(a)
    assert not _voice_clean(a), _voice_clean(a)
    assert "None" not in "\n".join(a.lines)


def test_in_line_core_with_a_hot_headline_says_so():
    a, _ = alert(release("cpi", _scenarios()["cpi"]["in_line"]))
    assert takeaway_of(a).startswith("Core inflation matched expectations, while headline came in higher.")
    assert takeaway_of(a).endswith("The report gives the Fed no clear new signal.")


def test_in_line_core_never_claims_a_headline_forecast_that_does_not_exist():
    a, _ = alert(release("pce", _scenarios()["pce"]["in_line"]))
    assert takeaway_of(a).startswith("Core inflation matched expectations. ")


def test_no_forecast_states_the_figure_without_a_fed_read():
    a, _ = alert(release("cpi", _scenarios()["cpi"]["missing_primary"]))
    assert takeaway_of(a) == "Core inflation rose 0.4% on the month."
    a, _ = alert(release("jobs", _scenarios()["jobs"]["missing_primary"]))
    assert takeaway_of(a) == "Payrolls rose by 225K and unemployment was 4.1%."


def test_ppi_points_at_the_next_pce_date():
    a, _ = alert(release("ppi", _scenarios()["ppi"]["hotter"]), today="2026-11-13")
    assert "PPI matters mostly for what it implies for core PCE, out Wed Nov 25." in takeaway_of(a)
    assert "PPI ex food, energy, trade +0.3% on the month" in a.lines


def test_a_large_ppi_revision_replaces_the_pce_pointer():
    rel = release("ppi", _scenarios()["ppi"]["hotter"])
    rel.prior_revisions = [{"label": "Core PPI m/m", "period": "2026-08", "now": 0.4, "was": 0.2}]
    a, _ = alert(rel, today="2026-11-13")
    assert "August was revised to +0.4% from +0.2%." in takeaway_of(a)
    assert "core PCE, out" not in takeaway_of(a)
    assert "August core revised to +0.4% from +0.2%" in a.lines


def test_a_level_without_a_forecast_is_set_against_the_month_before():
    rel = release("pce", {"Core PCE m/m": (0.3, 0.3), "Core PCE y/y": (3.1, None, 3.1),
                          "PCE m/m": (0.5,), "PCE y/y": (3.6, None, 3.4)}, three_m=2.9)
    a, _ = alert(rel)
    assert a.lines[:5] == [
        "Core PCE +0.3% on the month vs +0.3% expected",
        "Core PCE 3.1% over the year, unchanged",
        "Headline PCE +0.5% on the month",
        "Headline PCE 3.6% over the year, up from 3.4%",
        "Core PCE, last 3 months annualized: 2.9%",
    ]


def test_pce_secondary_lines_and_spending_sentence():
    a, _ = alert(release("pce", _scenarios()["pce"]["hotter"]))
    assert a.lines[a.lines.index("") + 1:a.lines.index("", a.lines.index("") + 1)] == [
        "Real consumer spending +0.6% on the month", "Personal income +0.3% on the month vs +0.4% expected", "Saving rate 4.1%, down from 4.4%"]
    # the 0.4% headline month takes the second sentence on a directional day
    assert takeaway_of(a).split(". ")[1] == "Headline inflation rose 0.4% on the month"
    rel = release("pce", {**_scenarios()["pce"]["hotter"], "PCE m/m": (0.2,)})
    assert ("Real consumer spending rose 0.6%, and the saving rate fell to 4.1% from 4.4%."
            in takeaway_of(alert(rel)[0]))


def test_golden_oct29_pce():
    """The first live post under the new format, with the 10-29 review's
    lines and takeaway: headline, spending against income, and no 'no
    clear new signal'."""
    rel = release("pce", {"Core PCE m/m": (0.3, 0.3), "Core PCE y/y": (3.1, None, 3.0),
                          "PCE m/m": (0.5,), "PCE y/y": (3.6, None, 3.4),
                          "Real Consumer Spending m/m": (0.0,), "Personal Spending m/m": (0.5, 0.6),
                          "Personal Income m/m": (0.2, 0.3), "Saving Rate": (3.8, None, 4.0)},
                  three_m=2.9, unrounded={"Core PCE m/m": 0.3165})
    a, v = PW.compose_alert(PW.PCE, rel, "2026-10-29", "08:30")
    assert a.content == "Sep PCE: In line with expectations"
    assert a.lines == [
        "Core PCE +0.3% on the month vs +0.3% expected",
        "Core PCE 3.1% over the year, up from 3.0%",
        "Headline PCE +0.5% on the month",
        "Headline PCE 3.6% over the year, up from 3.4%",
        "Core PCE, last 3 months annualized: 2.9%",
        "",
        "Real consumer spending 0.0% on the month",
        "Personal spending +0.5% on the month vs +0.6% expected",
        "Personal income +0.2% on the month vs +0.3% expected",
        "Saving rate 3.8%, down from 4.0%",
        "",
        "Takeaway: Core inflation matched expectations. Headline inflation rose 0.5% on the month, "
        "and the yearly rate rose to 3.6% from 3.4%. Real consumer spending was flat, and the saving "
        "rate fell to 3.8% from 4.0% as spending outpaced income.",
    ]


@pytest.mark.parametrize("values,text", [
    # a quiet headline month leaves room for the 2% sentence
    ({"Core PCE m/m": (0.2, 0.2), "Core PCE y/y": (2.9,), "PCE m/m": (0.2,), "PCE y/y": (2.7, None, 2.6)},
     "Core inflation matched expectations. Core PCE is running at 2.9% a year, against the Fed's 2% goal."),
    # the yearly step alone triggers the headline sentence, and a fall reads as one
    ({"Core PCE m/m": (0.2, 0.2), "Core PCE y/y": (2.9,), "PCE m/m": (0.1,), "PCE y/y": (2.4, None, 2.7)},
     "Core inflation matched expectations. Headline inflation rose 0.1% on the month, and the yearly "
     "rate fell to 2.4% from 2.7%. Core PCE is running at 2.9% a year, against the Fed's 2% goal."),
    # a negative month always does
    ({"Core PCE m/m": (0.2, 0.2), "PCE m/m": (-0.1,), "PCE y/y": (2.6, None, 2.6)},
     "Core inflation matched expectations. Headline inflation fell 0.1% on the month, and the yearly "
     "rate held at 2.6%. The report gives the Fed no clear new signal."),
])
def test_pce_headline_and_goal_sentences(values, text):
    assert takeaway_of(alert(release("pce", values))[0]) == text


def test_saving_reason_only_when_the_growth_rates_agree():
    base = {"Core PCE m/m": (0.2, 0.2), "Real Consumer Spending m/m": (0.1,)}
    rose = takeaway_of(alert(release("pce", {**base, "Personal Spending m/m": (0.2, 0.3),
                                              "Personal Income m/m": (0.5,), "Saving Rate": (4.3, None, 4.0)}))[0])
    assert "the saving rate rose to 4.3% from 4.0% as income outpaced spending." in rose
    odd = takeaway_of(alert(release("pce", {**base, "Personal Spending m/m": (0.5, 0.3),
                                             "Personal Income m/m": (0.2,), "Saving Rate": (4.3, None, 4.0)}))[0])
    assert "the saving rate rose to 4.3% from 4.0%." in odd and "outpaced" not in odd


def test_jobs_revisions_cancelling_a_beat_are_named():
    rel = release("jobs", {"Non Farm Payrolls": (230, 170), "Unemployment Rate": (4.1, 4.1),
                           "Avg Hourly Earnings m/m": (0.4, 0.3)})
    rel.payroll_revisions = {"months": [{"period": "2026-07", "now": 100, "was": 150},
                                        {"period": "2026-08", "now": 120, "was": 160}], "net": -90}
    a, v = alert(rel)
    assert v.label == "Slightly stronger than expected"
    assert takeaway_of(a).startswith(
        "Payroll growth beat expectations, but downward revisions to the prior two months cancel it out. "
        "Pay growth was faster than expected.")


def test_incomplete_data_is_titled_and_says_so():
    rel = release("cpi", {"Core CPI m/m": (0.3, 0.3)}, incomplete=True)
    a, v = alert(rel)
    assert a.content == "Sep CPI: Incomplete data"
    assert a.lines[-1] == "Takeaway: The initial release is incomplete."


def test_unrounded_jobless_rate_from_the_counts():
    obs = {"CES0000000001": [("2026-09", 159044.0), ("2026-08", 159015.0)],
           "LNS14000000": [("2026-09", 4.2)], "CES0500000003": [("2026-09", 36.5), ("2026-08", 36.46)],
           "LNS13000000": [("2026-09", 7183.0)], "LNS11000000": [("2026-09", 170520.0)]}
    rel = PD.data_release(PW.JOBS, obs, "2026-09", [{"event": "Unemployment Rate", "estimate": 4.1}])
    a, _ = alert(rel)
    assert "Unemployment 4.2% vs 4.1% expected" in a.lines
    assert not any("Unemployed" in ln or "Labor Force" in ln for ln in a.lines), "inputs never show"


# ------------------------------------------------------ FOMC parsing

def test_fractions_and_move_sizes():
    assert PW._fraction("1/4") == 0.25 and PW._fraction("3-3/4") == 3.75 and PW._fraction("4") == 4.0
    hike = "The Committee decided to raise the target range for the federal funds rate by 1/4 percentage point to 4 to 4-1/4 percent."
    p = PW.parse_fomc_statement(hike)
    assert (p["action"], p["size"], p["high"]) == ("raise", 0.25, 4.25)


def test_dissents_parse_names_and_the_move_they_wanted():
    july = PW.parse_fomc_statement(Path("tests/fixtures/fomc_statement_2026-07-29.html").read_text(encoding="utf-8"))
    assert PW.parse_dissents(july["text"]) == [{"names": ["Hammack", "Kashkari", "Logan"], "move": "hike", "size": 0.25}]
    two = ("Voting against the action were Stephen I. Miran, who preferred to lower the target range for the "
           "federal funds rate by 1/2 percentage point at this meeting, and Jeffrey R. Schmid, who preferred no "
           "change to the target range at this meeting.")
    groups = PW.parse_dissents(two)
    assert groups == [{"names": ["Miran"], "move": "cut", "size": 0.5}, {"names": ["Schmid"], "move": "hold", "size": None}]
    # a quarter-point cut: Miran wanted lower, Schmid higher
    assert PW.dissent_net(groups, "cut", 0.25) == 0 and PW.dissent_net(groups, "hold") == -1
    assert PW.dissent_net(groups[:1], "cut", 0.25) == -1 and PW.dissent_net(groups[1:], "cut", 0.25) == 1
    assert PW.parse_dissents("The Committee decided to maintain the target range.") == []


def test_previous_dissents_from_each_ledger_shape():
    assert PD.previous_dissent_net(LEDGER["2026-09-16"]["fomc"]) == 0, "a 12-0 vote in the posted line"
    assert PD.previous_dissent_net(LEDGER["2026-10-28"]["fomc"]) == 2, "parsed from the stored statement"
    assert PD.previous_dissent_net({"dissent_net": -1}) == -1
    assert PD.previous_dissent_net({"lines": ["x"]}) is None
    assert PD.ledger_action(LEDGER["2026-10-28"]["fomc"]) == "hold"
    assert PD.ledger_action(LEDGER["2026-09-16"]["fomc"]) == "hike"


def test_html_comments_never_reach_the_stored_statement():
    html = ("<!-- nav <div> --><p>For release at 2:00 p.m. EDT Share</p><!-- a <b> -->"
            "<p>The Committee decided to maintain the target range for the federal funds rate at 3-3/4 to 4 "
            "percent.</p><p>For media inquiries</p>")
    text = PW.parse_fomc_statement(html)["text"]
    assert text.startswith("The Committee decided") and "-->" not in text


def test_statement_diff_pairs_rewrites_and_skips_the_decision():
    prev = ("The Committee decided to maintain the target range for the federal funds rate at 4 percent. "
            "Inflation remains elevated. Job gains have been solid.")
    cur = ("The Committee decided to raise the target range for the federal funds rate to 4-1/4 percent. "
           "Inflation has eased somewhat. Job gains have been solid. The Committee will monitor carefully.")
    assert PW.statement_diff(prev, cur) == [("Inflation remains elevated.", "Inflation has eased somewhat."),
                                            (None, "The Committee will monitor carefully.")]
    assert PW.statement_diff("", cur) == [] and PW.statement_diff(cur, cur) == []


# ----------------------------------------------------------- the post

def test_the_message_text_is_the_verdict_and_pings_everyone():
    sent = []

    class _Chan:
        async def send(self, content=None, embed=None, **kw):
            sent.append((content, embed, kw))
            return object()

    class _Bot:
        def get_channel(self, cid):
            return _Chan()

    with patch("config.settings.print_alert_channel_id", "123"):
        ok = asyncio.run(PW._post(_Bot(), "Sep CPI: Hotter than expected", ["Core CPI +0.4% on the month"], "f"))
    content, embed, kw = sent[0]
    assert ok and content == "@everyone Sep CPI: Hotter than expected"
    assert embed.title is None and embed.description == "Core CPI +0.4% on the month"
    assert embed.color.value == 0x228B22 and kw["allowed_mentions"].everyone is True


def test_a_quiet_post_carries_no_ping():
    sent = []

    class _Chan:
        async def send(self, content=None, embed=None, **kw):
            sent.append((content, kw))
            return object()

    class _Bot:
        def get_channel(self, cid):
            return _Chan()

    with patch("config.settings.print_alert_channel_id", "123"):
        ok = asyncio.run(PW._post(_Bot(), "Dec FOMC: Hawkish hike", ["Decision: Hike"], "f", ping=False))
    content, kw = sent[0]
    assert ok and content == "Dec FOMC: Hawkish hike"
    assert kw["allowed_mentions"].everyone is False


def test_only_a_catch_up_run_long_after_the_release_is_quiet():
    from datetime import datetime, timedelta
    now = datetime.now(PW._ET)
    late, fresh = now - timedelta(minutes=16), now - timedelta(minutes=14)
    assert PW.quiet_post(late, catchup=True) is True
    assert PW.quiet_post(fresh, catchup=True) is False
    # the armed watch pings however late the agency is (BEA is given 30 minutes)
    assert PW.quiet_post(now - timedelta(minutes=29), catchup=False) is False


def test_fast_polling_for_the_first_two_minutes():
    from datetime import datetime, timedelta
    at = datetime.now(PW._ET)
    with patch("config.settings.bls_api_key", "k"):
        assert PW._poll_s(at) == PW.POLL_S_FAST
        assert PW._poll_s(at - timedelta(seconds=PW.FAST_WINDOW_S + 1)) == PW.POLL_S_WITH_KEY
    with patch("config.settings.bls_api_key", ""):
        assert PW._poll_s(at) == PW.POLL_S_NO_KEY


# ------------------------------------------------------- rate projections

from report import fed_projections as FP


def _proj_fixture(ymd):
    return FP.parse_projection_table(
        Path(f"tests/fixtures/print_alerts/fomcprojtabl{ymd}.htm").read_text(encoding="utf-8"))


def test_projection_table_parses_the_real_pages():
    """Three real Fed pages: the cell ids differ (xt1b2 against xb2) and
    June's table has no 2029 column."""
    assert _proj_fixture("20260916") == {
        "label": "September 2026", "columns": ["2026", "2027", "2028", "2029", "Longer run"],
        "median": {"2026": 4.1, "2027": 4.1, "2028": 3.9, "2029": 3.6, "Longer run": 3.2},
        "prev_label": "June", "prev_median": {"2026": 3.8, "2027": 3.6, "2028": 3.4, "Longer run": 3.1}}
    june = _proj_fixture("20260617")
    assert (june["label"], june["prev_label"]) == ("June 2026", "March")
    assert june["median"] == {"2026": 3.8, "2027": 3.6, "2028": 3.4, "Longer run": 3.1}
    assert june["prev_median"] == {"2026": 3.4, "2027": 3.1, "2028": 3.1, "Longer run": 3.1}
    dec = _proj_fixture("20251210")
    assert (dec["label"], dec["prev_label"]) == ("December 2025", "September")
    assert dec["median"]["2026"] == dec["prev_median"]["2026"] == 3.4


def test_projection_table_rejects_other_pages():
    assert FP.parse_projection_table("<html><h4>Table 2. Something else</h4><table></table></html>") is None
    assert FP.parse_projection_table("") is None


@pytest.mark.parametrize("now,was,signal", [(4.1, 3.6, 1), (3.1, 3.4, -1), (3.4, 3.4, 0), (3.4, None, None)])
def test_projection_signal_compares_next_year(now, was, signal):
    proj = {"median": {"2027": now}, "prev_median": {} if was is None else {"2027": was}, "prev_label": "Sep"}
    assert FP.projection_signal(proj, "2026-12-09") == signal
    assert FP.projection_signal(None, "2026-12-09") is None


def test_fetch_projections_handles_404_and_another_meetings_table():
    import urllib.error
    err = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
    with patch("report.print_watch._http_text", side_effect=err):
        assert FP.fetch_projections("2026-12-09") is None
    page = Path("tests/fixtures/print_alerts/fomcprojtabl20260916.htm").read_text(encoding="utf-8")
    with patch("report.print_watch._http_text", return_value=page) as get:
        # September's table served on the December date is not December's
        assert FP.fetch_projections("2026-12-09") is None
        got = FP.fetch_projections("2026-09-16")
        assert got["label"] == "September 2026"
        assert get.call_args[0][0] == "https://www.federalreserve.gov/monetarypolicy/fomcprojtabl20260916.htm"


def test_projection_meetings_are_the_quarter_end_months():
    assert [m for m in range(1, 13) if FP.is_projection_meeting(f"2026-{m:02d}-15")] == [3, 6, 9, 12]


def test_golden_sep16_fomc_hike_with_projections(ledger_dir):
    """The Sep 16 hike with that day's real projection table: officials
    moved the 2027 median up half a point, so the expected hike reads
    hawkish."""
    parsed = {"action": "raise", "low": 3.75, "high": 4.0, "size": 0.25, "vote": "12-0", "text": ""}
    rel = PD.fomc_release(parsed, [{"event": "FOMC Interest Rate Decision", "estimate": 4.0}], None,
                          "2026-09-16", _proj_fixture("20260916"))
    a, v = PW.compose_alert(PW.FOMC, rel, "2026-09-16", "14:00")
    assert v.signals["projections"] == 1
    assert a.content == "Sep FOMC: Hawkish hike"
    assert a.lines == [
        "Decision: Hike, as expected",
        "Target range: 3.75% to 4.00%",
        "Vote: 12-0",
        "",
        "Median rate projections vs June:",
        "End of 2026: 4.1%, was 3.8%",
        "End of 2027: 4.1%, was 3.6%",
        "Longer run: 3.2%, was 3.1%",
        "",
        "Takeaway: The Fed raised rates by a quarter point to 3.75% to 4.00%, as expected. "
        "Officials now see rates at 4.1% at the end of 2027, up from 3.6% in June. "
        "Decisions like this tend to push Treasury yields up.",
    ]
    assert all(len(ln) <= PR.MAX_DATA_LINE for ln in a.lines if not ln.startswith("Takeaway"))
    assert not _voice_clean(a)


def test_unchanged_projections_say_so():
    """December 2025's table: next year's median unchanged from September."""
    rel = _fomc()
    rel.period = "2025-12"
    rel.fomc["projections"] = _proj_fixture("20251210")
    rel.fomc["projection_signal"] = FP.projection_signal(rel.fomc["projections"], "2025-12-10")
    v = PV.verdict_for(rel)
    assert v.label == "Hold as expected"
    take = PT.takeaway(rel, v, TIGHTENING, "2025-12-10")
    assert "Officials still see rates at 3.4% at the end of 2026, as in September." in take
    a = PR.render(PW.FOMC, rel, v, take, "14:00")
    assert "End of 2025: 3.6%, unchanged" in a.lines
    assert "Longer run: 3.0%, unchanged" in a.lines


def test_projections_take_sentence_two_from_the_statement_topics():
    rel = _fomc(projection=-1)
    rel.fomc["changes"] = [("Inflation has moved up.", "Inflation has eased.")]
    rel.fomc["projections"] = {"median": {"2027": 3.1}, "prev_median": {"2027": 3.4}, "prev_label": "September"}
    v = PV.verdict_for(rel)
    assert v.label == "Dovish hold"
    take = PT.takeaway(rel, v, TIGHTENING, "2026-10-28")
    assert "down from 3.4% in September" in take
    assert "statement changed" not in take
