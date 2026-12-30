"""What one /ask turn used, call by call (2026-12-30).

The failed chart of 2026-12-29 ended on MAX_TOKENS and nothing on file said
how much of it was thinking: the ledger's rows did not name the turn, and the
turn's own tally left thinking out."""
import asyncio
import re
from types import SimpleNamespace as NS

import pytest
from google.genai import types

import db
from ai_analysis import usage_ledger as UL
from discord_bot import bot as B


def _resp(prompt=1000, out=50, thoughts=0, finish="STOP", tool=0):
    return NS(usage_metadata=NS(prompt_token_count=prompt, candidates_token_count=out,
                                thoughts_token_count=thoughts, cached_content_token_count=0,
                                tool_use_prompt_token_count=tool),
              candidates=[NS(finish_reason=NS(name=finish))])


@pytest.fixture
def rows(monkeypatch):
    out = []
    monkeypatch.setattr(db, "record_gemini_call", lambda **k: out.append(k))
    return out


def _client(resp, caller="ask"):
    async def gen(*a, **k):
        return resp
    return UL.instrument(NS(aio=NS(models=NS(generate_content=gen))), caller)


def test_every_call_of_a_turn_is_kept_and_its_row_names_the_turn(rows):
    async def ask():
        turn = UL.begin_turn()
        cfg = types.GenerateContentConfig(
            max_output_tokens=5000, thinking_config=types.ThinkingConfig(thinking_budget=2000))
        await _client(_resp(17000, 3100, 1900, "MAX_TOKENS", tool=400)).aio.models.generate_content(
            model="gemini-3.5-flash-lite", contents="q", config=cfg)
        # a helper started as its own task, the way phase 0 starts the reading
        await asyncio.create_task(_client(_resp(900, 40), "ask_request").aio.models.generate_content(
            model="gemini-3.5-flash-lite", contents="q", config=None))
        return turn

    turn = asyncio.run(ask())
    first, helper = turn.calls
    assert (first["thinking"], first["output"], first["tool_input"]) == (1900, 3100, 400)
    assert (first["finish"], first["thinking_budget"], first["max_output"]) == ("MAX_TOKENS", 2000, 5000)
    assert helper["caller"] == "ask_request" and helper["max_output"] is None
    assert {r["ref"] for r in rows} == {turn.id}
    # Google bills what its tools fed back as input
    assert rows[0]["input_tokens"] == 17400
    line = turn.summary()
    assert "17,000 in, 1,900 thinking, 3,100 out (MAX_TOKENS)" in line
    assert "helper calls 1: 900 in, 40 out" in line


def test_a_call_outside_a_turn_has_no_turn(rows):
    async def other():
        await _client(_resp(), "pdf_triage").aio.models.generate_content(model="m", contents="q")
    asyncio.run(other())
    assert rows[0]["ref"] is None and UL.current_turn() is None


def test_two_turns_at_once_do_not_mix(rows):
    async def ask(n):
        turn = UL.begin_turn()
        await asyncio.sleep(0)
        await _client(_resp(prompt=n)).aio.models.generate_content(model="m", contents="q")
        return turn

    async def both():
        return await asyncio.gather(ask(1), ask(2))
    a, b = asyncio.run(both())
    assert [c["input"] for c in a.calls] == [1] and [c["input"] for c in b.calls] == [2]


def test_the_budget_tally_counts_thinking():
    t = B._RetryTally()
    t(_resp(1000, 50, 700))
    assert t.total == 1750 and t.calls == 1
    t(NS(usage_metadata=None))
    assert t.calls == 1
    src = B._ask_pipeline_source()
    assert "candidates_token_count or 0)\n            )" not in src
    assert src.count("_ask_actual_total += _total_tokens(") == 2


def test_the_ask_log_carries_the_line_on_a_failed_turn_too(tmp_path, monkeypatch):
    from config import settings
    monkeypatch.setattr(settings, "pdf_download_dir", str(tmp_path / "pdfs"))
    who = dict(asker_display_name="a", asker_username="a", channel_name="general", question="q")
    path = db.append_ask_interaction(**who, answer="(failed: X)", interaction_type="failed",
                                     meta={"tokens": "id 1 · answer calls 1: 5 in"})
    db.append_ask_interaction(**who, answer="fine", meta={"route": "WEB", "kind": "FACT",
                                                          "tokens": "id 2 · answer calls 1: 6 in"})
    text = open(path, encoding="utf-8").read()
    failed, fine = re.split(r"^## ", text, flags=re.M)[1:]
    assert "**Tokens:** id 1" in failed and "**Route:**" not in failed
    assert "**Route:**" in fine and "**Tokens:** id 2" in fine
    from scripts.ask_scoreboard import parse_entry
    e = parse_entry("2026-12-30 00:00:00", fine)
    assert e["route"] == "WEB" and e["question"] == "q" and e["answer"].startswith("fine")
