"""/ask scoreboard (2026-10-28): what the answer pipeline does, per question
shape and per after-the-fact check, read from the ask logs.

The point is to decide where to fix things. A check that fires on a large
share of one shape means the input to that shape is wrong (route, prefetch,
outline), and the fix belongs there. A check that never fires is a deletion
candidate. The catch-all shape ("unknown") has no prefetch and no tool
restriction, so its share and its questions say which shape to add next.

Reads the markdown logs `db.append_ask_interaction` writes, one file per
UTC day. Nothing is written and `db` is never imported, so it runs on the
worker against /data/ask-logs or locally against the copy in the
private repository:

    git fetch https://github.com/gabjew90/institutional-report-bot-private.git +pulse-data:refs/remotes/private/pulse-data
    mkdir -p /tmp/asklogs && for f in $(git ls-tree -r --name-only private/pulse-data ask-logs); do
        git show "private/pulse-data:$f" > /tmp/asklogs/$(basename $f); done
    py -3.12 scripts/ask_scoreboard.py --dir /tmp/asklogs --days 14

Shape: entries logged since 2026-10-28 carry the router's shape on their
Route line. Older entries get it by re-running `ask_router.classify` on the
logged question, which misses the inputs the bot adds at run time (the
asker's recent messages for a subjectless question, whether a member is
named, a reply's original asker). Those rows are counted as "inferred".

"Words changed" means the words of the model's raw output are not the start
of what was posted: a check rewrote, stripped or replaced text. A footer
under an unchanged answer does not count, and neither does the dash and
semicolon cleanup every answer gets, which is counted on its own line as
punctuation only. It is measured per entry, so a check's share says how
often the words changed in a turn where that check fired, not that this
check made the change.

The catch-all is split by the classifier's FACT/BANTER call. A banter reply
on the catch-all is expected; a factual question there is a routing gap.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from discord_bot import ask_router  # noqa: E402  (pure regex, no db)
from discord_bot.answer_trace import parse_summary  # noqa: E402  (pure)

import ask_outcomes  # noqa: E402  (same folder)

DEFAULT_DIR = "/data/ask-logs"
UNKNOWN = ask_router.UNKNOWN

_ENTRY_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC\s*$", re.M)
_ROUTE_RE = re.compile(r"^\*\*Route:\*\*\s*(.*)$", re.M)
# where each fact of the answer came from (discord_bot/answer_trace.py, from 2026-11-29)
_TRACE_RE = re.compile(r"^\*\*Trace:\*\*\s*(.*)$", re.M)
_TYPE_RE = re.compile(r"^\*\*Type:\*\*\s*`([^`]+)`", re.M)
_CHANNEL_RE = re.compile(r"^\*\*Asker:\*\*.* in #(.+)$", re.M)
# "**Asker:** BK (`bankerkyle`) in #..." or "**Asker:** 2Pale in #..."
_ASKER_RE = re.compile(r"^\*\*Asker:\*\*\s*(.*?)(?:\s+\(`([^`]+)`\))?\s+in\s+#", re.M)
_Q_RE = re.compile(r"^\*\*Q:\*\*\s*(.*?)(?=^\*\*A:\*\*)", re.S | re.M)
_A_RE = re.compile(r"^\*\*A:\*\*\s*(.*?)(?=^\*\*Tools called:\*\*|^<details>|\Z)",
                   re.S | re.M)
_RAW_RE = re.compile(r"Raw model output[^\n]*\n+```text\n(.*?)\n```", re.S)
_TOOL_ROW_RE = re.compile(r"^\| ([a-z_]+) \|", re.M)


def _base_check(name: str) -> str:
    """'name-check:Wth' -> 'name-check', 'figure-provenance:stripped:1' ->
    'figure-provenance:stripped'. Trailing parts that carry a count or the
    word that triggered the check are dropped so one check counts once."""
    parts = name.strip().split(":")
    while len(parts) > 1 and (parts[-1].isdigit() or parts[-1][:1].isupper()):
        parts.pop()
    return ":".join(parts)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


# A source label the outline hands the model ("[live prices]", "[Goldman
# Sachs]") and code strips from the answer. Removing one is not a check
# changing the words (2026-11-08 replay review: 13 of 107 "changed" turns
# were only this).
_SOURCE_TAG_RE = re.compile(r"\[[^\]\n]{2,60}\](?!\()")


def _words(s: str) -> str:
    s = _SOURCE_TAG_RE.sub(" ", s or "")
    return re.sub(r"[\W_]+", " ", s.lower()).strip()


def parse_entry(ts: str, block: str) -> dict:
    head = block.split("<details>", 1)[0]
    route_m = _ROUTE_RE.search(head)
    route_line = route_m.group(1) if route_m else ""
    trace_m = _TRACE_RE.search(head)
    trace_line = trace_m.group(1) if trace_m else ""
    type_m = _TYPE_RE.search(head)
    chan_m = _CHANNEL_RE.search(head)
    asker_m = _ASKER_RE.search(head)
    q_m = _Q_RE.search(head)
    a_m = _A_RE.search(block)
    raw_m = _RAW_RE.search(block)

    rk = re.search(r"`([A-Z]+)/([A-Z?]+)`", route_line)
    lat = re.search(r"(\d+(?:\.\d+)?)s\b", route_line)
    rc = re.search(r"retry-calls: (\d+)", route_line)
    shape_m = re.search(r"shape: ([a-z_]+)", route_line)
    g_m = re.search(r"guards: (.*)$", route_line)
    guards = []
    if g_m and g_m.group(1).strip() not in ("", "—"):
        # Check names are lowercase. A capitalised piece is the rest of the
        # previous check's trigger list ("name-check:Stats, Last, Play").
        guards = [g.strip() for g in g_m.group(1).split(",")
                  if g.strip()[:1].islower()]

    answer = (a_m.group(1) if a_m else "").strip()
    raw = (raw_m.group(1) if raw_m else "").strip()
    differs = bool(raw) and not _norm(answer).startswith(_norm(raw))
    changed = differs and not _words(answer).startswith(_words(raw))

    _, _, tools_part = block.partition("**Tools called:**")
    tools = _TOOL_ROW_RE.findall(tools_part.split("<details>", 1)[0])

    return {
        "ts": ts,
        "channel": chan_m.group(1).strip() if chan_m else "",
        "asker": ((asker_m.group(2) or asker_m.group(1)).strip().lower() if asker_m else ""),
        "answer": answer,
        "type": type_m.group(1) if type_m else "gemini",
        "route": rk.group(1) if rk else "",
        "kind": rk.group(2) if rk else "",
        "grounded": "grounded ✅" in route_line,
        "latency_s": float(lat.group(1)) if lat else None,
        "retry_calls": int(rc.group(1)) if rc else 0,
        "retried": "retry:" in route_line or bool(rc),
        "shape": shape_m.group(1) if shape_m else "",
        "shape_inferred": False,
        "checks": guards,
        "tools": [t for t in tools if t != "tool"],
        "question": (q_m.group(1) if q_m else "").strip(),
        "answer_changed": changed,
        "punctuation_only": differs and not changed,
        "has_route_line": bool(route_line),
        "reason": (re.search(r"reason: (.*?)(?: · |$)", route_line) or [None, ""])[1],
        "trace": trace_line,
        "trace_counts": parse_summary(trace_line),
    }


def infer_shape(entry: dict) -> None:
    if entry["shape"]:
        return
    try:
        r = ask_router.classify(entry["question"], fantasy_enabled=True,
                                channel_name=entry["channel"])
        entry["shape"] = r.shape
    except Exception:
        entry["shape"] = UNKNOWN
    entry["shape_inferred"] = True


def group(entry: dict) -> str:
    """The table row: the shape, with the catch-all split by FACT/BANTER."""
    if entry["shape"] == UNKNOWN:
        return f"{UNKNOWN}/{(entry['kind'] or '?').lower()}"
    return entry["shape"]


def load(log_dir: str, since: datetime) -> list[dict]:
    out = []
    for path in sorted(glob.glob(os.path.join(log_dir, "*.md"))):
        day = os.path.basename(path)[:10]
        try:
            if datetime.fromisoformat(day + "T23:59:59").replace(tzinfo=timezone.utc) < since:
                continue
        except ValueError:
            continue
        text = open(path, encoding="utf-8", errors="replace").read()
        marks = list(_ENTRY_RE.finditer(text))
        for i, m in enumerate(marks):
            ts = datetime.fromisoformat(m.group(1)).replace(tzinfo=timezone.utc)
            if ts < since:
                continue
            end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
            e = parse_entry(m.group(1), text[m.end():end])
            infer_shape(e)
            out.append(e)
    return out


def _pct(n: int, d: int) -> float:
    return round(100.0 * n / d, 1) if d else 0.0


def _p90(xs: list[float]) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(0.9 * (len(xs) - 1))))]


def summarize(entries: list[dict], examples: int = 15) -> dict:
    n = len(entries)
    placed = ask_outcomes.mark(entries)
    by_shape: dict[str, list[dict]] = defaultdict(list)
    for e in entries:
        by_shape[group(e)].append(e)

    shapes = []
    for shape, es in sorted(by_shape.items(), key=lambda kv: -len(kv[1])):
        lats = [e["latency_s"] for e in es if e["latency_s"] is not None]
        checks = Counter(_base_check(c) for e in es for c in e["checks"])
        tools = Counter(t for e in es for t in e["tools"])
        shapes.append({
            "shape": shape,
            "asks": len(es),
            "share_pct": _pct(len(es), n),
            "corrected_pct": _pct(sum(e["corrected"] for e in es), len(es)),
            "reasked_pct": _pct(sum(e["reasked"] for e in es), len(es)),
            "did_not_land_pct": _pct(sum(e["did_not_land"] for e in es), len(es)),
            "inferred": sum(e["shape_inferred"] for e in es),
            "median_s": round(statistics.median(lats), 1) if lats else None,
            "p90_s": _p90(lats),
            "changed_pct": _pct(sum(e["answer_changed"] for e in es), len(es)),
            "retried_pct": _pct(sum(e["retried"] for e in es), len(es)),
            "failed": sum(e["type"] == "failed" for e in es),
            "top_checks": checks.most_common(5),
            "top_tools": tools.most_common(5),
            "traced": sum(bool(e["trace_counts"]) for e in es),
            "unsourced_pct": _pct(sum(_unsourced(e) for e in es),
                                  sum(bool(e["trace_counts"]) for e in es)),
        })

    fires: dict[str, list[dict]] = defaultdict(list)
    for e in entries:
        for c in {_base_check(c) for c in e["checks"]}:
            fires[c].append(e)
    checks = []
    for c, es in sorted(fires.items(), key=lambda kv: -len(kv[1])):
        checks.append({
            "check": c,
            "fires": len(es),
            "share_pct": _pct(len(es), n),
            "changed_pct": _pct(sum(e["answer_changed"] for e in es), len(es)),
            "shapes": Counter(group(e) for e in es).most_common(3),
        })

    unknown = [e for e in entries if e["shape"] == UNKNOWN and e["kind"] != "BANTER"]
    traced = [e for e in entries if e["trace_counts"]]
    facts = {k: [sum(e["trace_counts"].get(k, (0, 0))[i] for e in traced) for i in (0, 1)]
             for k in ("figures", "denials", "quotes")}
    return {
        # routes the model's reading of the question chose (discord_bot/ask_reader.py)
        "reader_routes": sum(e["reason"].startswith("reader:") for e in entries),
        "reasons_logged": sum(bool(e["reason"]) for e in entries),
        "traced": len(traced),
        "unsourced_answers": sum(_unsourced(e) for e in traced),
        "facts": facts,
        "unsourced_examples": [
            {"ts": e["ts"], "shape": group(e),
             "question": ask_router._last_line(e["question"])[:120],
             "trace": re.sub(r"^id \S+ · ", "", e["trace"])}
            for e in [e for e in traced if _unsourced(e)][-examples:]],
        "asks": n,
        "first": entries[0]["ts"] if entries else None,
        "last": entries[-1]["ts"] if entries else None,
        "failed": sum(e["type"] == "failed" for e in entries),
        "short_circuit": sum(e["type"].startswith("short_circuit") for e in entries),
        "corrected": sum(e["corrected"] for e in entries),
        "reasked": sum(e["reasked"] for e in entries),
        "gave_up": sum(e["gave_up"] for e in entries),
        "did_not_land": sum(e["did_not_land"] for e in entries),
        "reasked_examples": [
            {"ts": e["ts"], "shape": group(e),
             "question": ask_router._last_line(e["question"])[:120]}
            for e in [e for e in entries if e["reasked"] or e["gave_up"]][-examples:]],
        "unplaced_corrections": placed["unplaced_corrections"],
        "corrected_examples": [
            {"ts": e["ts"], "shape": group(e),
             "question": ask_router._last_line(e["question"])[:120],
             "correction": e["corrections"][0]}
            for e in [e for e in entries if e["corrected"]][-examples:]],
        "changed": sum(e["answer_changed"] for e in entries),
        "punctuation_only": sum(e["punctuation_only"] for e in entries),
        "no_check": sum(not e["checks"] for e in entries),
        "inferred": sum(e["shape_inferred"] for e in entries),
        "shapes": shapes,
        "checks": checks,
        "unknown_examples": [
            {"ts": e["ts"], "channel": e["channel"],
             "question": ask_router._last_line(e["question"])[:140]}
            for e in unknown[-examples:]],
    }


def _unsourced(e: dict) -> bool:
    """The posted answer carries a figure, denial or quote with no source."""
    return any(total > sourced for sourced, total in (e.get("trace_counts") or {}).values())


def _fmt_pairs(pairs) -> str:
    return ", ".join(f"{k} {v}" for k, v in pairs) or "—"


def render(s: dict) -> str:
    n = s["asks"]
    lines = [
        f"# /ask scoreboard: {s['first']} to {s['last']} UTC",
        "",
        f"- Answers: {n} (failed {s['failed']}, short-circuit {s['short_circuit']})",
        f"- Did not land (corrected, asked again, or no answer): "
        f"{s['did_not_land']} ({_pct(s['did_not_land'], n)}%)",
        f"- Corrected by the asker: {s['corrected']} ({_pct(s['corrected'], n)}%)"
        + (f", {s['unplaced_corrections']} more not matched to an answer"
           if s["unplaced_corrections"] else ""),
        f"- Asked again (within 10 minutes, or as a reply under the answer): "
        f"{s['reasked']} ({_pct(s['reasked'], n)}%)",
        f"- No answer (a canned line or an API failure): {s['gave_up']} ({_pct(s['gave_up'], n)}%)",
        f"- Words changed after the model wrote them: {s['changed']} ({_pct(s['changed'], n)}%)",
        f"- Punctuation cleanup only: {s['punctuation_only']} ({_pct(s['punctuation_only'], n)}%)",
        f"- No check fired: {s['no_check']} ({_pct(s['no_check'], n)}%)",
        f"- Shape inferred by re-running the router: {s['inferred']} of {n}",
    ]
    if s["reasons_logged"]:
        lines.append(f"- Routes chosen by the model's reading of the question: {s['reader_routes']} "
                     f"of {s['reasons_logged']} with a logged reason")
    if s["traced"]:
        f = s["facts"]
        lines += [
            f"- Answers with a fact that has no source (a figure, a denial or a quote the turn "
            f"did not see): {s['unsourced_answers']} of {s['traced']} traced "
            f"({_pct(s['unsourced_answers'], s['traced'])}%)",
            f"- Facts with a source: figures {f['figures'][0]} of {f['figures'][1]}, "
            f"denials {f['denials'][0]} of {f['denials'][1]}, quotes {f['quotes'][0]} of {f['quotes'][1]}",
        ]
    lines += [
        "",
        "## By shape",
        "",
        "| shape | asks | share | no source | did not land | corrected | asked again | median s | p90 s | words changed | retried | failed | top checks | top tools |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in s["shapes"]:
        lines.append(
            f"| {r['shape']} | {r['asks']} | {r['share_pct']}% | "
            f"{(str(r['unsourced_pct']) + '%') if r['traced'] else '—'} | {r['did_not_land_pct']}% | "
            f"{r['corrected_pct']}% | "
            f"{r['reasked_pct']}% | {r['median_s']} | "
            f"{r['p90_s']} | {r['changed_pct']}% | {r['retried_pct']}% | {r['failed']} | "
            f"{_fmt_pairs(r['top_checks'])} | {_fmt_pairs(r['top_tools'])} |")
    lines += [
        "",
        "## By check",
        "",
        "| check | fires | share of answers | words changed in those turns | shapes |",
        "|---|---|---|---|---|",
    ]
    for r in s["checks"]:
        lines.append(f"| {r['check']} | {r['fires']} | {r['share_pct']}% | "
                     f"{r['changed_pct']}% | {_fmt_pairs(r['shapes'])} |")
    if s["unsourced_examples"]:
        lines += ["", "## Latest answers with a fact that has no source", ""]
        lines += [f"- {e['ts'][:16]} [{e['shape']}] {e['question']} → {e['trace']}"
                  for e in s["unsourced_examples"]]
    if s["corrected_examples"]:
        lines += ["", "## Latest answers the asker corrected", ""]
        lines += [f"- {e['ts'][:16]} [{e['shape']}] {e['question']} → \"{e['correction']}\""
                  for e in s["corrected_examples"]]
    if s["reasked_examples"]:
        lines += ["", "## Latest questions asked again or given no answer", ""]
        lines += [f"- {e['ts'][:16]} [{e['shape']}] {e['question']}" for e in s["reasked_examples"]]
    if s["unknown_examples"]:
        lines += ["", "## Latest factual questions on the catch-all", ""]
        lines += [f"- {e['ts'][:16]} #{e['channel']}: {e['question']}"
                  for e in s["unknown_examples"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dir", default=DEFAULT_DIR)
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--since", help="UTC time, overrides --days")
    ap.add_argument("--examples", type=int, default=15)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    since = (datetime.fromisoformat(a.since.replace("Z", "")).replace(tzinfo=timezone.utc)
             if a.since else datetime.now(timezone.utc) - timedelta(days=a.days))
    s = summarize(load(a.dir, since), a.examples)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(s, indent=1, ensure_ascii=False) if a.json else render(s))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
