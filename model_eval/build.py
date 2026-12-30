"""Turns chosen past questions into sanitized fixtures (runs offline, needs the
bot's own code for the prompt, reads private data, writes to the private folder).

Input records are the turn's ledger record (answer_trace.write_ledger, the
whole turn) where there is one, else the /ask log entry, whose tool results
stop at 1,500 characters. A fixture whose evidence is known to be cut is marked
evidence_complete false, and a live run refuses it.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .sanitize import Sanitizer
from .tools import json_schema

_OWN = re.compile(r"'s message to you\]\n")


def asker_words(question: str) -> str:
    own = _OWN.split(question)[-1]
    # a quoted member block sits in front of the asker's own last lines
    paras = [p for p in own.split("\n\n") if p.strip()]
    return (paras[-1] if paras else own).strip()


def production_bundle() -> dict:
    """The instruction and tool declarations as they are in this checkout."""
    from discord_bot import bot
    tools = []
    for build in ("_build_chat_search_tool", "_build_user_profile_tool", "_build_trade_log_tool",
                  "_build_market_price_tool", "_build_options_chain_tool", "_build_economic_calendar_tool",
                  "_build_earnings_date_tool", "_build_earnings_slate_tool", "_build_query_data_tool",
                  "_build_price_history_tool", "_build_room_positions_tool", "_build_research_tool",
                  "_build_snapshot_tool", "_build_treasury_auctions_tool", "_build_fantasy_league_tool"):
        for d in getattr(bot, build)().function_declarations:
            raw = d.model_dump(exclude_none=True, mode="json")
            tools.append({"name": raw["name"], "description": raw.get("description") or "",
                          "parameters": json_schema(raw.get("parameters") or
                                                    {"type": "object", "properties": {}})})
    return {"system": bot._ASK_SYSTEM_INSTRUCTION, "tools": tools}


def header(at: datetime) -> str:
    """The time header production adds, for the moment the question was asked."""
    import pytz
    import world_context as wc
    et = at.astimezone(pytz.timezone("America/New_York"))
    return (f"CURRENT TIME (ET):     {et.strftime('%Y-%m-%d %H:%M %Z (%A)')}; 'today' and 'tomorrow' mean this date\n"
            f"CURRENT TIME (UTC):    {at.strftime('%Y-%m-%d %H:%M:%S')} UTC, {at.strftime('%A')}\n"
            f"Asker-local times go to search_chat_messages start_iso/end_iso in UTC.\n"
            f"FED CHAIR:             {wc.FED_CHAIR_FULL} ({wc.TRANSITION_DESCRIPTION}); "
            f"{wc.PREDECESSOR_NAME} is now a {wc.PREDECESSOR_ROLE_NOW}.\n")


def directives(question: str, factual: bool) -> tuple[str, bool]:
    from discord_bot import bot
    from discord_bot.tone_dial import directive
    analysis = bool(bot._is_analysis_request(question))
    out = (bot._ASK_FACT_DIRECTIVE if factual else "") + (bot._ASK_ANALYSIS_DIRECTIVE if analysis else "")
    return out + (directive(question)[1] or ""), analysis


def fixture(rec: dict, pick: dict, clean: Sanitizer) -> dict:
    """`rec`: ts, question, prompt, answer, kind, shape, blocks, tools
    [{tool, args, result, cut}], passages, code_lines, guards, verdict, complete."""
    at = datetime.fromisoformat(rec["ts"].replace(" ", "T")[:19]).replace(tzinfo=timezone.utc)
    factual = rec["kind"].upper() == "FACT"
    extra, analysis = directives(rec["question"], factual)
    blocks = list(rec["blocks"])
    for t in rec["tools"]:
        if not t.get("in_blocks"):
            blocks.append(f"[RESULT OF {t['tool']} {json.dumps(t.get('args') or {}, ensure_ascii=False)}]\n{t['result']}")
    if rec.get("passages"):
        blocks.append("[WEB SEARCH RESULTS for this question]\n" + "\n".join(f"- {p}" for p in rec["passages"]))
    recorded = [{"tool": t["tool"], "args": t.get("args") or {}, "result": t["result"]} for t in rec["tools"]]
    if rec.get("passages"):
        recorded.append({"tool": "web_search", "args": {}, "result": "\n".join(rec["passages"])})
    out = {
        "id": pick["id"], "category": pick["category"], "why": pick.get("why", ""),
        "rubric": pick.get("rubric") or ("factual" if factual else "social"),
        "asked_at": at.isoformat(), "shape": rec["shape"], "kind": "FACT" if factual else "BANTER",
        "analysis": analysis, "wants_chart": bool(pick.get("wants_chart")),
        "calibration": bool(pick.get("calibration")),
        "header": header(at), "directives": extra,
        "question": asker_words(rec["question"]), "context": rec["question"],
        "prompt": rec["prompt"], "blocks": blocks, "recorded": recorded,
        "posted_lines": rec.get("code_lines") or [],
        "production": {"answer": rec["answer"], "verdict": rec.get("verdict") or "not read"},
        "reference": pick.get("reference", ""),
        "evidence_complete": bool(rec.get("complete")),
    }
    keep = {k: out[k] for k in ("id", "category", "rubric", "asked_at", "shape", "kind", "analysis",
                                "wants_chart", "calibration", "evidence_complete")}
    return {**clean.deep(out), **keep}


def from_ledger(r: dict, verdict: str | None) -> dict:
    route = r.get("route") or {}
    blocks = [b if isinstance(b, str) else b.get("text", "") for b in r.get("blocks") or []]
    trace = r.get("tool_trace") or []
    tools, complete = _prefetched(r, trace, blocks)
    # the trace lists lookups code made first; the model's own come in order
    asked = [t for t in trace if t.get("via") != "prefetch"]
    for t in r.get("tools") or []:
        at = next((i for i, x in enumerate(asked) if x.get("tool") == t["tool"]), None)
        args = asked.pop(at).get("args") if at is not None else None
        tools.append({"tool": t["tool"], "args": _args(args), "result": _text(t["result"])})
    g = r.get("grounding") or {}
    stamp = datetime.strptime(r["id"][:15], "%Y%m%dT%H%M%S").isoformat()      # the id is the time
    web = [*(g.get("passages") or []), g.get("backed") or ""]
    web = list(dict.fromkeys(line.strip() for p in web for line in str(p).split("\n") if line.strip()))
    return {"ts": stamp, "question": r["question"], "prompt": r["prompt"],
            "answer": r.get("posted") or r["answer"], "kind": route.get("kind") or "FACT",
            "shape": route.get("route_shape") or "unknown", "blocks": blocks, "tools": tools,
            "passages": web,
            "code_lines": r.get("code_lines") or [], "guards": route.get("guards") or [],
            "verdict": verdict, "complete": complete}


def _text(x) -> str:
    return x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)


# blocks production leaves out unless the lookup was ok, so the title has to be named
_TITLES = {"ticker_primer": "[BUSINESS PRIMER"}


def _prefetched(r: dict, trace: list[dict], blocks: list[str]) -> tuple[list[dict], bool]:
    """The lookups code made before the model ran. They are in the blocks the
    model read, so they are marked as already shown. (records, whether each one
    that returned something was found)"""
    kept = (r.get("prefetch") or {}).get("results") if isinstance(r.get("prefetch"), dict) else None
    if kept:                                                 # kept whole since 2026-12-16
        return [{"tool": t, "args": _args(a), "result": _text(res), "in_blocks": True}
                for t, a, res in kept if res is not None], True
    from discord_bot.ask_router import inject_text
    out, left, found_all = [], list(blocks), True
    for t in trace:
        if t.get("via") != "prefetch" or t.get("status") == "timeout":
            continue
        if t["tool"] in _TITLES and t.get("status") != "ok":
            continue                                         # nothing was shown to the model
        # the block's title: what follows it differs between a payload that
        # came back empty and one that did not
        lead = re.split(r"[:,(]", inject_text(t["tool"], {}) or _TITLES.get(t["tool"], ""))[0].strip()
        at = next((i for i, b in enumerate(left) if lead and lead in b[:200]), None)
        if at is None:
            found_all = False
            continue
        out.append({"tool": t["tool"], "args": _args(t.get("args")), "result": left.pop(at), "in_blocks": True})
    return out, found_all


def from_log(e: dict, results: list[tuple[str, str]]) -> dict:
    tools = [{"tool": n, "args": _args(e["tools"][i][1] if i < len(e["tools"]) else None), "result": r}
             for i, (n, r) in enumerate(results)]
    cut = any(int(t[3]) > 1500 for t in e["tools"]) or "grounded ✅" in e["route"]
    return {"ts": e["ts"], "question": e["q"], "prompt": e["prompt"], "answer": e["a"],
            "kind": "BANTER" if "BANTER" in e["route"] else "FACT", "shape": e["shape"] or "unknown",
            "blocks": [], "tools": tools, "passages": [], "code_lines": [], "guards": [],
            "verdict": e["verdict"], "complete": not cut}


def _args(a) -> dict:
    """The logs keep an argument as the first 80 characters of its text, so a
    list comes back as "['MU', 'NVDA']"."""
    if not isinstance(a, dict):
        a = {m.group(1): m.group(2) for m in
             re.finditer(r"(\w+)=(\[.*?\]|.*?)(?=, \w+=|$)", str(a or ""), re.S)}
    out = {}
    for k, v in a.items():
        if isinstance(v, str) and v.startswith("["):
            v = re.findall(r"'([^']+)'", v)
        elif isinstance(v, str) and len(v) == 80:
            out["_cut"] = True
        out[k] = v
    return out


def leak_report(fixtures: list[dict], clean: Sanitizer) -> dict[str, list[str]]:
    out = {}
    for f in fixtures:
        body = {k: v for k, v in f.items() if k not in ("id",)}
        found = clean.leaks(json.dumps(body, ensure_ascii=False).replace("\\n", "\n").replace('\\"', '"'))
        if found:
            out[f["id"]] = found
    return out


def load(folder: Path) -> tuple[list[dict], dict]:
    folder = Path(folder)
    turns = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((folder / "turns").glob("*.json"))]
    bundle = json.loads((folder / "bundle.json").read_text(encoding="utf-8"))
    bundle["guides"] = {p.name: p.read_text(encoding="utf-8") for p in folder.glob("*-guide.md")}
    return turns, bundle
