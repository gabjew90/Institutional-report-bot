"""Adds the results up and applies the decision rules fixed in settings.py."""
from __future__ import annotations

import random
from statistics import median

from .judge import TIE
from .settings import (CATEGORIES, CHEAPER_AT, CLEAR_POINTS, CONFIGS, INCUMBENT, MIN_QUESTIONS,
                       OVERALL_WEIGHTS, REGRESSIONS)

BROKEN = ("failed", "empty", "cut_off")


def summary(turns: list[dict], results: list[dict], graded: dict) -> dict:
    # a question the limit stopped was never put to the model
    results = [r for r in results if r["status"] != "budget"]
    kinds = {t["id"]: t["rubric"] for t in turns}
    cats = {t["id"]: t["category"] for t in turns}
    keys = [k for k in CONFIGS if any(r["config"] == k for r in results)]
    out = {}
    for k in keys:
        rows = [r for r in results if r["config"] == k]
        marks = {t: g["configs"][k] for t, g in graded.items() if k in g["configs"]}
        good = sum(m["satisfactory"] for m in marks.values())
        usd = sum(r["usd"] for r in rows)
        secs = sorted(r["seconds"] for r in rows if r["status"] not in ("failed", "budget"))
        out[k] = {
            "questions": len(rows), "graded": len(marks), "satisfactory": good,
            "overall": _avg([m["overall"] for m in marks.values()]),
            "factual": _avg([m["rubric"] for t, m in marks.items() if kinds[t] == "factual"]),
            "social": _avg([m["rubric"] for t, m in marks.items() if kinds[t] == "social"]),
            "areas": {a: _avg([m["areas"][a] for m in marks.values()], 10) for a in OVERALL_WEIGHTS},
            "categories": {c: _avg([m["rubric"] for t, m in marks.items() if cats[t] == c]) for c in CATEGORIES},
            "faults": {f: sum(f in m["faults"] for m in marks.values()) for f in REGRESSIONS},
            "false_claims": sum(len(m["false_claims"]) for m in marks.values()),
            "refused": sum(r["status"] == "refused" for r in rows),
            "broken": sum(r["status"] in BROKEN for r in rows),
            "retries": sum(r["retries"] for r in rows),
            "tool_calls": sum(len(r["tools"]) for r in rows),
            "tool_misses": sum(t["outcome"] == "not_recorded" for r in rows for t in r["tools"]),
            "charts": sum(bool(r["chart"]) for r in rows),
            "usage": {u: round(_avg([r["usage"][u] for r in rows]) or 0) for u in ("input", "cached", "output", "thinking")},
            "seconds": round(median(secs), 1) if secs else None,
            "seconds_p90": round(secs[min(len(secs) - 1, int(len(secs) * 0.9))], 1) if secs else None,
            "usd": usd, "usd_per_answer": usd / len(rows) if rows else None,
            "usd_per_good": usd / good if good else None,
        }
    return out


def pairwise(graded: dict, keys: list[str]) -> dict:
    """first -> second -> [won, level, lost], on each question's own rubric."""
    out = {a: {b: [0, 0, 0] for b in keys if b != a} for a in keys}
    for g in graded.values():
        for a in keys:
            for b in out[a]:
                if a in g["configs"] and b in g["configs"]:
                    d = (g["configs"][a]["rubric"] or 0) - (g["configs"][b]["rubric"] or 0)
                    out[a][b][1 if abs(d) < TIE else 0 if d > 0 else 2] += 1
    return out


def difference(graded: dict, key: str, ids: list[str], pick) -> dict | None:
    """The paired difference from the incumbent with its 90% range."""
    ds = []
    for t in ids:
        c = graded.get(t, {}).get("configs", {})
        if key in c and INCUMBENT in c:
            a, b = pick(c[key]), pick(c[INCUMBENT])
            if a is not None and b is not None:
                ds.append(a - b)
    if not ds:
        return None
    rng = random.Random(7)
    boots = sorted(sum(rng.choices(ds, k=len(ds))) / len(ds) for _ in range(2000))
    mean, low, high = sum(ds) / len(ds), boots[100], boots[1899]
    read = ("too few" if len(ds) < MIN_QUESTIONS else
            "better" if mean >= CLEAR_POINTS and low > 0 else
            "worse" if mean <= -CLEAR_POINTS and high < 0 else "level")
    return {"n": len(ds), "mean": round(mean, 1), "low": round(low, 1), "high": round(high, 1), "read": read}


def decide(turns: list[dict], graded: dict, stats: dict) -> dict:
    """One line per challenger, from the owner's own rules."""
    fact = [t["id"] for t in turns if t["rubric"] == "factual"]
    social = [t["id"] for t in turns if t["rubric"] == "social"]
    charts = [t["id"] for t in turns if t["category"] == "charts"]
    out = {}
    for k in stats:
        if k == INCUMBENT:
            continue
        f = difference(graded, k, fact, lambda m: m["rubric"])
        s = difference(graded, k, social, lambda m: m["rubric"])
        c = difference(graded, k, charts, lambda m: m["rubric"])
        fr, sr, cr = (x["read"] if x else "too few" for x in (f, s, c))
        a, b = stats[k]["usd_per_good"], stats.get(INCUMBENT, {}).get("usd_per_good")
        cheap = bool(a and b and a <= b * CHEAPER_AT)
        # ten chart questions are under the minimum for a score of their own, so
        # charts alone can point at a follow-up test and not at a switch
        chart_hint = bool(c and c["mean"] >= CLEAR_POINTS and c["low"] > 0)
        if "too few" in (fr, sr):
            line = "Too few graded questions for a conclusion."
        elif sr == "worse":
            line = ("Use it for research questions only: better on facts, worse company in the room."
                    if fr == "better" else "Keep Flash-Lite: the room would lose personality.")
        elif fr == "worse":
            line = "Keep Flash-Lite: weaker on facts."
        elif fr == "better" and sr == "better":
            line = "Go to shadow testing: better on both."
        elif sr == "better":
            line = "Go to shadow testing: noticeably more enjoyable, level on facts."
        elif fr == "better":
            line = "Go to shadow testing for factual questions: noticeably smarter, level in the room."
        elif cheap:
            line = "Consider replacing Flash-Lite: level quality for materially less money."
        elif chart_hint:
            line = "Test it further on charts and analysis only."
        else:
            line = "Keep Flash-Lite: no meaningful improvement."
        if CONFIGS[k].model == CONFIGS[INCUMBENT].model:
            line = line.replace("replacing Flash-Lite", "changing the settings").replace(
                "Keep Flash-Lite", "Keep today's settings")
        more = stats[k]["refused"] + stats[k]["faults"]["refusal"] - (
            stats[INCUMBENT]["refused"] + stats[INCUMBENT]["faults"]["refusal"] if INCUMBENT in stats else 0)
        if more >= 2:
            line += f" It refused or lectured {more} more times than Flash-Lite."
        out[k] = {"line": line, "factual": f, "social": s, "charts": c, "cheaper": cheap}
    return out


def _avg(xs, scale: float = 1):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs) * scale, 1) if xs else None
