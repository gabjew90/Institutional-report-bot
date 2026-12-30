"""The comparison as one private HTML file, made for a phone.

The owner's questions come first with the models hidden. Names, scores, speed
and cost appear after a tap. The file loads nothing from the network, so the
sanitized conversations stay in it. It is written to the private folder.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

from .judge import for_owner
from .runner import tidy
from .score import decide, pairwise, summary
from .settings import CATEGORIES, CONFIGS, INCUMBENT, OVERALL_WEIGHTS, PRICES_READ, REGRESSIONS

LETTERS = "ABCDEFGH"
SHORT = {"flash_lite_now": "Flash-Lite now", "flash_lite_tuned": "Flash-Lite tuned",
         "flash_lite_styled": "Flash-Lite styled",
         "flash_lite_jokes": "Flash-Lite jokes page", "helium": "Helium",
         "grok": "Grok 4.7", "luna": "GPT-6 Luna"}


def build(turns: list[dict], results: list[dict], graded: dict, spent: float, ceiling: float,
          runs: Path, mode: str, title: str = "Model comparison") -> str:
    results = [r for r in results if r["status"] != "budget"]
    stats = summary(turns, results, graded)
    by = {}
    for r in results:
        by.setdefault(r["turn"], {})[r["config"]] = r
    owner = for_owner({k: v for k, v in graded.items() if len(v["configs"]) > 1}, INCUMBENT)
    items = []
    for t in turns:
        if t["id"] not in by:
            continue
        g = graded.get(t["id"])
        # a fixed order that says nothing about the model
        order = sorted(by[t["id"]], key=lambda c: json.dumps([t["id"], by[t["id"]][c]["text"]])[::-1])
        letters = {c: LETTERS[i] for i, c in enumerate(order)}
        answers = []
        for c in order:
            r = by[t["id"]][c]
            m = (g or {}).get("configs", {}).get(c, {})
            answers.append({
                "letter": letters[c], "config": c, "text": tidy(r["text"]) or _status(r),
                "chart": _image(runs / r["chart"]) if r.get("chart") else "",
                "score": m.get("rubric"), "overall": m.get("overall"), "good": m.get("satisfactory"),
                "faults": [REGRESSIONS[f] for f in m.get("faults", [])], "false": m.get("false_claims", []),
                "seconds": round(r["seconds"], 1), "usd": r["usd"],
                "tokens": r["usage"], "tools": len(r["tools"]), "retries": r["retries"]})
        why = ""
        if g and g["passes"]:
            why = g["passes"][0]["why"]
            for c, a in letters.items():
                why = why.replace("{" + c + "}", a)
        items.append({
            "id": t["id"], "category": CATEGORIES[t["category"]], "asked": t["asked_at"][:16].replace("T", " "),
            "context": _context(t), "question": t["question"], "answers": answers, "why": why,
            "preferred": letters.get(g["preferred"]) if g and not g["tie"] else ("level" if g else ""),
            "agree": g["passes_agree"] if g else None,
            "posted": t["production"]["answer"], "verdict": t["production"]["verdict"],
            "owner": t["id"] in owner})
    data = {
        "title": title, "mode": "Same evidence for every model" if mode == "evidence" else "Each model chose its own lookups",
        "fake": any(r["kind"] == "fake" for r in results), "items": items, "stats": stats,
        "pairs": pairwise(graded, list(stats)), "decisions": decide(turns, graded, stats) if graded else {},
        "names": {k: CONFIGS[k].label for k in stats}, "short": {k: SHORT.get(k, CONFIGS[k].label) for k in stats}, "incumbent": INCUMBENT,
        "areas": {"financial": "Financial accuracy", "humor": "Humor", "room": "Room context", "intent": "Intent",
                  "research": "Research and tools", "charting": "Charts", "clarity": "Clarity"},
        "categories": CATEGORIES, "faults": REGRESSIONS,
        "prices": {k: [CONFIGS[k].price.input, CONFIGS[k].price.output] for k in stats},
        "prices_read": PRICES_READ, "spent": spent, "ceiling": ceiling}
    assert set(data["areas"]) == set(OVERALL_WEIGHTS)
    page = (Path(__file__).parent / "report.html").read_text(encoding="utf-8")
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return page.replace("/*DATA*/null", blob, 1)


def _status(r: dict) -> str:
    return {"refused": "[refused to answer]", "failed": "[the call failed]", "cut_off": "[ran out of room before answering]"}.get(r["status"], "[no answer]")


def _context(t: dict) -> str:
    """The last of the chat before the question, enough to judge a reply by."""
    p = t["prompt"]
    q = p.rfind(t["question"][:60])
    return p[max(0, q - 1500):q].strip() if q > 0 else p[-1500:].strip()


def _image(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()
