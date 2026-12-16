"""The replay of past questions (scripts/ask_replay.py, 2026-12-16)."""
import base64
import gzip
import inspect
import json
import re
import sqlite3

from discord_bot import ask_router as R
from scripts import ask_replay as P

QUOTE = {"status": "ok", "session": "OPEN", "quotes": [
    {"symbol": "NVDA", "price": 180.0, "change_pct": 1.5, "prev_close": 177.3, "data_freshness": "live"}]}


def _turn(question, shape, results, **route):
    return {"id": "20261217T150000000", "question": question, "code_lines": [], "request": None, "prefetch": {
        "at": "2026-12-17T10:00:00-05:00", "fresh": None, "results": results,
        "route": {"shape": shape, "reason": "", "asked": [], "about_asker": False, "follow_up": "", "reask": "", **route}}}


def test_a_question_gets_the_plan_the_bot_would_make():
    got = P.plan({"q": "what's nvda at", "channel": "general", "named": False, "reading": None, "turn": None})
    want = R.classify("what's nvda at", fantasy_enabled=True, channel_name="general")
    assert got["shape"] == want.shape and got["tickers"] == ["NVDA"]


def test_the_posted_lines_are_built_again_from_the_stored_data():
    got = P.lines(_turn("what's nvda at", R.PRICE, [[R.T_PRICE, {"symbols": ["NVDA"]}, QUOTE]]))
    assert any("NVDA" in ln and "180.00" in ln for ln in got), got


def test_a_changed_plan_and_a_changed_line_are_each_a_difference():
    before = {"plans": {"1": {"at": "t", "q": "a", "plan": {"shape": "x"}}, "2": {"at": "t", "q": "b", "plan": {}}},
              "lines": {"9": {"q": "c", "lines": ["one"], "posted": []}}}
    after = json.loads(json.dumps(before))
    assert P.changes(before, after) == []
    after["plans"]["1"]["plan"] = {"shape": "y"}
    after["lines"]["9"]["lines"] = ["two"]
    assert [c.split("]")[0] for c in P.changes(before, after)] == ["[plan", "[lines"]


def test_the_worker_export_reads_back(tmp_path):
    data = {"questions": [], "turns": []}
    blob = base64.b64encode(gzip.compress(json.dumps(data).encode())).decode()
    (tmp_path / "in.b64").write_text(f"Using SSH key\nB64START\n{blob}\nB64END\n")
    assert P.load(str(tmp_path / "in.b64")) == data


def test_the_export_gives_a_reply_its_parents_record(tmp_path):
    db = tmp_path / "r.db"
    con = sqlite3.connect(db)
    con.executescript("CREATE TABLE user_profiles (user_id, username, display_name);"
                      "CREATE TABLE chat_messages (channel_id, channel_name);"
                      "CREATE TABLE ask_bot_answers (id INTEGER PRIMARY KEY, answered_at, channel_id, question, answer, turn_json);"
                      "INSERT INTO chat_messages VALUES (7, 'general');")
    parent = "NVDA last traded at 180 dollars, up on the day."
    for q, a, turn in (("nvda?", parent, '{"tickers": ["NVDA"]}'),
                       (f'[MESSAGE BEING REPLIED TO \u2014 from omniwiz \u2014 user_id 1]\n"{parent}"\n\n[Al\'s message to you]\nwhy', "x", None)):
        con.execute("INSERT INTO ask_bot_answers (answered_at, channel_id, question, answer, turn_json) "
                    "VALUES (datetime('now'), 7, ?, ?, ?)", (q, a, turn))
    con.commit()
    con.close()
    out = P.export(str(db), str(tmp_path / "none"), 2)["questions"]
    assert [q["channel"] for q in out] == ["general", "general"]
    assert out[1]["turn"] == {"tickers": ["NVDA"]}


def test_phase_two_and_the_replay_hand_the_renderers_the_same_fields():
    """The replay copies phase 2's context: a field added there and not here
    would make every later comparison blind to it."""
    from discord_bot import bot
    live = bot._ask_pipeline_source().split("_ab_ctx = {", 1)[1].split("for (_pf_tool", 1)[0]
    copy = inspect.getsource(P.lines).split("ctx = {", 1)[1].split("out: list", 1)[0]
    keys = lambda s: set(re.findall(r'"([a-z_]+)":', s))     # noqa: E731
    assert keys(live) == keys(copy)
    assert "\"prefetch\": _ask_meta.get(\"prefetch\")" in bot._ask_pipeline_source()
