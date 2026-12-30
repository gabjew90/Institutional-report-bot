"""What the daily /ask review reads, and whether it read all of it (2026-12-30).

The review used to be handed one day's log and to report its own coverage.
Here code hands it every answer since the last complete review and then checks
that each one has a line in the private ledger. Called by
.github/workflows/ask-qc.yml:

    python scripts/ask_review.py collect ASK_LOGS QC_DIR OUT_DIR [--date D] [--now T]
    python scripts/ask_review.py check   QC_DIR OUT_DIR
    python scripts/ask_review.py summary QC_DIR OUT_DIR

`collect` numbers the answers in OUT_DIR/ask-log.md and prints `answers=N` for
the workflow. The reviewer writes one line per number to OUT_DIR/grades.jsonl and
never touches the ledger. `check` puts those lines in it with the time from the
log. When an answer has none it fails and leaves the marker where it was, so the
next run reads the same answers again. `summary` adds the Pulse review's errors and
writes QC_DIR/summary.md for the morning health check: the grades, the causes of
the last 28 days and whether banter got duller after a shipped change.

The job's log is public: this prints counts and nothing a member said.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ENTRY = re.compile(r"^## (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC\s*$", re.M)
DAY = re.compile(r"\d{4}-\d{2}-\d{2}$")
FMT = "%Y-%m-%d %H:%M:%S"
MAX_DAYS = 7            # the most a run reads after an outage
HISTORY_DAYS = 28
KINDS, GRADES = ("factual", "banter"), ("good", "adequate", "poor")
TONE = ("room", "humor", "natural")
MIN_BANTER = 10         # on each side of a change, or no comparison


# ------------------------------------------------------------------ the input

def entries(folder: Path, first_day: str, last_day: str) -> list[tuple[str, str]]:
    """(time, text) of every logged answer of these UTC days, in order."""
    out = []
    for f in sorted(folder.glob("????-??-??.md")):
        if first_day <= f.stem <= last_day:
            text = f.read_text(encoding="utf-8")
            heads = list(ENTRY.finditer(text))
            ends = [h.start() for h in heads[1:]] + [len(text)]
            out += [(h[1], text[h.start():end]) for h, end in zip(heads, ends)]
    return sorted(out, key=lambda e: e[0])


def collect(logs: Path, qc: Path, out: Path, date: str = "", now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    marker = qc / "last-reviewed.txt"
    last = marker.read_text(encoding="utf-8").strip() if marker.exists() else ""
    oldest = (now - timedelta(days=MAX_DAYS)).strftime(FMT)
    if date:
        found = entries(logs, date, date)
    else:
        if not last:                                  # the first run: yesterday and today
            last = (now - timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")
        if last < oldest:
            print(f"::warning::the last complete review is over {MAX_DAYS} days old, older answers stay unread",
                  file=sys.stderr)       # stdout is the step's output file
            last = oldest
        found = [e for e in entries(logs, last[:10], now.strftime("%Y-%m-%d")) if e[0] > last]
    out.mkdir(parents=True, exist_ok=True)
    (out / "ask-log.md").write_text("\n".join(f"## #{n} · {t[3:]}" for n, (_, t) in enumerate(found, 1)),
                                    encoding="utf-8")
    (out / "ask-times.json").write_text(json.dumps({"date": date, "times": [t for t, _ in found]}), encoding="utf-8")
    return len(found)


# ----------------------------------------------------------------- the ledger

def read_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in (path.read_text(encoding="utf-8") if path.exists() else "").split("\n"):
        try:
            row = json.loads(line) if line.strip() else None
        except ValueError:
            row = None
        if isinstance(row, dict):
            rows.append(row)
    return rows


def is_ask(row: dict) -> bool:
    return (row.get("surface") or "ask") == "ask"


def complete(row: dict) -> bool:
    return row.get("kind") in KINDS and row.get("grade") in GRADES + ("infra",)


def _clean(row: dict, **ours) -> dict:
    """A reviewer's line as the ledger keeps it: text where the summary groups by it."""
    text = {k: str(row[k]) for k in ("cause", "mechanism", "severity", "regression") if row.get(k)}
    return {**ours, **{k: v for k, v in row.items() if k not in ours and k != "n" and v not in (None, "")}, **text}


def check(qc: Path, out: Path) -> int:
    """Put this run's grades (OUT_DIR/grades.jsonl, one line per entry number)
    in the ledger. Fails when an answer has none."""
    asked = json.loads((out / "ask-times.json").read_text(encoding="utf-8"))
    times = asked["times"]
    grades = {r["n"]: r for r in read_jsonl(out / "grades.jsonl")
              if complete(r) and isinstance(r.get("n"), int) and 1 <= r["n"] <= len(times)}
    new = {n: _clean(r, date=times[n - 1][:10], time=times[n - 1][11:]) for n, r in sorted(grades.items())}
    again = {(r["date"], r["time"]) for r in new.values()}

    path = qc / "ledger.jsonl"
    kept, marks = [], {}
    for line in (path.read_text(encoding="utf-8") if path.exists() else "").split("\n"):
        try:
            old = json.loads(line)
        except ValueError:
            old = None
        if isinstance(old, dict) and is_ask(old) and (old.get("date"), old.get("time")) in again:
            if old.get("status") not in (None, "open"):
                marks[old["date"], old["time"], old.get("cause")] = old["status"]
        elif line.strip():
            kept.append(line)           # as it was, a line that does not parse included
    for r in new.values():              # what the morning check decided outlives a second reading
        if (r["date"], r["time"], r.get("cause")) in marks:
            r["status"] = marks[r["date"], r["time"], r.get("cause")]
    kept += [json.dumps(r, ensure_ascii=False) for r in new.values()]
    path.write_text("".join(line + "\n" for line in kept), encoding="utf-8")

    missing = len(times) - len(new)
    print(f"answers {len(times)}, graded {len(new)}")
    if missing:
        print(f"::error::{missing} of {len(times)} answers have no grade: the review is not complete")
        return 1
    if times and not asked["date"]:
        (qc / "last-reviewed.txt").write_text(times[-1] + "\n", encoding="utf-8")
    return 0


def add_pulse(qc: Path, out: Path) -> None:
    """Append the Pulse review's errors (OUT_DIR/pulse-errors.jsonl) to the ledger.
    One already there for that day stays as it is, with the status it was given."""
    known = {(r.get("date"), r.get("cause")) for r in read_jsonl(qc / "ledger.jsonl") if r.get("surface") == "pulse"}
    rows = [_clean(r, surface="pulse", time="") for r in read_jsonl(out / "pulse-errors.jsonl")]
    rows = [r for r in rows if (r.get("date"), r.get("cause")) not in known]
    if rows:
        with (qc / "ledger.jsonl").open("a", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


# ---------------------------------------------------------------- the summary

def _counts(rows: list[dict]) -> str:
    infra = sum(r["grade"] == "infra" for r in rows)
    return ", ".join(f"{k} " + "/".join(str(sum(r["kind"] == k and r["grade"] == g for r in rows)) for g in GRADES)
                     for k in KINDS) + (f", outage {infra}" if infra else "")


def _tone(rows: list[dict]) -> float | None:
    each = [[r[k] for k in TONE if isinstance(r.get(k), (int, float))] for r in rows]
    each = [sum(e) / len(e) for e in each if e]
    return sum(each) / len(each) if len(each) >= MIN_BANTER else None


def tone_lines(rows: list[dict], changes: list[dict]) -> list[str]:
    """Banter since a shipped change against the 28 days before it. Only the
    newest change with enough banter after it is compared: changes go out days
    apart, and two compared at once would share the same answers."""
    banter = [r for r in rows if r["kind"] == "banter" and r["grade"] != "infra"]
    for c in sorted(changes, key=lambda c: str(c.get("date")), reverse=True):
        day = str(c.get("date"))[:10]
        try:
            start = (datetime.fromisoformat(day) - timedelta(days=HISTORY_DAYS)).strftime("%Y-%m-%d")
        except ValueError:
            continue
        # the day itself is left out: it holds answers from before and after
        before, after = [r for r in banter if start <= r["date"] < day], [r for r in banter if r["date"] > day]
        was, now = _tone(before), _tone(after)
        if now is None:
            continue
        name = f"{c.get('change', '')} ({day})"
        if was is None:
            return [f"- {name}: {len(after)} banter answers since, too few before it to compare."]
        lines = [f"- {name}: banter {was:.1f} before ({len(before)} answers), {now:.1f} since ({len(after)})"
                 + (" **DULLER**" if was - now >= 0.5 else "")]
        for kind in sorted({r.get("regression") for r in after} - {None, ""}):
            a, b = (sum(r.get("regression") == kind for r in side) for side in (after, before))
            if a >= 3 and a / len(after) >= 2 * b / len(before):
                lines.append(f"  - `{kind}`: {b} of {len(before)} before, {a} of {len(after)} since **MORE OFTEN**")
        return lines
    return [f"- Not enough banter since the last change to compare (needs {MIN_BANTER})."]


def summary(qc: Path, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    every = [r for r in read_jsonl(qc / "ledger.jsonl") if DAY.match(str(r.get("date")))]
    graded = [r for r in every if is_ask(r) and complete(r)]
    since = (now - timedelta(days=HISTORY_DAYS)).strftime("%Y-%m-%d")
    causes = defaultdict(dict)
    for r in every:
        if r["date"] >= since and r.get("cause") and r.get("status") != "false alarm":
            # one a day for a pulse, however often its review was run
            causes[str(r["cause"])][r.get("date"), str(r.get("time") or "")[:8]] = r
    marker = qc / "last-reviewed.txt"
    out = [f"# /ask and Pulse review, {now:%Y-%m-%d %H:%M} UTC", "",
           f"Complete through: {marker.read_text(encoding='utf-8').strip() + ' UTC' if marker.exists() else 'no complete run yet'}",
           "", "## Grades by day (good/adequate/poor)", ""]
    days = sorted({r["date"] for r in graded})[-7:]
    out += [f"- {d}: {_counts([r for r in graded if r['date'] == d])}" for d in days] or ["- none"]
    out += ["", f"## Causes seen since {since}", "",
            "Times, not incidents: two answers in one conversation are one failure.", ""]
    for cause, seen in sorted(causes.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        rs = [seen[k] for k in sorted(seen)]
        rank = [s for s in ("critical", "material", "minor") if any(r.get("severity") == s for r in rs)]
        when = ", ".join(f"{r.get('date')} {str(r.get('time') or '')[:5]}".strip() for r in rs)
        out.append(f"- {len(rs)}x {cause} [{', '.join(sorted({str(r.get('mechanism')) for r in rs}))}; "
                   f"{rank[0] if rank else 'no severity'}]"
                   + (" **AFTER ITS FIX**" if any(r.get("after_fix") for r in rs) else "") + f": {when}")
    out += [] if causes else ["- none"]
    out += ["", "## Banter since the last shipped change", ""] + tone_lines(graded, read_jsonl(qc / "fixes.jsonl"))
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("step", choices=("collect", "check", "summary"))
    p.add_argument("paths", nargs="+", type=Path)
    p.add_argument("--date", default="")
    p.add_argument("--now", default="")
    a = p.parse_args(argv)
    now = datetime.fromisoformat(a.now) if a.now else None
    if a.step == "collect":
        print(f"answers={collect(*a.paths, date=a.date, now=now)}")
        return 0
    if a.step == "check":
        return check(*a.paths)
    add_pulse(*a.paths)
    (a.paths[0] / "summary.md").write_text(summary(a.paths[0], now), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
