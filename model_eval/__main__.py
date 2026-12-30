"""python -m model_eval <command> --data <private folder>. See README.md."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import build, judge, report, runner
from .budget import Budget
from .settings import CONFIGS, INCUMBENT, PRIORITY, STAGE_QUESTIONS

REPO = Path(__file__).resolve().parents[1]
# One question of each kind that separates the models most: banter, lore,
# finance, a follow-up and a chart.
CALIBRATION_KINDS = ("banter", "lore", "finance", "followup", "charts")


def calibration(turns: list[dict]) -> list[dict]:
    named = [t for t in turns if t.get("calibration")]
    if named:
        return named[:STAGE_QUESTIONS["calibration"]]
    return [next(t for t in turns if t["category"] == c and (c != "charts" or t["wants_chart"]))
            for c in CALIBRATION_KINDS]

# The tool test costs several times more a question, so it takes the kinds
# where the choice of lookup decides the answer, up to a set number.
TOOL_KINDS = ("finance", "news", "followup", "charts")
TOOL_QUESTIONS = 30


def with_lookups(turns: list[dict]) -> list[dict]:
    return [t for t in turns if t["category"] in TOOL_KINDS and (t["recorded"] or t["wants_chart"])][:TOOL_QUESTIONS]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="model_eval")
    p.add_argument("command", choices=["check", "estimate", "approve", "run", "judge", "report"])
    p.add_argument("--data", type=Path, required=True, help="the private benchmark folder")
    p.add_argument("--stage", choices=list(STAGE_QUESTIONS), default="calibration")
    p.add_argument("--mode", choices=["evidence", "tools"], default="evidence")
    p.add_argument("--models", default=",".join(PRIORITY))
    p.add_argument("--questions", help="question ids, comma-separated, instead of the stage's own set")
    p.add_argument("--live", action="store_true", help="call the providers and spend money")
    p.add_argument("--ceiling", type=float, help="lower the spending limit for this run")
    p.add_argument("--by")
    p.add_argument("--reference", help="where the owner's go-ahead is written")
    p.add_argument("--judge-model", default="opus")
    p.add_argument("--judge-by", choices=["files", "cli"], default="files",
                   help="files: a Claude session reads the packets and writes verdict files. cli: `claude -p`")
    a = p.parse_args(argv)
    data = a.data.resolve()
    if data.is_relative_to(REPO):
        p.error("the data folder is inside the public repository")
    turns, bundle = build.load(data)
    keys = a.models.split(",")
    unknown = [k for k in keys if k not in CONFIGS]
    if unknown:
        p.error(f"unknown models: {unknown}. Known: {list(CONFIGS)}")
    if a.questions:
        wanted = a.questions.split(",")
        missing = set(wanted) - {t["id"] for t in turns}
        if missing:
            p.error(f"unknown questions: {sorted(missing)}")
        turns = [t for t in turns if t["id"] in wanted]
    elif a.stage == "calibration":
        turns = calibration(turns)
    elif a.stage == "style" and a.command != "approve":
        p.error("name the questions of a style quiz with --questions")
    elif a.mode == "tools":
        turns = with_lookups(turns)
    kind = "live" if a.live else "fake"
    runs = data / "runs" / f"{kind}-{a.stage}"
    # a rehearsal keeps its own books, so it never uses up the real limit
    books = data / "spend" if a.live else runs
    budget = Budget(books / "spend.jsonl", books / "approvals.json", a.ceiling)

    if a.command == "check":
        cut = [t["id"] for t in turns if not t["evidence_complete"]]
        print(f"{len(turns)} questions, {len(cut)} with evidence cut short: {', '.join(cut) or 'none'}")
        for k in keys:
            print(f"{k}: {CONFIGS[k].key_env} {'set' if os.environ.get(CONFIGS[k].key_env) else 'missing'}")
        print(f"{'spent' if a.live else 'rehearsal, invented spend'} ${budget.committed(budget.entries()):.4f} of ${budget.ceiling:.2f}")
    elif a.command == "estimate":
        total = [0.0, 0.0]
        for r in runner.estimate(turns, bundle, keys, a.mode):
            total = [total[0] + r["expected"], total[1] + r["worst"]]
            print(f"{r['config']:18} expected ${r['expected']:.2f}   at most ${r['worst']:.2f}")
        print(f"{'total':18} expected ${total[0]:.2f}   at most ${total[1]:.2f}   limit ${budget.ceiling:.2f}")
    elif a.command == "approve":
        if not a.live:
            p.error("an approval is for a live run: add --live")
        budget.approve(a.stage, a.by or "", a.reference or "")
    elif a.command == "run":
        rows = runner.run_stage(turns, bundle, keys, a.mode, a.stage, budget, runs, a.live)
        for k in keys:
            mine = [r for r in rows if r["config"] == k]
            print(f"{k:18} {len(mine)} questions, {sum(r['status'] == 'ok' for r in mine)} ok, "
                  f"${sum(r['usd'] for r in mine):.4f}")
        print(f"{'spent' if a.live else 'rehearsal, invented spend'} ${budget.committed(budget.entries()):.4f} of ${budget.ceiling:.2f}")
        return int(any(r["status"] in ("failed", "budget") for r in rows))
    elif a.command == "judge":
        rows = runner.load_results(runs / f"results-{a.mode}.jsonl")
        out = runs / f"judge-{a.mode}"
        n = judge.make_packets(turns, rows, runs, out, a.mode)
        ask = judge.fake_judge if not a.live else judge.ask_claude if a.judge_by == "cli" else judge.from_file
        done, errors = judge.grade(out, ask, a.judge_model)
        print(f"{done} of {n} packets graded")
        for k, e in errors.items():
            print(f"{k}: {e}", file=sys.stderr)
        return int(bool(errors))
    elif a.command == "report":
        rows = runner.load_results(runs / f"results-{a.mode}.jsonl")
        out = runs / f"judge-{a.mode}"
        graded = judge.combine(out) if judge.key_file(out).exists() else {}
        # answers and grades for the same questions, or the averages mix two sets
        ids = {t["id"] for t in turns}
        rows = [r for r in rows if r["turn"] in ids]
        graded = {t: g for t, g in graded.items() if t in ids}
        dest = runs / f"report-{a.mode}.html"
        dest.write_text(report.build(turns, rows, graded, budget.committed(budget.entries()), budget.ceiling,
                                     runs, a.mode), encoding="utf-8")
        print(dest)
        if INCUMBENT not in {r["config"] for r in rows}:
            print("the incumbent is not in this run, so there is nothing to compare against", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
