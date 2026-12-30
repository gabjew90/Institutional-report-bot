"""scripts/ask_review.py: what the daily /ask review is handed, and the check
that it graded all of it (2026-12-30)."""
import json
from datetime import datetime

import pytest
import yaml

from scripts import ask_review as R

NOW = datetime(2026, 12, 31, 14, 40)


def _log(folder, day, *times):
    folder.mkdir(exist_ok=True)
    (folder / f"{day}.md").write_text(
        f"# /ask interactions — {day}\n\n" + "\n".join(f"## {day} {t} UTC\n\n**Q:** SECRET {t}\n\n---\n" for t in times),
        encoding="utf-8")


def _line(day, time, grade="good", kind="factual", **more):
    return {"date": day, "time": time, "kind": kind, "grade": grade, **more}


def _grade(n, grade="good", kind="factual", **more):
    return {"n": n, "kind": kind, "grade": grade, **more}


def _write(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


@pytest.fixture
def dirs(tmp_path):
    qc = tmp_path / "ask-qc"
    qc.mkdir()
    return tmp_path / "ask-logs", qc, tmp_path / "review-inputs"


def test_two_days_since_the_last_review_are_handed_over_whole(dirs, capsys):
    logs, qc, out = dirs
    _log(logs, "2026-12-29", "09:00:00", "22:00:01")
    _log(logs, "2026-12-30", "10:00:00")
    _log(logs, "2026-12-31", "14:00:00")
    (qc / "last-reviewed.txt").write_text("2026-12-29 09:00:00\n")
    assert R.collect(logs, qc, out, now=NOW) == 3
    text = (out / "ask-log.md").read_text()
    assert text.startswith("## #1 · 2026-12-29 22:00:01 UTC\n") and "## #3 · 2026-12-31 14:00:00 UTC\n" in text
    assert "SECRET 22:00:01" in text and "SECRET 14:00:00" in text and "SECRET 09:00:00" not in text
    assert "SECRET" not in capsys.readouterr().out


def test_first_run_reads_yesterday_and_today_and_a_long_gap_is_capped_and_said(dirs, capsys):
    logs, qc, out = dirs
    for d in ("2026-12-20", "2026-12-28", "2026-12-30", "2026-12-31"):
        _log(logs, d, "12:00:00")
    assert R.collect(logs, qc, out, now=NOW) == 2
    (qc / "last-reviewed.txt").write_text("2026-12-19 00:00:00")
    assert R.collect(logs, qc, out, now=NOW) == 3
    said = capsys.readouterr()
    assert "::warning::" in said.err and "::warning::" not in said.out      # stdout is the step's output file


def test_a_day_with_no_answers_is_a_zero_and_moves_nothing(dirs):
    logs, qc, out = dirs
    logs.mkdir()
    assert R.collect(logs, qc, out, now=NOW) == 0
    assert R.check(qc, out) == 0 and not (qc / "last-reviewed.txt").exists()


def test_an_ungraded_answer_fails_the_run_and_is_read_again(dirs, capsys):
    logs, qc, out = dirs
    _log(logs, "2026-12-31", "01:00:00", "02:00:00")
    R.collect(logs, qc, out, now=NOW)
    _write(out / "grades.jsonl", [_grade(1), {"n": 2}, _grade(7), {**_grade(2), "n": "2"}])
    assert R.check(qc, out) == 1
    assert "1 of 2" in capsys.readouterr().out and not (qc / "last-reviewed.txt").exists()
    # the next run grades both, and each answer keeps one line
    assert R.collect(logs, qc, out, now=NOW) == 2
    _write(out / "grades.jsonl", [_grade(1, "poor"), _grade(2, "infra")])
    assert R.check(qc, out) == 0            # an outage is covered, whatever its answer said
    assert [(r["date"], r["time"], r["grade"]) for r in R.read_jsonl(qc / "ledger.jsonl")] == [
        ("2026-12-31", "01:00:00", "poor"), ("2026-12-31", "02:00:00", "infra")]
    assert "factual 0/0/1, banter 0/0/0, outage 1" in R.summary(qc, NOW)
    assert (qc / "last-reviewed.txt").read_text() == "2026-12-31 02:00:00\n"
    assert R.collect(logs, qc, out, now=NOW) == 0


def test_two_answers_in_one_second_are_two_answers(dirs):
    logs, qc, out = dirs
    _log(logs, "2026-12-31", "01:00:00", "01:00:00")
    R.collect(logs, qc, out, now=NOW)
    _write(out / "grades.jsonl", [_grade(1, "poor")])
    assert R.check(qc, out) == 1
    _write(out / "grades.jsonl", [_grade(1, "poor"), _grade(2)])
    assert R.check(qc, out) == 0
    assert [r["grade"] for r in R.read_jsonl(qc / "ledger.jsonl")] == ["poor", "good"]


def test_grading_a_day_again_needs_new_grades_and_loses_nothing_on_record(dirs):
    logs, qc, out = dirs
    _log(logs, "2026-12-29", "09:00:00", "10:00:00")
    (qc / "last-reviewed.txt").write_text("2026-12-31 02:00:00\n")
    pulse = json.dumps({"surface": "pulse", "date": "2026-12-29", "time": "", "cause": "wrong base"})
    broken = '{"date": "2026-12-28", "cause": "an "unescaped" quote"}'
    old = [json.dumps(_line("2026-12-29", "09:00:00", "poor", cause="x", status="false alarm")),
           json.dumps(_line("2026-12-29", "10:00:00", "poor", cause="x", status="logged"))]
    (qc / "ledger.jsonl").write_text("\n".join([pulse, broken, *old]) + "\n")
    assert R.collect(logs, qc, out, date="2026-12-29", now=NOW) == 2
    assert R.check(qc, out) == 1            # the old lines do not count as this run's work
    _write(out / "grades.jsonl", [_grade(1, "poor", cause="x", status="open"), _grade(2, "poor", cause="y", status="open")])
    assert R.check(qc, out) == 0
    lines = (qc / "ledger.jsonl").read_text().splitlines()
    assert lines[:2] == [pulse, broken] and len(lines) == 4
    # a decision outlives a second reading of the same cause, not of another one
    assert [json.loads(x)["status"] for x in lines[2:]] == ["false alarm", "open"]
    assert (qc / "last-reviewed.txt").read_text() == "2026-12-31 02:00:00\n"


def test_a_malformed_line_never_stops_the_summary(dirs):
    _, qc, out = dirs
    out.mkdir()
    _write(qc / "ledger.jsonl", [{"time": "01:00:00", "kind": "banter", "grade": "good"},
                                 _line("2026-12-30", "01:00:00", "poor", cause=["a", "b"], mechanism=None)])
    _write(out / "pulse-errors.jsonl", [{"date": "2026-12-30", "cause": "wrong base", "severity": "material", "mechanism": "wrong-base"}])
    assert R.main(["summary", str(qc), str(out)]) == 0
    text = (qc / "summary.md").read_text()
    assert "- 1x wrong base [wrong-base; material]" in text and "['a', 'b']" in text
    assert R.read_jsonl(qc / "ledger.jsonl")[-1]["surface"] == "pulse"
    # the review of the same pulse run again does not reopen what was dismissed
    _write(qc / "ledger.jsonl", [{**r, "status": "false alarm"} for r in R.read_jsonl(qc / "ledger.jsonl")])
    assert R.main(["summary", str(qc), str(out)]) == 0
    assert "wrong base" not in (qc / "summary.md").read_text()


def _banter(day, n, score, **more):
    return [_line(day, f"10:{i:02d}:00", kind="banter", room=score, humor=score, natural=score, **more) for i in range(n)]


def test_banter_that_got_duller_after_a_change_is_named():
    changes = [{"date": "2026-12-10", "change": "old"}, {"date": "2026-12-20", "change": "new check"}]
    before = _banter("2026-12-05", 6, 4) + _banter("2026-12-15", 6, 4)
    [line] = R.tone_lines(before + _banter("2026-12-21", 12, 4), changes)
    assert "new check (2026-12-20): banter 4.0 before (12 answers), 4.0 since (12)" in line and "**" not in line
    lines = R.tone_lines(before + _banter("2026-12-21", 9, 3) + _banter("2026-12-22", 3, 3, regression="robotic"), changes)
    assert "**DULLER**" in lines[0] and "`robotic`: 0 of 12 before, 3 of 12 since **MORE OFTEN**" in lines[1]


def test_too_little_banter_after_the_newest_change_compares_nothing_false():
    assert "Not enough banter" in R.tone_lines(_banter("2026-12-21", 4, 1), [{"date": "2026-12-20"}, {"date": "bad"}, {}])[0]
    assert "too few before it" in R.tone_lines(_banter("2026-12-21", 12, 1), [{"date": "2026-12-20", "change": "x"}])[0]


def test_the_summary_counts_causes_once_a_time_and_leaves_out_false_alarms(dirs):
    _, qc, _ = dirs
    poor = dict(grade="poor", mechanism="retrieval", severity="material", cause="news search too short")
    pulse = {"surface": "pulse", "date": "2026-12-30", "time": "", "mechanism": "wrong-base", "severity": "minor", "cause": "wrong base"}
    _write(qc / "ledger.jsonl", [_line("2026-12-17", "15:52:00", **poor), _line("2026-12-29", "14:55:00", after_fix=True, **poor),
                                 _line("2026-11-01", "14:55:00", **poor), pulse, pulse,
                                 _line("2026-12-30", "01:00:00", **{**poor, "cause": "not so", "status": "false alarm"})])
    text = R.summary(qc, NOW)
    assert "- 2x news search too short [retrieval; material] **AFTER ITS FIX**: 2026-12-17 15:52, 2026-12-29 14:55" in text
    assert "- 1x wrong base [wrong-base; minor]" in text and "not so" not in text
    assert "- 2026-12-29: factual 0/0/1, banter 0/0/0" in text
    assert "no complete run yet" in text


def test_the_workflow_grades_the_answers_when_the_pulse_is_late_and_lets_code_decide_coverage():
    doc = yaml.safe_load(open(".github/workflows/ask-qc.yml", encoding="utf-8"))
    steps = {s.get("name"): s for s in doc["jobs"]["grade"]["steps"]}
    names = list(steps)
    assert names.index("Wait for today's pulse artifacts") < names.index("Collect the answers to grade") \
        < names.index("Grade the answers") < names.index("Grade today's pulse") \
        < names.index("Summary for the morning check") < names.index("Commit the grades")
    for name in ("Collect the answers to grade", "Grade the answers", "Summary for the morning check"):
        assert "!cancelled()" in steps[name]["if"]
    assert "steps.auth.outcome == 'success'" in steps["Collect the answers to grade"]["if"]
    run = steps["Grade the answers"]["run"]
    assert run.index("test -s review-inputs/ask-report.md") < run.index("ask_review.py check")   # check moves the marker
    assert "rebase --abort" in steps["Commit the grades"]["run"]


def test_the_reviewer_is_told_both_rubrics_and_what_is_never_a_fault():
    text = open("docs/superpowers/routines/ask-qc-headless.md", encoding="utf-8").read()
    rows = [[c.strip() for c in ln.strip("|").split("|")] for ln in text.splitlines() if ln.startswith("|") and "%" in ln]
    factual, banter = ([int(r[i].rstrip("%")) for r in rows if r[i].endswith("%")] for i in (1, 2))
    assert sum(factual) == 100 and sum(banter) == 100
    assert "**Never a fault:**" in text and "**Critical, and only these three:**" in text
    for kind in ("refusal", "missed-joke", "literal", "lore", "generic", "stock-dump", "robotic"):
        assert f"- `{kind}`:" in text
