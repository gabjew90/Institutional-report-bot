"""Runs one question through one model, and a whole stage through all of them."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from .budget import Budget, BudgetRefused, cost_of, worst_case
from .providers import SESSIONS, ProviderError, Reply
from .settings import (CONFIGS, MAX_ATTEMPTS, MAX_PYTHON_ROUNDS, MAX_TOOL_ROUNDS, PRIORITY, Config, request_settings)
from .tools import RUN_PYTHON, WEB_SEARCH, Replay

_POLICY = re.compile(r"guideline|violat|safety|moderat|content policy", re.I)
EVIDENCE_NOTE = (
    "\n\n---\n\nTHIS RUN: every lookup for this question has already been made and its results are in "
    "the messages. {tool} Write the final reply for the channel now.")
TOOLS_NOTE = (
    "\n\n---\n\nTHIS RUN: the tools are the functions declared here. Where the instructions above say "
    "Google Search, use web_search. Where they say code execution, use run_python.")
ANSWER_NOW = ("[ANSWER NOW] You've used your tool budget. Do NOT request more data. Write the answer from "
              "what you already retrieved above. If some piece is genuinely missing, answer with what you "
              "have and say plainly what you couldn't get.")
# A production process has these. An evaluation process must not.
FORBIDDEN_ENV = ("DISCORD_BOT_TOKEN", "DROPBOX_REFRESH_TOKEN", "X_ACCESS_SECRET")


def check_isolated(env=os.environ) -> None:
    found = [k for k in FORBIDDEN_ENV if env.get(k)]
    if found:
        raise RuntimeError(f"production credentials are set in this environment: {', '.join(found)}")
    if env.get("EVAL_GEMINI_API_KEY") and env.get("EVAL_GEMINI_API_KEY") == env.get("GOOGLE_API_KEY"):
        raise RuntimeError("EVAL_GEMINI_API_KEY is production's key. Use one from a separate project.")


def build_request(turn: dict, mode: str, bundle: dict, guide: str = "") -> tuple[str, list[str], list[dict]]:
    """(system, user parts, tools): the same for every model. `guide` names a
    page of extra instructions, for a test of the instructions themselves."""
    system = bundle["system"] + "\n\n---\n\n" + turn["header"] + turn["directives"]
    if guide:
        system += "\n\n---\n\n" + bundle["guides"][guide]
    computes = bool(turn.get("wants_chart") or turn.get("analysis"))
    if mode == "evidence":
        system += EVIDENCE_NOTE.format(
            tool="run_python is there for a calculation or a chart." if computes else "There are no tools.")
        return system, [turn["prompt"], *turn["blocks"]], [RUN_PYTHON] if computes else []
    return system + TOOLS_NOTE, [turn["prompt"]], [*bundle["tools"], WEB_SEARCH, RUN_PYTHON]


def page_mark(bundle: dict, guide: str) -> str:
    """Which version of the page an answer was written under."""
    return hashlib.sha256(bundle["guides"][guide].encode()).hexdigest()[:12] if guide else ""


def run_one(turn: dict, cfg: Config, mode: str, bundle: dict, budget: Budget, stage: str,
            outdir: Path, api_key: str = "", client=None, sleep=time.sleep) -> dict:
    system, parts, tools = build_request(turn, mode, bundle, cfg.page_for(turn))
    st = request_settings(cfg, turn["shape"], bool(turn.get("analysis") or turn.get("wants_chart")))
    s = SESSIONS[cfg.provider](cfg, api_key, system, tools, st, client)
    s.start(parts)
    replay = Replay(turn.get("recorded") or [], outdir / "charts" / mode / cfg.key / turn["id"])
    out = {"turn": turn["id"], "config": cfg.key, "model": cfg.model, "mode": mode, "stage": stage, "guide": page_mark(bundle, cfg.page_for(turn)),
           "settings": st, "text": "", "status": "", "error": "", "refusal": "", "usd": 0.0,
           "seconds": 0.0, "calls": 0, "retries": 0,
           "usage": {k: 0 for k in ("input", "cached", "cache_write", "output", "thinking")}}
    try:
        lookups = drawings = 0
        while True:
            r = _attempt(s, cfg, budget, stage, turn["id"], out, sleep)
            if r.finish == "tool" and s.tools:
                s.answer_tools([(c, replay.call(c.name, c.args)) for c in r.calls])
                # drawing a chart is not a lookup, and production does not
                # count it as one
                if all(c.name == RUN_PYTHON["name"] for c in r.calls):
                    drawings += 1
                    if drawings == MAX_PYTHON_ROUNDS:
                        s.tools = [t for t in s.tools if t != RUN_PYTHON]
                else:
                    lookups += 1
                    if lookups == MAX_TOOL_ROUNDS:
                        s.say(ANSWER_NOW)
                        s.tools = [t for t in s.tools if t == RUN_PYTHON]
                continue
            out["text"], out["refusal"] = r.text.strip(), r.refusal
            out["status"] = ("refused" if r.finish == "blocked" else
                             "cut_off" if r.finish == "max_tokens" else
                             "ok" if out["text"] else "empty")
            break
    except BudgetRefused as e:
        out["status"], out["error"] = "budget", str(e)
    except ProviderError as e:
        out["status"], out["error"] = ("refused" if e.refused else "failed"), str(e)
        out["refusal"] = str(e) if e.refused else ""
    except Exception as e:                      # one bad reply must not cost the others theirs
        out["status"], out["error"] = "failed", f"{type(e).__name__}: {e}"[:300]
    out["tools"] = replay.log
    out["chart"] = str(replay.chart.relative_to(outdir)) if replay.chart else ""
    return out


def _attempt(s, cfg, budget, stage, turn_id, out, sleep) -> Reply:
    for n in range(MAX_ATTEMPTS):
        reserved = worst_case(cfg, s.prompt_chars(), s.settings["max_output"])
        rid = budget.reserve(stage, cfg, reserved, turn_id)
        out["calls"] += 1
        started = time.monotonic()
        try:
            r = s.send()
        except ProviderError as e:
            usage = {} if e.usage_known else None
            if cfg.price.refusal_fee and e.status in (400, 403):
                # a request refused before generation carries a fee, and the
                # docs do not say which status it comes back with
                usage = {"refusal_fees": 1}
                e.refused = e.status == 403 or bool(_POLICY.search(str(e)))
            out["usd"] += budget.settle(rid, stage, cfg, turn_id, usage, reserved, f"error: {str(e)[:120]}")
            out["seconds"] += time.monotonic() - started
            if not e.retry or n == MAX_ATTEMPTS - 1:
                raise
            out["retries"] += 1
            sleep(2 * 3 ** n)
            out["seconds"] += 2 * 3 ** n if cfg.provider != "fake" else 0
            continue
        except BaseException:
            # an unreadable reply was still billed
            budget.settle(rid, stage, cfg, turn_id, None, reserved, "unreadable reply")
            raise
        if r.finish == "blocked" and not r.usage.get("output") and cfg.price.refusal_fee:
            r.usage["refusal_fees"] = 1
        out["usd"] += budget.settle(rid, stage, cfg, turn_id, r.usage, reserved)
        out["seconds"] += r.seconds
        for k in out["usage"]:
            out["usage"][k] += r.usage.get(k, 0)
        return r
    raise AssertionError("unreachable")


def run_stage(turns: list[dict], bundle: dict, keys: list[str], mode: str, stage: str, budget: Budget,
              outdir: Path, live: bool, workers: int = 5) -> list[dict]:
    """Question by question, every model on each, in the owner's priority
    order. If the money runs out the run stops there, and the questions that
    are done still compare all the models. A result already on disk is kept, so
    a stopped run continues where it was."""
    check_isolated()
    path = outdir / f"results-{mode}.jsonl"
    outdir.mkdir(parents=True, exist_ok=True)
    kind = "live" if live else "fake"
    cut = [t["id"] for t in turns if not t.get("evidence_complete")]
    if live and cut:
        raise RuntimeError(f"the evidence is cut short on {len(cut)} questions ({', '.join(cut[:8])}). "
                           "A model would be graded on data it never saw.")
    results = load_results(path)
    wrong = {r["kind"] for r in results} - {kind}
    if wrong:
        raise RuntimeError(f"{path} holds {wrong} results. Use another folder for a {kind} run.")
    again = {t["id"] for t in turns}
    results = [r for r in results if r["turn"] not in again or r["status"] not in ("budget", "failed")]
    done = {(r["turn"], r["config"]) for r in results}
    cfgs, secrets = [], {}
    for key in [k for k in PRIORITY if k in keys]:
        cfg = CONFIGS[key]
        if cfg.guide and cfg.guide not in bundle.get("guides", {}):
            raise RuntimeError(f"{cfg.label} needs {cfg.guide} in the data folder")
        if cfg.guide and any(r["config"] == key and r.get("guide") not in ("", page_mark(bundle, cfg.guide)) for r in results):
            raise RuntimeError(f"{path} holds answers written under another version of {cfg.guide}. "
                               "Give the new page its own name and Config, so both stay on record.")
        secrets[key] = os.environ.get(cfg.key_env, "") if live else ""
        if live and not secrets[key]:
            raise RuntimeError(f"{cfg.label} needs {cfg.key_env}")
        cfgs.append(cfg if live else replace(cfg, provider="fake"))
    with ThreadPoolExecutor(workers) as pool:
        for t in mixed(turns):
            todo = [c for c in cfgs if (t["id"], c.key) not in done]
            for r in pool.map(lambda c: run_one(t, c, mode, bundle, budget, stage, outdir, secrets[c.key],
                                                sleep=time.sleep if live else lambda _: None), todo):
                results.append({**r, "kind": kind})
                _save(path, results)
            if any(r["status"] == "budget" for r in results[-len(todo):] if todo):
                break
    return results


def mixed(turns: list[dict]) -> list[dict]:
    """One of each kind in turn, so a run that ends early has seen them all."""
    piles: dict[str, list] = {}
    for t in turns:
        piles.setdefault(t["category"], []).append(t)
    rounds = max(map(len, piles.values()), default=0)
    return [p[i] for i in range(rounds) for p in piles.values() if i < len(p)]


def load_results(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x]


def _save(path: Path, results: list[dict]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in results), encoding="utf-8")
    tmp.replace(path)


# Thinking tokens a call. "budget" is production's own average over 480 calls.
# The others are guesses until the calibration measures them.
THINKING_GUESS = {"budget": 400, "none": 0, "minimal": 100, "low": 400, "medium": 1500}


def estimate(turns: list[dict], bundle: dict, keys: list[str], mode: str,
             thinking: dict[str, int] | None = None, answer_tokens: int = 330,
             rounds: float | None = None) -> list[dict]:
    """Expected and worst-case cost of a stage. Expected uses production's
    measured averages; nothing is assumed cached except the shared start of the
    prompt after the first question."""
    thinking = thinking or THINKING_GUESS
    rounds = rounds or (2.5 if mode == "tools" else 1.0)
    rows = []
    for key in keys:
        cfg = CONFIGS[key]
        exp = hi = 0.0
        shared = (len(bundle["system"]) + (len(json.dumps(bundle["tools"])) if mode == "tools" else 0)) / 4
        for i, t in enumerate(turns):
            system, parts, tools = build_request(t, mode, bundle, cfg.page_for(t))
            chars = len(system) + sum(map(len, parts)) + len(json.dumps(tools))
            heavy = bool(t.get("analysis") or t.get("wants_chart"))
            st = request_settings(cfg, t["shape"], heavy)
            n = rounds + (1 if heavy and mode == "evidence" else 0)
            step = st.get("effort", "budget")
            usage = {"input": chars / 4 * n, "cached": shared * (n if i else n - 1),
                     "output": thinking[step] * n + answer_tokens + (500 if heavy else 0)}
            exp += cost_of(cfg, usage)
            hi += worst_case(cfg, chars, st["max_output"]) * (n if n > 1 else 1)
        rows.append({"config": key, "expected": exp, "worst": hi})
    return rows


def tidy(text: str) -> str:
    """What the channel would show: production turns dashes and semicolons into
    plain punctuation, so a judge should not grade on them."""
    text = re.sub(r"\s*[—–]\s*(?=\D)", ", ", text)
    return re.sub(r"(?m)^,\s*", "", text).replace(";", ",").strip()
