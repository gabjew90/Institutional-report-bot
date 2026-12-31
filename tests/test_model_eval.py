"""The model evaluation sandbox: money, privacy, isolation, blinding. No network."""
from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

from model_eval import judge, report, runner, score
from model_eval.budget import Budget, BudgetRefused, cost_of, worst_case
from model_eval.providers import GeminiSession, ProviderError, Reply, ResponsesSession, XaiSession
from model_eval.sanitize import Sanitizer
from model_eval.settings import (CATEGORIES, CATEGORY_TARGET, CONFIGS, HARD_CEILING_USD, INCUMBENT, OVERALL_WEIGHTS,
                                 MODELS, PRIORITY, RUBRICS, STAGE_CEILING_USD, request_settings)
from model_eval.tools import Replay

BUNDLE = {"system": "You are the bot.", "tools": [
    {"name": "lookup_market_price", "description": "price", "parameters": {
        "type": "object", "properties": {"symbols": {"type": "array", "items": {"type": "string"}}}}}]}


def turn(n=1, **kw):
    t = {"id": f"q{n:02d}", "category": "banter", "rubric": "social", "asked_at": "2026-12-01T15:00:00+00:00",
         "shape": "unknown", "kind": "BANTER", "analysis": False, "wants_chart": False, "calibration": False,
         "header": "now\n", "directives": "", "question": f"question {n}", "context": f"question {n}",
         "prompt": f"chat before\nquestion {n}", "blocks": ["block"], "posted_lines": [],
         "recorded": [{"tool": "lookup_market_price", "args": {"symbols": ["MU"]}, "result": "MU 800"}],
         "production": {"answer": "posted", "verdict": "landed"}, "reference": "", "evidence_complete": True}
    return {**t, **kw}


def books(tmp_path, **kw):
    return Budget(tmp_path / "spend.jsonl", tmp_path / "approvals.json", **kw)


# ---- settings ------------------------------------------------------------

def test_the_owners_numbers():
    assert HARD_CEILING_USD == 10 and sum(STAGE_CEILING_USD.values()) <= HARD_CEILING_USD
    assert sum(CATEGORY_TARGET.values()) == 60 and set(CATEGORY_TARGET) == set(CATEGORIES)
    assert sum(OVERALL_WEIGHTS.values()) == 100
    assert all(sum(r.values()) == 100 for r in RUBRICS.values())
    assert set(PRIORITY) == set(CONFIGS) and PRIORITY[0] == INCUMBENT


def test_the_incumbent_runs_as_production_does():
    now = CONFIGS[INCUMBENT]
    assert request_settings(now, "unknown", True) == {"thinking_budget": 2000, "temperature": 0.3, "max_output": 5000}
    assert request_settings(CONFIGS["luna"], "price", False)["effort"] == "none"
    assert request_settings(CONFIGS["grok"], "price", False)["effort"] == "low"      # cannot be off
    assert request_settings(CONFIGS["helium"], "unknown", True) == {"effort": "medium", "max_output": 8192}


# ---- money ---------------------------------------------------------------

def test_cost_uses_each_price_once():
    c = CONFIGS["grok"]
    assert cost_of(c, {"input": 1_000_000, "cached": 400_000, "output": 100_000}) == pytest.approx(1.2 + 0.2 + 0.6)
    assert cost_of(c, {"input": 0, "refusal_fees": 1}) == pytest.approx(0.05)
    assert cost_of(CONFIGS["luna"], {"input": 1_000_000, "cache_write": 1_000_000}) == pytest.approx(0.125)


def test_a_live_call_needs_the_owners_approval(tmp_path):
    b = books(tmp_path)
    with pytest.raises(BudgetRefused, match="approval"):
        b.reserve("calibration", CONFIGS["luna"], 0.01, "q01")
    b.approve("calibration", "owner", "message link")
    b.reserve("calibration", CONFIGS["luna"], 0.01, "q01")


def test_full_cannot_be_approved_before_calibration(tmp_path):
    with pytest.raises(BudgetRefused, match="calibration"):
        books(tmp_path).approve("full", "owner", "link")


def test_the_ceiling_counts_open_reservations_and_every_run(tmp_path):
    fake = replace(CONFIGS["grok"], provider="fake")
    b = books(tmp_path, ceiling=1.0)
    rid = b.reserve("calibration", fake, 0.7, "q01")
    with pytest.raises(BudgetRefused, match="ceiling"):
        books(tmp_path, ceiling=1.0).reserve("full", fake, 0.4, "q02")       # another process
    b.settle(rid, "calibration", fake, "q01", {"input": 1000, "output": 10}, 0.7)
    b.reserve("full", fake, 0.4, "q02")


def test_the_ceiling_can_be_lowered_and_not_raised(tmp_path, monkeypatch):
    assert books(tmp_path, ceiling=500).ceiling == HARD_CEILING_USD
    monkeypatch.setenv("MODEL_EVAL_CEILING_USD", "3")
    assert books(tmp_path).ceiling == 3
    with pytest.raises(ValueError):
        books(tmp_path, ceiling=float("nan"))


def test_a_call_of_unknown_cost_stays_at_its_worst_case(tmp_path):
    fake = replace(CONFIGS["helium"], provider="fake")
    b = books(tmp_path)
    rid = b.reserve("calibration", fake, 0.2, "q01")
    b.settle(rid, "calibration", fake, "q01", None, 0.2)
    assert b.committed(b.entries()) == pytest.approx(0.2)


class Scripted:
    """A provider that gives the replies it is handed."""
    script: list = []

    def __init__(self, cfg, key, system, tools, settings, client=None):
        self.cfg, self.tools, self.settings, self.seen = cfg, tools, settings, []

    def start(self, parts): self.seen += parts
    def prompt_chars(self): return 10_000
    def say(self, text): self.seen.append(text)
    def answer_tools(self, results): self.seen += [r for _, r in results]

    def send(self):
        x = self.script.pop(0)
        if isinstance(x, BaseException):
            raise x
        return x


def scripted(monkeypatch, *replies):
    monkeypatch.setitem(runner.SESSIONS, "fake", type("S", (Scripted,), {"script": list(replies)}))
    return replace(CONFIGS["grok"], provider="fake")


def test_dropped_connection_is_charged_and_retried(tmp_path, monkeypatch):
    cfg = scripted(monkeypatch, ProviderError("dropped", status=None, retry=True, usage_known=False),
                   Reply(text="hi", usage={"input": 100, "output": 10}, finish="stop"))
    b = books(tmp_path)
    r = runner.run_one(turn(), cfg, "evidence", BUNDLE, b, "calibration", tmp_path, sleep=lambda _: None)
    assert r["status"] == "ok" and r["retries"] == 1 and r["calls"] == 2
    assert r["usd"] == pytest.approx(worst_case(cfg, 10_000, 5000) + cost_of(cfg, {"input": 100, "output": 10}))
    assert r["usd"] == pytest.approx(b.committed(b.entries()))


def test_one_unreadable_reply_is_one_failed_answer(tmp_path, monkeypatch):
    cfg = scripted(monkeypatch, KeyError("output"))
    r = runner.run_one(turn(), cfg, "evidence", BUNDLE, books(tmp_path), "calibration", tmp_path)
    assert r["status"] == "failed" and "KeyError" in r["error"]


def test_a_request_refused_for_its_content_is_charged_and_counted(tmp_path, monkeypatch):
    cfg = scripted(monkeypatch, ProviderError("HTTP 403: usage guidelines", status=403, retry=False, usage_known=True))
    b = books(tmp_path)
    r = runner.run_one(turn(), cfg, "evidence", BUNDLE, b, "calibration", tmp_path)
    assert r["status"] == "refused" and b.committed(b.entries()) == pytest.approx(0.05)


def test_a_chart_can_follow_the_last_lookup(tmp_path, monkeypatch):
    from model_eval.providers import ToolCall
    from model_eval.settings import MAX_TOOL_ROUNDS
    look = Reply(calls=[ToolCall("1", "lookup_market_price", {"symbols": ["MU"]})], finish="tool")
    draw = Reply(calls=[ToolCall("2", "run_python", {"code": "print(1)"})], finish="tool")
    cfg = scripted(monkeypatch, *[look] * MAX_TOOL_ROUNDS, draw, Reply(text="done", finish="stop"))
    r = runner.run_one(turn(), cfg, "tools", BUNDLE, books(tmp_path), "calibration", tmp_path)
    assert r["status"] == "ok" and r["text"] == "done" and len(r["tools"]) == MAX_TOOL_ROUNDS + 1


def test_a_run_stops_at_the_limit_before_the_call(tmp_path, monkeypatch):
    cfg = scripted(monkeypatch)                      # any send would fail: the script is empty
    r = runner.run_one(turn(), cfg, "evidence", BUNDLE, books(tmp_path, ceiling=0.001), "calibration", tmp_path)
    assert r["status"] == "budget" and r["calls"] == 0 and r["usd"] == 0


def test_a_short_run_ends_on_whole_questions(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "check_isolated", lambda: None)
    turns = [turn(i, category="banter" if i < 4 else "news") for i in range(1, 7)]
    assert [t["id"] for t in runner.mixed(turns)] == ["q01", "q04", "q02", "q05", "q03", "q06"]
    b = books(tmp_path, ceiling=0.15)
    rows = runner.run_stage(turns, BUNDLE, list(MODELS), "evidence", "calibration", b, tmp_path, live=False)
    assert b.committed(b.entries()) <= 0.15
    stopped = {r["turn"] for r in rows if r["status"] == "budget"}
    assert len(stopped) == 1
    full = [r for r in rows if r["turn"] not in stopped]
    assert full and len(full) % len(MODELS) == 0
    more = runner.run_stage(turns, BUNDLE, list(MODELS), "evidence", "calibration", books(tmp_path), tmp_path, live=False)
    assert len(more) == 30 and [r for r in more if r in full] == full       # continued, nothing paid twice


# ---- isolation -----------------------------------------------------------

def test_refuses_beside_production_credentials():
    with pytest.raises(RuntimeError, match="DISCORD_BOT_TOKEN"):
        runner.check_isolated({"DISCORD_BOT_TOKEN": "x"})
    with pytest.raises(RuntimeError, match="separate project"):
        runner.check_isolated({"EVAL_GEMINI_API_KEY": "k", "GOOGLE_API_KEY": "k"})


def test_a_live_run_refuses_cut_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "check_isolated", lambda: None)
    with pytest.raises(RuntimeError, match="cut short"):
        runner.run_stage([turn(evidence_complete=False)], BUNDLE, ["luna"], "evidence", "calibration",
                         books(tmp_path), tmp_path, live=True)


def test_nothing_in_the_bot_uses_it_and_it_cannot_post():
    root = Path(__file__).resolve().parents[1]
    code = "\n".join(p.read_text(encoding="utf-8") for p in (root / "model_eval").glob("*.py"))
    assert not re.search(r"import discord\b|discord_bot\.sender|railway|sqlite3|import db\b", code)
    users = [p for p in root.rglob("*.py") if "model_eval" in p.read_text(encoding="utf-8", errors="ignore")
             and p.relative_to(root).parts[0] not in ("model_eval", "tests", ".venv")]
    assert users == []


# ---- the same request for every model ------------------------------------

def test_every_model_gets_the_same_material():
    system, parts, tools = runner.build_request(turn(), "evidence", BUNDLE)
    assert parts == ["chat before\nquestion 1", "block"] and tools == []
    assert [t["name"] for t in runner.build_request(turn(wants_chart=True), "evidence", BUNDLE)[2]] == ["run_python"]
    _, parts, tools = runner.build_request(turn(), "tools", BUNDLE)
    assert parts == ["chat before\nquestion 1"] and [t["name"] for t in tools][-2:] == ["web_search", "run_python"]
    assert "posted" not in system and "landed" not in system


def test_a_guide_is_the_only_difference_between_the_two_versions(tmp_path):
    now, styled = CONFIGS["flash_lite_now"], CONFIGS["flash_lite_styled"]
    assert (now.model, now.price, now.policy) == (styled.model, styled.price, styled.policy)
    assert "flash_lite_styled" not in MODELS
    bundle = {**BUNDLE, "guides": {"style-guide.md": "BE FUNNY"}}
    a, b = (runner.build_request(turn(), "evidence", bundle, c.guide) for c in (now, styled))
    assert a[1:] == b[1:] and "BE FUNNY" not in a[0]
    assert b[0].replace("\n\n---\n\nBE FUNNY", "") == a[0]
    with pytest.raises(RuntimeError, match="style-guide.md"):
        runner.run_stage([turn()], BUNDLE, ["flash_lite_styled"], "evidence", "style", books(tmp_path), tmp_path, live=False)


def test_the_jokes_page_reaches_banter_turns_only(tmp_path):
    cfg, bundle = CONFIGS["flash_lite_jokes"], {**BUNDLE, "guides": {"jokes-guide.md": "BE FUNNY"}}
    banter, fact = turn(kind="BANTER"), turn(2, kind="FACT")
    assert (cfg.page_for(banter), cfg.page_for(fact)) == ("jokes-guide.md", "")
    b = books(tmp_path)
    b.approve("style", "owner", "ref")
    for _ in range(2):  # a second run accepts the turn that never had the page
        rows = runner.run_stage([banter, fact], bundle, [cfg.key], "evidence", "style", b, tmp_path, live=False)
    assert {r["turn"]: bool(r["guide"]) for r in rows} == {banter["id"]: True, fact["id"]: False}


def test_answers_under_an_edited_guide_are_not_passed_off_as_new(tmp_path):
    def run(page):
        b = books(tmp_path)
        b.approve("style", "owner", "ref")
        return runner.run_stage([turn()], {**BUNDLE, "guides": {"style-guide.md": page}}, ["flash_lite_styled"],
                                "evidence", "style", b, tmp_path, live=False)
    assert run("one")[0]["guide"] and len(run("one")) == 1
    with pytest.raises(RuntimeError, match="another version"):
        run("two")


@pytest.mark.parametrize("key,cls", [("helium", GeminiSession), ("luna", ResponsesSession), ("grok", XaiSession)])
def test_requests_carry_model_limit_and_key_only_in_the_header(key, cls):
    sent = {}

    class Client:
        def post(self, url, headers=None, json=None, timeout=None, **_):
            sent.update(url=url, headers=headers, body=json)
            raise RuntimeError("stop here")
    cfg = CONFIGS[key]
    s = cls(cfg, "SECRET", "sys", BUNDLE["tools"], request_settings(cfg, "unknown", False), Client())
    s.start(["hello"])
    with pytest.raises(Exception):
        s.send()
    assert sent["url"].split("/")[2] == {"helium": "generativelanguage.googleapis.com", "luna": "api.openai.com",
                                         "grok": "api.grok.com"}[key]
    whole = json.dumps(sent["body"])
    assert "SECRET" not in whole and "SECRET" not in sent["url"] and "SECRET" in str(sent["headers"])
    assert "5000" in whole and (cfg.model in whole or cfg.model in sent["url"])


def test_replay_never_gives_another_stocks_figures(tmp_path):
    r = Replay(turn()["recorded"], tmp_path)
    assert r.call("lookup_market_price", {"symbols": ["MU"]}) == "MU 800"
    assert "not_recorded" in r.call("lookup_market_price", {"symbols": ["NVDA"]})
    assert "not_recorded" in r.call("lookup_research", {"ticker": "MU"})
    sql = Replay([{"tool": "query_data", "args": {"sql": "SELECT 1"}, "result": "one"}], tmp_path)
    assert sql.call("query_data", {"sql": "select  1;"}) == "one"
    assert "not_recorded" in sql.call("query_data", {"sql": "select 2"})


def test_a_lookup_for_another_day_or_word_is_not_an_answer(tmp_path):
    r = Replay([{"tool": "lookup_earnings_slate", "args": {"date": "2026-12-01"}, "result": "slate"},
                {"tool": "search_chat_messages", "args": {"keyword": "nvda calls"}, "result": "chat"}], tmp_path)
    assert "not_recorded" in r.call("lookup_earnings_slate", {"date": "2026-12-09"})
    assert r.call("lookup_earnings_slate", {"date": "2026-12-01"}) == "slate"
    assert "not_recorded" in r.call("search_chat_messages", {"keyword": "tsla"})
    assert r.call("search_chat_messages", {"keyword": "NVDA"}) == "chat"


def test_ledger_lookups_keep_their_own_arguments(tmp_path):
    from model_eval.build import from_ledger
    sql = "SELECT author, COUNT(*) FROM chat_messages WHERE content LIKE '%bigger%' GROUP BY author ORDER BY 2"
    rec = from_ledger({
        "id": "20261220T150000123", "question": "q", "prompt": "p", "answer": "a", "blocks": ["LIVE PRICES ..."],
        "tool_trace": [{"tool": "lookup_market_price", "args": {"symbols": "['MU', 'NVDA']"}, "via": "prefetch"},
                       {"tool": "lookup_research", "args": {"ticker": "NVDA"}},
                       {"tool": "query_data", "args": {"sql": sql[:80]}}],
        "tools": [{"tool": "lookup_research", "result": {"notes": 1}}, {"tool": "query_data", "result": "rows"}],
        "prefetch": {"results": [["lookup_market_price", {"symbols": ["MU", "NVDA"]}, {"MU": 800}]]}}, None)
    r = Replay(rec["tools"], tmp_path)
    assert r.call("lookup_market_price", {"symbols": ["NVDA"]}) == '{"MU": 800}'
    assert "not_recorded" in r.call("lookup_research", {"ticker": "MU"})
    assert r.call("lookup_research", {"ticker": "NVDA"}) == '{"notes": 1}'
    assert r.call("query_data", {"sql": sql}) == "rows"
    assert rec["ts"] == "2026-12-20T15:00:00" and rec["complete"]


def test_prefetched_blocks_are_found_when_the_ledger_kept_no_results():
    # before 2026-12-16 only the blocks the model read were kept
    from discord_bot.ask_router import inject_text
    from model_eval.build import from_ledger
    ok = {"status": "ok", "symbol": "MU"}
    tools = ["lookup_ticker_snapshot", "ticker_news", "lookup_market_price"]
    rec = {"id": "20261209T150000123", "question": "q", "prompt": "p", "answer": "a",
           "tool_trace": [{"tool": t, "args": {"symbol": "MU"}, "status": "ok", "via": "prefetch"}
                          for t in [*tools, "ticker_primer"]],
           "blocks": [inject_text(t, ok) for t in tools] + ["[BUSINESS PRIMER, a stored description]\nSELLS: chips"]}
    got = from_ledger(rec, None)
    assert got["complete"] and [t["tool"] for t in got["tools"]] == [*tools, "ticker_primer"]
    rec["blocks"].pop()
    assert not from_ledger(rec, None)["complete"]
    rec["tool_trace"][-1]["status"] = "no_data"               # production shows no block for it
    assert from_ledger(rec, None)["complete"]


# ---- privacy -------------------------------------------------------------

PEOPLE = [{"ids": ["123456789012345678"], "names": ["Dale", "dale_t"], "always": ["Robbie", "robbie99"],
           "exact": ["RB"], "placed": ["Sam"], "handles": ["robbie99"], "not_before": ["Altman"]}]


def test_members_are_renamed_the_same_way_everywhere():
    c = Sanitizer(PEOPLE, {"Lakeside School": "a school"})
    out = c.text("Robbie (robbie99): hi <@123456789012345678> from Lakeside School\\nROBBIE again, a@b.com 415-555-0123 "
                 "https://x.com/a?s=tok")
    assert "obbie" not in out.lower() and "Lakeside" not in out and "123456789012345678" not in out
    assert out.startswith("Dale (dale_t): hi <@") and "[email]" in out and "[phone]" in out and "tok" not in out
    assert c.leaks(out) == []
    assert "lakeside" not in c.text("went to lakeside school") and c.leaks("Lakeside school")


def test_a_one_letter_member_is_renamed_as_the_author_of_a_stored_message():
    c = Sanitizer([{"ids": [], "names": ["Quill", "quill_7"], "placed": ["G"]}])
    row = json.dumps({"author": "G", "content": "3G and G-7", "slot": "G"})
    nested = json.dumps({"result": row})
    assert c.text('sold after G"') == 'sold after G"' and c.leaks(json.dumps("what did you hear from G")) == []
    assert c.text(row) == row.replace('"author": "G"', '"author": "Quill"')
    assert '\\"author\\": \\"Quill\\"' in c.text(nested) and '\\"slot\\": \\"G\\"' in c.text(nested)


def test_ordinary_words_and_public_names_stay():
    c = Sanitizer(PEOPLE)
    assert c.text("Sam Altman met Robbie Altman") == "Sam Altman met Robbie Altman"
    assert c.text("Sam: yo") == "Dale: yo"
    assert c.text("RBLX and rb") == "RBLX and rb"
    assert c.leaks("yo Robbie") == ["name Robbie"]


# ---- blinding, grading, the decision --------------------------------------

def finished(tmp_path, n=3):
    turns = [turn(i, wants_chart=i == 1) for i in range(1, n + 1)]
    rows = []
    for t in turns:
        for k in MODELS:
            rows.append({"turn": t["id"], "config": k, "model": CONFIGS[k].model, "text": f"reply {t['id']} {len(k)}{k[0]}",
                         "status": "ok", "chart": "", "usd": 0.01, "seconds": 1.0, "retries": 0, "tools": [], "kind": "fake",
                         "usage": {"input": 1, "cached": 0, "cache_write": 0, "output": 1, "thinking": 0}})
    return turns, rows


def test_the_grader_never_sees_a_model_name(tmp_path):
    turns, rows = finished(tmp_path)
    out = tmp_path / "judge"
    assert judge.make_packets(turns, rows, tmp_path, out, "evidence") == 6
    seen = "\n".join(p.read_text(encoding="utf-8") for p in out.rglob("*") if p.is_file())
    for c in CONFIGS.values():
        assert c.key not in seen and c.model not in seen and c.label not in seen
    key = json.loads(judge.key_file(out).read_text())
    assert not judge.key_file(out).is_relative_to(out)
    one, two = key["q01-1"]["letters"], key["q01-2"]["letters"]
    assert list(one.values()) == list(two.values())[::-1]
    assert len({k["letters"]["A"] for k in key.values()}) > 1


def test_verdicts_are_checked():
    good = {"areas": {k: 7 for k in OVERALL_WEIGHTS}, "rubric": {k: 7 for k in RUBRICS["social"]}, "satisfactory": True}
    v = {"replies": {"A": good, "B": {**good, "areas": {**good["areas"], "charting": None}}}, "ranking": ["A", "B"]}
    out = judge.read_verdict(json.dumps(v), ["A", "B"], "social")
    assert out["replies"]["A"]["areas"]["charting"] is None            # an area counts for all or for none
    for bad in ({**v, "ranking": ["A"]}, {**v, "replies": {"A": good, "B": {**good, "rubric": {}}}}, {**v, "replies": {"A": good}},
                {**v, "replies": {"A": good, "B": {**good, "rubric": {"intent": 40}}}}):
        with pytest.raises(ValueError):
            judge.read_verdict(json.dumps(bad), ["A", "B"], "social")


def test_missing_areas_are_scaled_out():
    assert judge.weighted({"financial": None, "humor": 8, "room": 6}, OVERALL_WEIGHTS) == 70


def test_whole_path_to_the_report(tmp_path):
    turns, rows = finished(tmp_path)
    out = tmp_path / "judge"
    judge.make_packets(turns, rows, tmp_path, out, "evidence")
    done, errors = judge.grade(out, judge.fake_judge)
    assert done == 6 and errors == {}
    graded = judge.combine(out)
    page = report.build([{**t, "question": "</script><b>x"} for t in turns], rows, graded, 0.15, 10, tmp_path, "evidence")
    assert "/*DATA*/" not in page and "</script><b>" not in page and "http" not in page.split("const D=")[0]


def test_file_verdicts_name_their_packet_and_a_bad_one_is_listed(tmp_path):
    turns, rows = finished(tmp_path, 2)
    out = tmp_path / "judge"
    judge.make_packets(turns, rows, tmp_path, out, "tools")
    (out / "raw").mkdir()
    for d in (out / "packets").iterdir():
        v = json.loads(judge.fake_judge(d, "", ""))
        assert judge.stamp(d) in (d / "BRIEF.md").read_text(encoding="utf-8")
        (out / "raw" / f"{d.name}.json").write_text(json.dumps({**v, "packet": judge.stamp(d)}))
    (out / "raw" / "q02-2.json").write_text(json.dumps({"replies": {a: None for a in "ABCDE"}, "ranking": list("ABCDE"),
                                                        "packet": judge.stamp(out / "packets" / "q02-2")}))
    done, errors = judge.grade(out, judge.from_file)
    assert done == 3 and list(errors) == ["q02-2"]
    rows[0]["text"] = "a retried call now has an answer"
    judge.make_packets(turns, rows, tmp_path, out, "tools")
    assert "q01" not in judge.combine(out)
    assert "earlier version" in judge.grade(out, judge.from_file)[1]["q01-1"]


def test_an_outage_is_not_graded(tmp_path):
    turns, rows = finished(tmp_path, 1)
    rows[1]["status"] = "failed"
    judge.make_packets(turns, rows, tmp_path, tmp_path / "judge", "evidence")
    key = json.loads(judge.key_file(tmp_path / "judge").read_text())
    assert rows[1]["config"] not in key["q01-1"]["letters"].values()
    assert score.summary(turns, rows, {})[rows[1]["config"]]["broken"] == 1


def test_the_reason_names_the_right_answer():
    assert judge._names("Reply A was closest. A roast from Reply B.", {"A": "grok", "B": "luna"}) == \
        "Answer {grok} was closest. A roast from Answer {luna}."


def test_a_changed_packet_loses_its_old_verdict(tmp_path):
    turns, rows = finished(tmp_path, 1)
    out = tmp_path / "judge"
    judge.make_packets(turns, rows, tmp_path, out, "evidence")
    judge.grade(out, judge.fake_judge)
    rows[0]["text"] = "another reply"
    judge.make_packets(turns, rows, tmp_path, out, "evidence")
    done, errors = judge.grade(out, judge.from_file)
    assert done == 0 and len(errors) == 2 and judge.combine(out) == {}


def graded_as(n, **by):
    """`by`: config -> (factual score, social score)."""
    turns = [turn(i, rubric="factual" if i % 2 else "social") for i in range(1, n + 1)]
    g = {t["id"]: {"configs": {k: {"rubric": v[t["rubric"] == "social"], "faults": []} for k, v in by.items()}}
         for t in turns}
    return turns, g


def ruling(n=40, cost=1.0, **by):
    turns, g = graded_as(n, **by)
    stats = {k: {"usd_per_good": cost if k != INCUMBENT else 1.0, "refused": 0, "faults": {"refusal": 0}} for k in by}
    return score.decide(turns, g, stats)["helium"]["line"]


@pytest.mark.parametrize("helium,cost,says", [
    ((70, 50), 0.1, "personality"), ((90, 50), 1, "research questions only"), ((90, 90), 5, "better on both"),
    ((70, 90), 5, "more enjoyable"), ((90, 70), 5, "smarter"), ((70, 70), 0.5, "less money"),
    ((71, 71), 1.0, "no meaningful"), ((50, 90), 1, "weaker on facts")])
def test_the_owners_decision_rules(helium, cost, says):
    assert says in ruling(cost=cost, **{INCUMBENT: (70, 70), "helium": helium})


def test_few_questions_give_no_conclusion():
    assert "Too few" in ruling(n=10, **{INCUMBENT: (70, 70), "helium": (100, 100)})


def test_chosen_questions_replace_the_stages_own_set(monkeypatch, tmp_path):
    from model_eval import __main__ as cli
    seen = {}
    monkeypatch.setattr(cli.build, "load", lambda data: ([turn(i, calibration=i < 3) for i in range(1, 6)], BUNDLE))
    monkeypatch.setattr(cli.runner, "run_stage",
                        lambda turns, *a: seen.update(ids=[t["id"] for t in turns], stage=a[3]) or [])
    args = ["run", "--data", str(tmp_path), "--models", "helium"]
    assert cli.main([*args, "--questions", "q04,q02"]) == 0
    assert seen == {"ids": ["q02", "q04"], "stage": "calibration"}
    cli.main(args)
    assert seen["ids"] == ["q01", "q02"]
    for bad in (["--questions", "q02,q99"], ["--stage", "style"]):
        with pytest.raises(SystemExit):
            cli.main([*args, *bad])


def test_a_run_of_other_questions_keeps_an_earlier_failure(tmp_path):
    failed = {"turn": "q09", "config": "luna", "status": "failed", "kind": "fake", "usd": 0.0}
    (tmp_path / "results-evidence.jsonl").write_text(json.dumps(failed) + "\n")
    rows = runner.run_stage([turn(1)], BUNDLE, ["luna"], "evidence", "calibration",
                            books(tmp_path), tmp_path, live=False)
    assert [r["turn"] for r in rows] == ["q09", "q01"]


def test_a_report_covers_one_set_of_questions(monkeypatch, tmp_path):
    from model_eval import __main__ as cli
    got = {}
    monkeypatch.setattr(cli.build, "load", lambda data: ([turn(i) for i in range(1, 4)], BUNDLE))
    monkeypatch.setattr(cli.runner, "load_results", lambda p: [{"turn": f"q{i:02d}", "config": INCUMBENT} for i in (1, 2, 3)])
    monkeypatch.setattr(cli.judge, "combine", lambda out: {"q01": {}, "q03": {}})
    monkeypatch.setattr(cli.report, "build", lambda turns, rows, graded, *a: got.update(
        rows=[r["turn"] for r in rows], graded=list(graded)) or "")
    runs = tmp_path / "runs" / "fake-calibration"
    runs.mkdir(parents=True)
    (runs / "judge-evidence-key.json").write_text("{}")
    cli.main(["report", "--data", str(tmp_path), "--questions", "q01,q02"])
    assert got == {"rows": ["q01", "q02"], "graded": ["q01"]}
