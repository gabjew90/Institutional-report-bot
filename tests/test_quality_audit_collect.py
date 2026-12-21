"""scripts/quality_audit_collect.py parses the ask-log format bot.py writes."""
import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "quality_audit_collect",
    Path(__file__).resolve().parents[1] / "scripts" / "quality_audit_collect.py")
qac = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(qac)

ENTRY = """
**Asker:** Ligma (`jynx_dsl`) in #💬-stonks-yapping-💬

**Route:** `LOCAL/BANTER` · ungrounded · 12.93s · guards: rank-evidence

**Q:** [MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]
"hard to crown anyone"

[Ligma's message to you]
Gimmie top 5, who has the crown

**A:**

→ **#1, BK** (bankerkyle), 230 race-edged lines

Data: room chat tags

**Tools called:**

| tool | args | status | result chars |
|---|---|---|---|
| lookup_user_profile | metric=racism | ok | 1635 |

<details>
<summary>📋 Full prompt</summary>

```text
WHO'S TALKING (background on people active in this conversation):
- **Ligma** (jynx_dsl, <@689991230477697103>; also called: mai) — _racism-rank #6/30_:
**Ligma (jynx_dsl) — 1255 msgs**
[YOU said earlier to this asker, re: 'who's the most gay in chat?']: hard to crown anyone
```
</details>
"""


def test_parses_a_real_shaped_entry():
    e = qac._parse_entry("2026-10-01 19:40:50", ENTRY)
    assert e["asker_username"] == "jynx_dsl"
    assert e["channel"] == "💬-stonks-yapping-💬"
    assert e["route"].startswith("`LOCAL/BANTER`")
    assert e["question"].endswith("Gimmie top 5, who has the crown")
    assert "230 race-edged lines" in e["answer"]
    assert "lookup_user_profile | metric=racism" in e["answer"]
    assert len(e["whos_talking"]) == 1 and "jynx_dsl" in e["whos_talking"][0]
    assert e["you_said_earlier"][0].startswith("[YOU said earlier")


def test_entry_headers_split_a_day_file():
    text = "# log\n\n## 2026-10-01 14:00:45 UTC\n" + ENTRY + "\n---\n\n## 2026-10-01 20:44:11 UTC\n" + ENTRY
    marks = list(qac._ENTRY_RE.finditer(text))
    assert [m.group(1) for m in marks] == ["2026-10-01 14:00:45", "2026-10-01 20:44:11"]


def test_timestamp_formats():
    t = qac._utc("2026-10-01 19:40:50 UTC")
    assert qac._iso(t) == "2026-10-01T19:40:50"
    assert qac._sp(t) == "2026-10-01 19:40:50"
    assert qac._utc("2026-10-01T19:00:02Z") == qac._utc("2026-10-01 19:00:02")


def test_the_monthly_sample_is_random_answers_with_a_figure_and_repeats():
    from scripts import quality_audit_collect as Q
    asks = [{"ts": f"2026-12-01 10:{i:02d}:00", "answer": f"up {i}%" if i % 2 else "no figure here"} for i in range(60)]
    one = Q.sample(asks, 10, "2026-12-01")
    assert len(one) == 10 and one == Q.sample(asks, 10, "2026-12-01") and one == sorted(one, key=lambda a: a["ts"])
    assert all(any(c.isdigit() for c in a["answer"]) for a in one)
    assert Q.sample(asks, 10, "2026-12-02") != one and len(Q.sample(asks, 99, "x")) == 30


def test_an_answer_carries_its_trace_line_and_an_unreadable_queue_says_so(monkeypatch):
    from github_bridge import client
    from scripts import quality_audit_collect as Q
    e = Q._parse_entry("2026-12-01 10:00:00", "**Asker:** A (`a`) in #x\n\n**Route:** `r`\n\n"
                       "**Trace:** id 1 · figures 2 of 3 sourced\n\n**Q:** q\n\n**A:**\n\n→ 5%\n")
    assert e["trace"] == "id 1 · figures 2 of 3 sourced"
    monkeypatch.setattr(client, "get_file_text", lambda p: (_ for _ in ()).throw(RuntimeError("no token")))
    assert "not read" in Q.collect_grader()


def test_the_monthly_sample_has_three_groups_reported_apart():
    """Owner, 2026-12-21: 15 answers with a figure, 10 without, 5 at risk."""
    from scripts import quality_audit_collect as Q
    asks = []
    for i in range(40):
        asks.append({"ts": f"2026-12-01 10:{i:02d}:00", "route": "", "trace": "",
                     "answer": f"→ **AMC** at **$3.{i:02d}**, down **11.6%**\n\nData: Yahoo"})
        asks.append({"ts": f"2026-12-01 11:{i:02d}:00", "route": "", "trace": "",
                     "answer": "→ Seven trading days after the cap ended on December 9.\n\nData: Google search"})
    asks.append({"ts": "2026-12-01 12:00:00", "route": "retry: in-voice:grounded · 13.5s", "trace": "",
                 "answer": "→ A short report hit the wire today."})
    asks.append({"ts": "2026-12-01 12:01:00", "route": "", "trace": "figures 1 of 2 sourced · denials 0 of 0 sourced",
                 "answer": "→ Up 4%."})
    asks.append({"ts": "2026-12-01 12:02:00", "route": "", "trace": "", "room_read": {"verdict": "wrong"},
                 "answer": "→ No news today."})
    one = Q.monthly_sample(asks, "2026-12-01")
    groups = [a["sample_group"] for a in one]
    assert groups.count("numeric") == 15 and groups.count("non-numeric") == 10
    assert groups.count("risk") <= 3       # only three answers at risk: no top-up
    assert len({a["ts"] for a in one}) == len(one)
    assert all(Q.has_figure(a["answer"]) for a in one if a["sample_group"] == "numeric")
    assert not any(Q.has_figure(a["answer"]) for a in one if a["sample_group"] == "non-numeric")
    assert one == Q.monthly_sample(asks, "2026-12-01")


def test_a_date_and_the_footer_are_not_figures():
    from scripts import quality_audit_collect as Q
    assert not Q.has_figure("→ The cap ended on December 9, 2026.\n\nData: Google search · 2 sources")
    assert Q.has_figure("→ Bought **$19 billion** of stock.")


def test_the_random_groups_are_drawn_before_the_risk_group():
    """Owner, 2026-12-21: drawing the risk group first took answers at risk out
    of the random groups. With every answer at risk, the random groups must
    still be full, and the risk group takes only what is left."""
    from scripts import quality_audit_collect as Q
    asks = [{"ts": f"2026-12-01 10:{i:02d}:00", "route": "retry: in-voice:grounded", "trace": "",
             "answer": f"→ Up **{i}.5%** today."} for i in range(20)]
    asks += [{"ts": f"2026-12-01 11:{i:02d}:00", "route": "retry: in-voice:grounded", "trace": "",
              "answer": "→ No news was reported."} for i in range(12)]
    one = Q.monthly_sample(asks, "seed")
    groups = [a["sample_group"] for a in one]
    assert groups.count("numeric") == 15 and groups.count("non-numeric") == 10
    assert groups.count("risk") == 5 and len({a["ts"] for a in one}) == 30
    # five numeric answers and two non-numeric were left: the risk group comes from them
    left = {a["ts"] for a in asks} - {a["ts"] for a in one if a["sample_group"] != "risk"}
    assert {a["ts"] for a in one if a["sample_group"] == "risk"} <= left


def test_an_unread_answer_is_coverage_not_a_miss():
    from scripts import quality_audit_collect as Q
    base = {"route": "", "trace": "", "answer": "→ Up **4%**."}
    rows = [dict(base, ts="1", room_read=None),
            dict(base, ts="2", room_read={"verdict": "no_signal"}),
            dict(base, ts="3", room_read={"verdict": "landed"}),
            dict(base, ts="4", room_read={"verdict": "wrong"})]
    assert [Q.room_status(a) for a in rows] == ["not_evaluated", "no_reaction", "not_flagged", "flagged"]
    one = Q.monthly_sample(rows, "s", numeric=4, plain=0, risk=0)
    assert Q.sample_summary(one) == {"numeric": {"answers": 4, "not_evaluated": 1, "no_reaction": 1,
                                                 "not_flagged": 1, "flagged": 1}}
