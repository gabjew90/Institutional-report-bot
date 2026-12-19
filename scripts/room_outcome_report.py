"""How /ask answers were received, from the nightly room read
(discord_bot/room_outcome.py, table `ask_outcome_reads`). Run on the worker:

    railway ssh "/opt/venv/bin/python scripts/room_outcome_report.py [--days 90] [--examples 15] [--json]"

The nightly job also writes the report to the worker's log with no question
text (`log_lines`), so a session with no ssh reads it from the production log:
every line starts with `room outcome report |`.

Read-only: a mode=ro SQLite connection, never `db.get_connection()`. The
output carries members' questions and a short note on each reaction, so it
is for the terminal and never for this repository.

`did not land` is a room verdict of wrong, missed, asked_again or mocked,
or an answer that was one of the bot's own no-answer lines (counted apart
as `no answer`, since the room often says nothing to those).

Two of the four quality measures are printed first (quality-audit skill):
usefulness, the share that did not land with the range that many answers
supports, and reliability, the scheduled posts that went out. They replaced
monthly targets per kind of question on 2026-12-16: 17 stock views a month
cannot tell 20% from 40%. The shapes below are for finding causes, not for
judging whether a month was good.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "scripts"))

DNL = ("wrong", "missed", "asked_again", "mocked")
# The first 30 days the room was read (2026-11-09 to 12-08): 40 of 328.
BASELINE = (40, 328)


def _gave_up(answer: str) -> bool:
    try:
        import ask_outcomes
        return ask_outcomes.gave_up(answer or "")
    except Exception:
        return False


def _asker_words(question: str) -> str:
    try:
        from discord_bot import ask_router
        return ask_router.asker_text(question or "") or (question or "")[-200:]
    except Exception:
        return (question or "")[-200:]


def load(db_path: str, days: float) -> list[dict]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    con.execute("PRAGMA query_only=1")
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    rows = con.execute(
        "SELECT r.answer_id, r.answered_at, r.shape, r.verdict, r.by_asker, r.messages, r.note, "
        "r.version, a.question, a.answer FROM ask_outcome_reads r LEFT JOIN ask_bot_answers a "
        "ON a.id = r.answer_id WHERE r.answered_at >= ? ORDER BY r.answered_at", (since,)).fetchall()
    con.close()
    keys = ("answer_id", "answered_at", "shape", "verdict", "by_asker", "messages", "note", "version",
            "question", "answer")
    out = []
    for r in rows:
        d = dict(zip(keys, r))
        d["no_answer"] = _gave_up(d.pop("answer") or "")
        d["did_not_land"] = d["verdict"] in DNL or d["no_answer"]
        out.append(d)
    return out


def _pct(a: int, b: int) -> str:
    return f"{100 * a / b:.1f}%" if b else "n/a"


def _week(ts: str) -> str:
    d = datetime.fromisoformat(ts.replace(" ", "T")).date()
    return (d - timedelta(days=d.weekday())).isoformat()


def summarize(rows: list[dict]) -> dict:
    v = Counter(r["verdict"] for r in rows)
    weeks, shapes = defaultdict(list), defaultdict(list)
    for r in rows:
        weeks[_week(r["answered_at"])].append(r)
        shapes[r["shape"] or "unknown"].append(r)
    return {
        "answers": len(rows), "with_chat_after": sum(1 for r in rows if r["messages"]),
        "did_not_land": sum(r["did_not_land"] for r in rows),
        "no_answer": sum(r["no_answer"] for r in rows),
        "by_asker": sum(1 for r in rows if r["verdict"] in DNL and r["by_asker"]),
        "verdicts": {k: v.get(k, 0) for k in (*DNL, "landed", "no_signal")},
        "weeks": [{"week": w, "answers": len(rs), "did_not_land": sum(r["did_not_land"] for r in rs)}
                  for w, rs in sorted(weeks.items())],
        "shapes": [{"shape": s, "answers": len(rs), "did_not_land": sum(r["did_not_land"] for r in rs),
                    **{k: sum(1 for r in rs if r["verdict"] == k) for k in DNL}}
                   for s, rs in sorted(shapes.items(), key=lambda kv: -len(kv[1]))],
    }


def share_range(bad: int, n: int) -> tuple[float, float]:
    """The 95% range of a share, in percent (Wilson): what `bad` of `n` can
    and cannot tell apart."""
    if not n:
        return 0.0, 100.0
    z, p = 1.96, bad / n
    mid, half = p + z * z / (2 * n), z * ((p * (1 - p) + z * z / (4 * n)) / n) ** 0.5
    d = 1 + z * z / n
    return 100 * (mid - half) / d, 100 * (mid + half) / d


def usefulness(rows: list[dict]) -> str:
    n, bad = len(rows), sum(r["did_not_land"] for r in rows)
    low, high = share_range(bad, n)
    base_low, base_high = share_range(*BASELINE)
    verdict = ("worse than the baseline" if low > base_high else
               "better than the baseline" if high < base_low else "no proven change from the baseline")
    return (f"- Usefulness: {bad} of {n} answers did not land, {_pct(bad, n)} (range {low:.0f} to {high:.0f}%). "
            f"Baseline {_pct(*BASELINE)} ({base_low:.0f} to {base_high:.0f}%): {verdict}")


def reliability(db_path: str, days: float, today=None) -> str:
    """Scheduled posts against market days, from the database."""
    import world_context
    today = today or datetime.now(timezone.utc).date()
    span = [(today - timedelta(days=i)).isoformat() for i in range(1, int(days) + 1)]
    market = [d for d in span if datetime.fromisoformat(d).weekday() < 5
              and not world_context.is_us_market_holiday(d)]
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    pulses = {r[0] for r in con.execute("SELECT DISTINCT report_date FROM daily_reports WHERE report_type='daily'")}
    sheets = {r[0] for r in con.execute("SELECT DISTINCT date_iso FROM calendar_posts")}
    backups = {r[0] for r in con.execute("SELECT DISTINCT substr(created_at, 1, 10) FROM processing_log "
                                         "WHERE event_type='backup_pulse' AND status='started'")}
    con.close()
    parts = []
    for what, have in (("pulse", pulses), ("calendar sheet", sheets)):
        miss = [d for d in market if d not in have]
        parts.append(f"{what} on {len(market) - len(miss)} of {len(market)} market days"
                     + (f" (missing {', '.join(sorted(miss)[-5:])})" if miss else ""))
    return f"- Reliability: {', '.join(parts)}. Backup pulses: {sum(d in backups for d in market)}"


def render(rows: list[dict], examples: int, measures: list[str] | None = None,
           questions: bool = True) -> str:
    if not rows:
        return "No room readings in the window."
    s = summarize(rows)
    n = s["answers"]
    v = s["verdicts"]
    lines = [f"# /ask room outcomes: {rows[0]['answered_at']} to {rows[-1]['answered_at']} UTC", "",
             *([f"## Quality, {rows[0]['answered_at'][:10]} on", "", *measures, ""] if measures else []),
             f"- Answers read: {n} ({s['with_chat_after']} with chat in the next 15 minutes)",
             f"- Did not land: {s['did_not_land']} ({_pct(s['did_not_land'], n)})",
             f"- By the room's reaction: wrong {v['wrong']}, missed {v['missed']}, asked again "
             f"{v['asked_again']}, mocked {v['mocked']} ({s['by_asker']} of them by the asker)",
             f"- No answer (a canned line): {s['no_answer']}",
             f"- Landed: {v['landed']} ({_pct(v['landed'], n)}), no reaction: {v['no_signal']}", "",
             "## By week", "", "| week of | answers | did not land | share |", "|---|---|---|---|"]
    lines += [f"| {w['week']} | {w['answers']} | {w['did_not_land']} | {_pct(w['did_not_land'], w['answers'])} |"
              for w in s["weeks"]]
    lines += ["", "## By shape", "",
              "| shape | answers | did not land | share | wrong | missed | asked again | mocked |",
              "|---|---|---|---|---|---|---|---|"]
    lines += [f"| {x['shape']} | {x['answers']} | {x['did_not_land']} | "
              f"{_pct(x['did_not_land'], x['answers'])} | {x['wrong']} | {x['missed']} | {x['asked_again']} "
              f"| {x['mocked']} |" for x in s["shapes"]]
    bad = [r for r in rows if r["did_not_land"]][-examples:] if examples > 0 else []
    if bad:
        lines += ["", "## Latest answers that did not land", ""]
        for r in bad:
            what = "no answer" if r["verdict"] not in DNL else r["verdict"].replace("_", " ")
            who = ", by the asker" if r["by_asker"] and r["verdict"] in DNL else ""
            q = (" | Q: " + " ".join(_asker_words(r["question"]).split())[:110] if questions
                 else f" | answer {r['answer_id']}")
            lines.append(f"- {r['answered_at'][:16]} [{r['shape'] or 'unknown'}] {what}{who}: "
                         f"{r['note'] or ''}{q}")
    return "\n".join(lines)


LOG_PREFIX = "room outcome report | "


def log_lines(db_path: str, days: float = 30.0, examples: int = 10) -> list[str]:
    """The report as log lines for the worker's log, read from the cloud
    without ssh. No member's question goes to the log: an answer that did not
    land is listed by its id, verdict and the reader's note."""
    rows = load(db_path, days)
    measures = [usefulness(rows), reliability(db_path, days)] if rows else None
    text = render(rows, examples, measures, questions=False)
    return [LOG_PREFIX + line for line in text.splitlines() if line.strip()]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", default=os.environ.get("DB_PATH", "/data/reports.db"))
    ap.add_argument("--days", type=float, default=90.0)
    ap.add_argument("--examples", type=int, default=15)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    rows = load(a.db, a.days)
    if a.json:
        print(json.dumps(summarize(rows), indent=1))
        return
    print(render(rows, a.examples, [usefulness(rows), reliability(a.db, a.days)]))


if __name__ == "__main__":
    main()
