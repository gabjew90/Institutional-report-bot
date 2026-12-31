"""Every Gemini call lands in gemini_calls with its caller (2026-09-29).
Before this only the PDF pipeline recorded tokens."""
import asyncio
from types import SimpleNamespace

import pytest

import db
from ai_analysis import usage_ledger as L


class _Usage(SimpleNamespace):
    pass


def _resp(prompt=1000, out=100, thoughts=0, cached=0):
    return SimpleNamespace(usage_metadata=_Usage(
        prompt_token_count=prompt, candidates_token_count=out,
        thoughts_token_count=thoughts, cached_content_token_count=cached),
        text="ok")


class _FakeModels:
    def __init__(self, resp):
        self.resp = resp
        self.calls = []

    def generate_content(self, *a, **k):
        self.calls.append((a, k))
        return self.resp


class _FakeAsyncModels(_FakeModels):
    async def generate_content(self, *a, **k):
        self.calls.append((a, k))
        return self.resp


def _fake_client(resp):
    return SimpleNamespace(models=_FakeModels(resp),
                           aio=SimpleNamespace(models=_FakeAsyncModels(resp)))


def _fresh():
    db.reset_connections()
    conn = db.get_connection()
    conn.execute("DELETE FROM gemini_calls")
    conn.commit()
    return conn


def test_async_and_sync_calls_are_recorded_under_the_caller():
    conn = _fresh()
    c = L.instrument(_fake_client(_resp(1000, 100, thoughts=50)), "ask")
    out = asyncio.run(c.aio.models.generate_content(model="gemini-3.5-flash-lite", contents="q"))
    assert out.text == "ok"
    c.models.generate_content("gemini-3.1-flash-lite", contents="q")
    rows = conn.execute(
        "SELECT caller, model, input_tokens, output_tokens, thinking_tokens "
        "FROM gemini_calls ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [
        ("ask", "gemini-3.5-flash-lite", 1000, 150, 50),
        ("ask", "gemini-3.1-flash-lite", 1000, 150, 50),
    ]


def test_as_caller_narrows_the_label_sync_and_async():
    conn = _fresh()
    c = L.instrument(_fake_client(_resp()), "pdf_analysis")

    async def go():
        async with L.as_caller("pdf_triage"):
            await c.aio.models.generate_content(model="m", contents="q")
        await c.aio.models.generate_content(model="m", contents="q")
    asyncio.run(go())
    with L.as_caller("pdf_deep"):
        c.models.generate_content(model="m", contents="q")
    callers = [r[0] for r in conn.execute("SELECT caller FROM gemini_calls ORDER BY id")]
    assert callers == ["pdf_triage", "pdf_analysis", "pdf_deep"]


def test_a_response_without_usage_is_not_recorded_and_never_raises():
    conn = _fresh()
    c = L.instrument(_fake_client(SimpleNamespace(text="x")), "ask")
    assert c.models.generate_content(model="m", contents="q").text == "x"
    assert conn.execute("SELECT COUNT(*) FROM gemini_calls").fetchone()[0] == 0
    # a ledger failure must not fail the call
    import unittest.mock as um
    with um.patch.object(db, "record_gemini_call", side_effect=RuntimeError("db down")):
        c2 = L.instrument(_fake_client(_resp()), "ask")
        assert c2.models.generate_content(model="m", contents="q").text == "ok"


def test_spend_is_priced_per_model_and_sorted():
    _fresh()
    db.record_gemini_call(caller="ask", model="gemini-3.5-flash-lite",
                          input_tokens=2_000_000, output_tokens=100_000)
    db.record_gemini_call(caller="pdf_deep", model="gemini-3.1-flash-lite",
                          input_tokens=4_000_000, output_tokens=200_000)
    db.record_gemini_call(caller="pdf_deep", model="gemini-3.1-flash-lite-preview",
                          input_tokens=0, output_tokens=0)
    spend = db.gemini_spend(days=7)
    assert [s["caller"] for s in spend] == ["pdf_deep", "ask"]
    pdf, ask = spend
    assert abs(pdf["usd"] - (4 * 0.25 + 0.2 * 1.50)) < 1e-9 and pdf["calls"] == 2
    assert abs(ask["usd"] - (2 * 0.30 + 0.1 * 2.50)) < 1e-9
    assert pdf["models"] == ["gemini-3.1-flash-lite", "gemini-3.1-flash-lite-preview"]


def test_unknown_models_price_at_the_default():
    assert L.price_per_m("gemini-9-ultra") == L._DEFAULT_PRICE
    assert L.cost_usd("gemini-3.5-flash-lite", 1_000_000, 0) == 0.30


def test_the_judge_model_is_priced_and_its_rate_doubles_in_2027():
    # Google's pricing page, read 2026-12-10: $0.75 / $3.75 through
    # 2026-12-31, $1.50 / $7.50 from 2027-01-01
    assert L.price_per_m("gemini-3.8-flash") == (0.75, 3.75)
    assert L.price_per_m("gemini-3.8-flash", "2026-12-31") == (0.75, 3.75)
    assert L.price_per_m("gemini-3.8-flash", "2027-01-01") == (1.50, 7.50)
    assert L.price_per_m("gemini-3.8-flash-preview", "2027-03-02 04:20:00") == (1.50, 7.50)
    assert L.cost_usd("gemini-3.8-flash", 1_000_000, 1_000_000, "2027-01-05") == 9.0
    # a model with no dated change keeps its rate, and the default has none
    assert L.price_per_m("gemini-3.5-flash-lite", "2027-06-01") == (0.30, 2.50)
    assert L.price_per_m("gemini-9-ultra", "2027-06-01") == L._DEFAULT_PRICE


def test_a_lite_model_is_never_priced_as_its_larger_sibling(monkeypatch):
    monkeypatch.setitem(L.PRICES_PER_M, "gemini-3.8-flash-lite", (0.10, 0.40))
    assert L.price_per_m("gemini-3.8-flash-lite") == (0.10, 0.40)
    assert L.price_per_m("gemini-3.8-flash-lite", "2027-02-01") == (0.10, 0.40)
    assert L.price_per_m("gemini-3.8-flash") == (0.75, 3.75)


def test_spend_prices_each_day_at_that_days_rate():
    conn = _fresh()
    for stamp in ("2026-12-31 23:30:00", "2027-01-01 00:30:00"):
        rid = db.record_gemini_call(caller="ask_outcome", model="gemini-3.8-flash",
                                    input_tokens=1_000_000, output_tokens=1_000_000)
        conn.execute("UPDATE gemini_calls SET called_at = ? WHERE id = ?", (stamp, rid))
    conn.commit()
    (row,) = db.gemini_spend(days=100_000)
    assert row["caller"] == "ask_outcome" and row["calls"] == 2
    # the last day of the introductory rate, then the first day of the new one
    assert abs(row["usd"] - ((0.75 + 3.75) + (1.50 + 7.50))) < 1e-9


# ---- deprecated request parameters (Google notice, 2026-10-06) ----

from google.genai import types as _t

from ai_analysis import usage_ledger as _UL


def _cfg():
    return _t.GenerateContentConfig(
        temperature=0.3, top_p=0.9, max_output_tokens=500,
        system_instruction="sys",
        thinking_config=_t.ThinkingConfig(thinking_budget=2000))


def test_models_that_honour_sampling_get_requests_unchanged():
    for model in ("gemini-3.1-flash-lite", "gemini-2.5-flash", "some-other-model"):
        cfg = _cfg()
        assert _UL.modernize_config(model, cfg) is cfg


def test_3_5_loses_the_fields_it_ignores_and_keeps_its_budget():
    """Google's page for 3.5 Flash-Lite: in-range sampling values are ignored
    with a 200 and no warning (read 2026-12-30)."""
    for model in ("gemini-3.5-flash-lite", "models/gemini-3.5-flash-lite"):
        out = _UL.modernize_config(model, _cfg())
        assert out.temperature is None and out.top_p is None
        assert out.thinking_config.thinking_budget == 2000
        assert out.thinking_config.thinking_level is None and out.max_output_tokens == 500


def test_newer_models_lose_sampling_and_get_a_level():
    assert _UL.modernize_config("gemini-flash-latest", _cfg()).temperature is None
    out = _UL.modernize_config("gemini-3.8-flash", _cfg())
    assert out.temperature is None and out.top_p is None
    assert out.max_output_tokens == 500 and out.system_instruction == "sys"
    assert out.thinking_config.thinking_budget is None
    assert out.thinking_config.thinking_level == _t.ThinkingLevel.MEDIUM


def test_dict_configs_are_adapted_too():
    out = _UL.modernize_config("gemini-4.0-flash", {
        "temperature": 0.7, "thinking_config": {"thinking_budget": 256}, "max_output_tokens": 9})
    assert out == {"thinking_config": {"thinking_level": "LOW"}, "max_output_tokens": 9}


def test_budget_to_level():
    assert [_UL.level_for_budget(b) for b in (None, -1, 0, 256, 1024, 2000, 9000)] == \
        [None, None, "MINIMAL", "LOW", "LOW", "MEDIUM", "HIGH"]


def test_an_existing_level_is_kept():
    cfg = _t.GenerateContentConfig(temperature=0.1,
                                   thinking_config=_t.ThinkingConfig(thinking_level="MINIMAL"))
    out = _UL.modernize_config("gemini-3.8-flash", cfg)
    assert out.temperature is None
    assert out.thinking_config.thinking_level == _t.ThinkingLevel.MINIMAL


def test_the_wrapper_adapts_what_it_sends():
    import asyncio
    from types import SimpleNamespace
    sent = []

    async def agen(*a, **kw):
        sent.append(kw["config"])
        return SimpleNamespace(usage_metadata=None)

    def gen(*a, **kw):
        sent.append(a[2])
        return SimpleNamespace(usage_metadata=None)

    client = SimpleNamespace(models=SimpleNamespace(generate_content=gen),
                             aio=SimpleNamespace(models=SimpleNamespace(generate_content=agen)))
    _UL.instrument(client, "test")
    asyncio.run(client.aio.models.generate_content(model="gemini-3.8-flash", contents="x", config=_cfg()))
    client.models.generate_content("gemini-3.5-flash-lite", "x", _cfg())
    assert sent[0].temperature is None and sent[0].thinking_config.thinking_level is not None
    # 3.5 ignores the sampling fields and still takes a budget (2026-12-30)
    assert sent[1].temperature is None and sent[1].thinking_config.thinking_budget == 2000


def test_calls_made_outside_the_bot_are_in_the_spend_report(tmp_path, monkeypatch):
    """A probe is a second process: it may not write the live database, and
    its spend was in no record (2026-12-16)."""
    from types import SimpleNamespace as NS
    side = tmp_path / "gemini-side-calls.jsonl"
    monkeypatch.setattr(L, "side_file_path", lambda: side)
    monkeypatch.setattr(L, "_side_file", None)
    monkeypatch.setattr(db, "record_gemini_call", lambda **k: pytest.fail("a probe wrote the database"))
    L.use_side_file()
    reply = NS(usage_metadata=NS(prompt_token_count=1_000_000, candidates_token_count=100_000,
                                 thoughts_token_count=0, cached_content_token_count=0))
    L.record("probe_x", "gemini-3.5-flash-lite", reply)
    side.open("a").write('not json\n{"called_at": "2020-01-01 00:00:00", "caller": "probe_x"}\n')
    (row,) = [r for r in db.gemini_spend(days=7) if r["caller"] == "probe_x"]
    assert row["calls"] == 1 and round(row["usd"], 2) == 0.55


def test_embeddings_are_recorded_with_an_estimated_count(monkeypatch):
    rows = []
    monkeypatch.setattr(L, "_side_file", None)
    monkeypatch.setattr(db, "record_gemini_call", lambda **k: rows.append(k))
    L.record_embedding("pulse_embeddings", "gemini-embedding-001", ["a" * 400, "b" * 400])
    assert rows[0]["input_tokens"] == 200 and rows[0]["ref"] == "estimated"
    assert L.cost_usd("gemini-embedding-001", 1_000_000, 0) == 0.15


def test_no_call_site_builds_a_client_the_ledger_does_not_see():
    import pathlib
    import re
    import subprocess
    root = pathlib.Path(__file__).resolve().parent.parent
    files = subprocess.run(["git", "ls-files", "*.py"], cwd=root, capture_output=True, text=True).stdout.split()
    assert "chat_ingestion/ocr.py" in files
    way_in = re.compile(r"\bgenai\.Client\(|(?<!discord\.)\bClient\(api_key|generativelanguage\.googleapis")
    # model_eval is offline, has its own key and its own spend ledger, and
    # tests/test_model_eval.py holds that nothing in the bot imports it
    bare = [f"{f}:{n}" for f in files if f != "ai_analysis/usage_ledger.py"
            and not f.startswith(("tests/", "model_eval/"))
            for n, line in enumerate((root / f).read_text(encoding="utf-8").splitlines(), 1) if way_in.search(line)]
    assert not bare, bare


def test_a_script_beside_the_bot_is_counted_as_development_without_asking(tmp_path, monkeypatch):
    side = tmp_path / "side.jsonl"
    monkeypatch.setattr(L, "side_file_path", lambda: side)
    monkeypatch.setattr(L, "_side_file", None)

    def refused(**k):
        raise db.LiveDatabaseError("the bot owns it")
    monkeypatch.setattr(db, "record_gemini_call", refused)
    L.record("pdf_deep", "gemini-3.1-flash-lite", _resp(prompt=1_000_000, out=0))
    rows = [r for r in db.gemini_spend(days=7) if r["development"]]
    assert [(r["caller"], r["calls"]) for r in rows] == [("pdf_deep", 1)]


def test_the_nightly_cost_lines_split_production_from_tests_by_utc_day(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    import json
    conn = _fresh()
    today = datetime.now(timezone.utc).date()
    day = [(today - timedelta(days=n)).isoformat() for n in range(12)]
    m = "gemini-3.1-flash-lite"
    for d, caller, tin in ((day[0], "ask", 9_000_000), (day[1], "ask", 4_000_000),
                           (day[1], "chat_ocr", 2_000_000), (day[9], "ask", 400_000),
                           (day[10], "ask", 8_000_000)):
        conn.execute("INSERT INTO gemini_calls (caller, model, input_tokens, output_tokens, called_at) "
                     "VALUES (?, ?, ?, 0, ?)", (caller, m, tin, f"{d} 23:59:59"))
    conn.commit()
    side = tmp_path / "side.jsonl"
    side.write_text(json.dumps({"called_at": f"{day[2]} 00:00:00", "caller": "probe", "model": m,
                                "input_tokens": 4_000_000, "output_tokens": 0}) + "\n"
                    + json.dumps({"called_at": f"{day[0]} 00:00:01", "caller": "probe", "model": m,
                                  "input_tokens": 4_000_000, "output_tokens": 0}) + "\n", encoding="utf-8")
    monkeypatch.setattr(L, "side_file_path", lambda: side)
    lines = db.cost_report_lines()
    assert len(lines) == 10 and all(x.startswith("cost report | ") for x in lines)
    assert lines[8] == f"cost report | {day[1]} | production $1.50 | tests $0.00 | ask $1.00, chat_ocr $0.50"
    assert lines[7] == f"cost report | {day[2]} | production $0.00 | tests $1.00 | test:probe $1.00"
    assert lines[6].endswith("| nothing over a cent")
    assert lines[0].startswith(f"cost report | {day[9]} | production $0.10")
    # the month so far ends yesterday and holds no day of another month
    month = day[1][:8] + "01"
    prod = sum(u for d, u in ((day[1], 1.5), (day[9], 0.1), (day[10], 2.0)) if d >= month)
    tests = 1.0 if day[2] >= month else 0.0
    assert lines[9] == f"cost report | {month} to {day[1]} | production ${prod:.2f} | tests ${tests:.2f}"


def test_the_nightly_outcome_job_writes_the_cost_lines(monkeypatch):
    from discord_bot import room_outcome
    from scheduler import jobs
    seen = []

    async def ran():
        return {"judged": 0}

    async def quiet():
        pass
    monkeypatch.setattr(room_outcome, "run", ran)
    monkeypatch.setattr(jobs, "_log_room_outcome_report", quiet)
    monkeypatch.setattr(jobs.log, "info", lambda m, *a: seen.append(str(m)))
    monkeypatch.setattr(db, "cost_report_lines", lambda: ["cost report | x"])
    asyncio.run(jobs._ask_outcome_read_job(report=False))
    assert "cost report | x" not in seen
    asyncio.run(jobs._ask_outcome_read_job(report=True))
    assert "cost report | x" in seen
