"""Past /ask questions, run again through the code that decides their answers.

The check that caught regressions before a push (2026-12-08 to 12-14) was a
one-off script each time: run every logged question through the old and the
new code, and read every difference. This is that script, kept. It makes no
model call and costs nothing, so what the model would write is not in it.

1. On the worker, read-only, the inputs (members' questions, so the file
   belongs in a scratch folder and never in this repository):

     railway ssh "/opt/venv/bin/python scripts/ask_replay.py export --days 90" > in.b64

2. The same inputs through both versions:

     git worktree add ../before origin/<deploy branch>
     py -3.12 scripts/ask_replay.py run in.b64 before.json --code ../before
     py -3.12 scripts/ask_replay.py run in.b64 after.json

3. Every difference, to be read one by one:

     py -3.12 scripts/ask_replay.py diff before.json after.json

Two things are compared. `plans`: for every stored question, its shape, the
reason and the data it fetches, with the structured reading where one was
stored. `lines`: for every turn on the worker's 45-day ledger, the lines
code posts, rebuilt from the data that turn fetched. The ledger keeps that
data since 2026-12-16, so the turns build up from there.

Not replayed: the model reader of unplaced questions, a subject taken from
the asker's earlier messages, and the checks that run after the model writes.
"""
from __future__ import annotations

import argparse
import base64
import glob
import gzip
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
MARKS = ("B64START", "B64END")


# ------------------------------------------------------------------ export

def alias_map(con) -> dict:
    """Names a member goes by, from the profile table and the pinned
    aliases. The live bot's map also folds in display-name history."""
    from db_parts import chat as C
    amap = {k.lower(): v for k, v in dict(C.PINNED_ALIASES).items()}
    for uid, username, display in con.execute("SELECT user_id, username, display_name FROM user_profiles"):
        for name in (username, display):
            name = (name or "").strip().lower()
            if len(name) >= 2 and name not in amap:
                amap[name] = uid
    return amap


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def parent_turn(answers: list[dict], i: int, text: str) -> dict | None:
    """What the replied-to answer was about: db.ask_turn_of_answer, over the
    answers already loaded."""
    probe = _norm(text)[:80]
    if len(probe) < 12:
        return None
    for a in reversed(answers[max(0, i - 400):i]):
        if a["channel_id"] == answers[i]["channel_id"] and probe in _norm(a["answer"]):
            return a["turn"] or None
    return None


def export(db_path: str, ledger: str, days: float) -> dict:
    import db  # noqa: F401  the facade first (import order); no connection is opened
    from db_parts import chat as C
    from discord_bot import ask_router as R
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    con.execute("PRAGMA query_only=1")
    amap = alias_map(con)
    names = dict(con.execute("SELECT channel_id, MAX(channel_name) FROM chat_messages GROUP BY channel_id"))
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    answers = [{"id": r[0], "at": r[1], "channel_id": r[2], "q": r[3] or "", "answer": r[4] or "",
                "turn": json.loads(r[5]) if r[5] else {}}
               for r in con.execute("SELECT id, answered_at, channel_id, question, answer, turn_json "
                                    "FROM ask_bot_answers WHERE answered_at >= ? ORDER BY id", (since,))]
    con.close()
    turns = []
    for path in sorted(glob.glob(f"{ledger}/*.jsonl")):
        for line in open(path, encoding="utf-8"):
            t = json.loads(line)
            turns.append({k: t.get(k) for k in ("id", "question", "request", "prefetch", "code_lines")})
    readings = {t["question"]: t["request"] for t in turns if t.get("request")}
    questions = []
    for i, a in enumerate(answers):
        own = R.asker_text(a["q"])
        try:
            named = bool(C.members_named_in_text(own, aliases=amap))
        except Exception:
            named = False
        questions.append({"id": a["id"], "at": a["at"], "channel": names.get(a["channel_id"]) or "",
                          "q": a["q"], "named": named, "reading": readings.get(a["q"]),
                          "turn": parent_turn(answers, i, R._parent_text(a["q"])) if "from omniwiz" in a["q"][:200] else None})
    return {"questions": questions, "turns": turns}


def load(path: str) -> dict:
    """An export: JSON, or the base64 the worker printed."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    if MARKS[0] in text:
        blob = "".join(text.split(MARKS[0], 1)[1].split(MARKS[1], 1)[0].split())
        text = gzip.decompress(base64.b64decode(blob)).decode("utf-8")
    return json.loads(text)


# --------------------------------------------------------------------- run

def plan(row: dict) -> dict:
    """The data plan of one question, by the steps of /ask's phase 0."""
    from discord_bot import ask_router as R
    q, ch, reading, turn = row["q"], row["channel"], row.get("reading"), row.get("turn")
    r = R.classify(q, fantasy_enabled=True, channel_name=ch, names_member=row["named"], turn=turn)
    if reading:
        if R.league_reading_wanted(r, fantasy_enabled=True, channel_name=ch):
            r = R.apply_league_reading(r, q, reading)
        if R.ticker_veto_wanted(r, q):
            r = R.apply_ticker_veto(r, q, reading)
        if R.stock_reading_wanted(r):
            r = R.apply_stock_reading(r, q, reading)
    if R.event_reading_wanted(r, turn):
        r = R.apply_event_reading(r, q, reading, turn=turn)
    return {"shape": r.shape, "reason": r.reason, "tickers": list(r.tickers),
            "fetch": [[t, dict(a)] for t, a in r.prefetch]}


def lines(turn: dict) -> list[str]:
    """The lines code posts for a stored turn, built as phase 2 builds them
    (bot.py; the context below follows `_ab_ctx` there)."""
    from discord_bot import answer_block, ask_router as R, follow_up, move_cause, stock_body, stock_outline
    pf = turn["prefetch"]
    results, route, at = pf["results"], pf["route"], datetime.fromisoformat(pf["at"])
    own = R.asker_text(turn["question"])
    by_tool: dict = {}
    for t, _, res in results:
        if isinstance(res, dict):
            by_tool.setdefault(t, res)
    snaps = [res for t, _, res in results if t == R.T_SNAPSHOT and isinstance(res, dict)]
    reason = route.get("reason") or ""
    ctx = {"shape": route.get("shape"), "snapshot": by_tool.get(R.T_SNAPSHOT), "fresh": pf.get("fresh"),
           "snapshots": {str(s.get("symbol") or "").upper(): s for s in snaps},
           "several_profiles": reason == R.SEVERAL_PROFILES, "asked": route.get("asked") or [],
           "about_asker": bool(route.get("about_asker")),
           "several": any(t == R.T_EDATE and (a or {}).get("several") for t, a, _ in results),
           "research": R.T_RESEARCH in by_tool, "target_question": reason == R.TARGET_FIELD,
           "research_notes": (by_tool.get(R.T_RESEARCH) or {}).get("notes") or [],
           "price": by_tool.get(R.T_PRICE)}
    out: list[str] = []
    for tool, _, res in results:
        block = answer_block.build(
            tool, res, at.date(), morning_reported=(at.hour, at.minute) >= (9, 30),
            question=route.get("reask") or own,
            complaint=own if route.get("follow_up") == follow_up.COMPLAINT else "", context=ctx)
        out += [ln for ln in (block or {}).get("lines") or [] if ln]
    if len(snaps) <= 1 and R.T_EVENT not in by_tool:
        fetched = [(t, a) for t, a, _ in results]
        body = stock_body.build(route.get("shape"), stock_outline.outline_symbol(fetched), by_tool,
                                fresh=pf.get("fresh"), asked=own)
        asked = route.get("reask") or own
        if (route.get("shape") == R.NEWS_EVENT and (R.asks_cause(asked) or R.asks_market(asked))
                and not pf.get("fresh") and (not body or body["state"] == "none") and R.T_PRICE in by_tool):
            body = move_cause.build(fetched, [res for _, _, res in results], asked) or body
        out += [ln for ln in (body or {}).get("lines") or [] if ln]
    return out


def _try(fn, row) -> object:
    try:
        return fn(row)
    except Exception as e:
        return f"error: {type(e).__name__}: {e}"


def run(data: dict) -> dict:
    return {"plans": {str(r["id"]): {"at": r["at"], "q": r["q"], "plan": _try(plan, r)} for r in data["questions"]},
            "lines": {t["id"]: {"q": t["question"], "lines": _try(lines, t), "posted": t.get("code_lines") or []}
                      for t in data["turns"] if t.get("prefetch")}}


# -------------------------------------------------------------------- diff

def changes(before: dict, after: dict) -> list[str]:
    """One paragraph a difference. An id in one file alone is not compared."""
    out = []
    for kind, key in (("plan", "plans"), ("lines", "lines")):
        for i, b in before[key].items():
            a = after[key].get(i)
            if a is None or a[kind] == b[kind]:
                continue
            q = _norm(b["q"])[-200:]
            out.append(f"[{kind}] {b.get('at') or i}  {q}\n  before: {json.dumps(b[kind], ensure_ascii=False)}"
                       f"\n  after:  {json.dumps(a[kind], ensure_ascii=False)}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sp = ap.add_subparsers(dest="cmd", required=True)
    e = sp.add_parser("export")
    e.add_argument("--days", type=float, default=90.0)
    e.add_argument("--db", default=os.environ.get("DB_PATH", "/data/reports.db"))
    e.add_argument("--ledger", default="/data/ask-ledger")
    r = sp.add_parser("run")
    r.add_argument("inputs")
    r.add_argument("out")
    r.add_argument("--code", default=str(HERE), help="the checkout whose code runs")
    d = sp.add_parser("diff")
    d.add_argument("before")
    d.add_argument("after")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if a.cmd == "diff":
        before, after = (json.loads(Path(p).read_text(encoding="utf-8")) for p in (a.before, a.after))
        found = changes(before, after)
        print("\n\n".join(found))
        print(f"\n{len(found)} difference(s) over {len(before['plans'])} questions "
              f"and {sum(bool(x['lines']) for x in before['lines'].values())} turns with posted lines")
        return 0
    sys.path.insert(0, str(Path(a.code).resolve()) if a.cmd == "run" else str(HERE))
    if a.cmd == "export":
        blob = json.dumps(export(a.db, a.ledger, a.days), ensure_ascii=False, default=str).encode("utf-8")
        print(MARKS[0], base64.b64encode(gzip.compress(blob)).decode(), MARKS[1], sep="\n")
        return 0
    res = run(load(a.inputs))
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, default=str), encoding="utf-8")
    rebuilt = [x for x in res["lines"].values() if x["lines"] and not isinstance(x["lines"], str)]
    errors = [x for k in ("plans", "lines") for x in res[k].values()
              if str(x.get("plan") or x.get("lines") or "").startswith("error:")]
    print(f"{len(res['plans'])} questions planned, posted lines rebuilt for {len(rebuilt)} of "
          f"{len(res['lines'])} turns with stored data, {len(errors)} error(s)")
    for x in errors[:5]:
        print("  ", x.get("plan") or x.get("lines"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
