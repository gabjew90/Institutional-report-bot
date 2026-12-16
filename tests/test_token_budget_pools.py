"""/ask has its own token budget pool (2026-10-27): a PDF backlog used
the shared 4M by 1:06 PM PT and every /ask after it was refused."""
import inspect

import pytest

from ai_analysis import token_budget as TB


def test_pdf_spend_does_not_block_ask(monkeypatch):
    monkeypatch.setenv("GEMINI_DAILY_TOKEN_BUDGET", "1000")
    monkeypatch.setenv("GEMINI_ASK_DAILY_TOKEN_BUDGET", "500")
    monkeypatch.setattr(TB.TokenBudget, "_log_budget_event", lambda *a, **k: None)
    TB.reset_for_tests()
    try:
        TB.get_budget().reserve_or_raise(estimated_tokens=900, caller="pdf_deep_analysis")
        with pytest.raises(TB.BudgetExceeded):
            TB.get_budget().reserve_or_raise(estimated_tokens=200, caller="pdf_deep_analysis")
        TB.get_budget("ask").reserve_or_raise(estimated_tokens=400, caller="ask:q")
        assert TB.get_budget("ask").daily_budget == 500
        assert TB.get_budget("ask") is TB.get_budget("ask")
        with pytest.raises(ValueError):
            TB.get_budget("pulse")
    finally:
        TB.reset_for_tests()


def test_ask_reserves_and_reconciles_in_its_own_pool():
    from discord_bot import bot
    src = bot._ask_pipeline_source()
    assert 'get_budget("ask").reserve_or_raise(' in src
    assert 'get_budget("ask").record_actual(' in src
    assert "get_budget()." not in src
    from ai_analysis import analyzer
    assert "get_budget()." in inspect.getsource(analyzer)


def test_exhausted_leaves_headroom(monkeypatch):
    monkeypatch.setenv("GEMINI_DAILY_TOKEN_BUDGET", "100000")
    monkeypatch.setattr(TB.TokenBudget, "_log_budget_event", lambda *a, **k: None)
    TB.reset_for_tests()
    try:
        b = TB.get_budget()
        assert not b.exhausted()
        b.reserve_or_raise(estimated_tokens=85_000, caller="pdf")
        assert b.exhausted() and not TB.get_budget("ask").exhausted()
    finally:
        TB.reset_for_tests()


def test_a_budget_refusal_does_not_use_a_retry_2026_10_27(tmp_path, monkeypatch):
    """62 backlog notes spent all three retries against the same exhausted
    budget in 15 minutes and were written off."""
    import asyncio
    from types import SimpleNamespace
    import db
    import pipeline.orchestrator as orch
    from ai_analysis.models import TriageResult
    local = tmp_path / "budget.pdf"
    local.write_bytes(b"%PDF")
    pid = db.insert_pdf_file("/Current/UBS/budget.pdf", "budget.pdf", str(local))

    async def triage(*a, **k):
        return TriageResult(priority="medium", report_type="macro", key_tickers=[], summary="s",
                            source="UBS", input_tokens=1, output_tokens=1)

    async def deep(**kw):
        raise TB.BudgetExceeded("daily Gemini token budget exhausted")

    monkeypatch.setattr(orch, "extract_text_per_page", lambda p: [SimpleNamespace(text="page")])
    monkeypatch.setattr(orch, "extract_pdf", lambda *a: SimpleNamespace())
    monkeypatch.setattr(orch, "triage_pdf", triage)
    monkeypatch.setattr(orch, "analyze_pdf_deep", deep)
    out = asyncio.run(orch.process_single_pdf(
        {"id": pid, "file_name": "budget.pdf", "local_path": str(local),
         "dropbox_path": "/Current/UBS/budget.pdf"}, use_claude_lane=False))
    row = db.get_connection().execute(
        "SELECT status, retry_count FROM pdf_files WHERE id = ?", (pid,)).fetchone()
    assert out is None and tuple(row) == ("DOWNLOADED", 0)


def test_the_queue_waits_while_the_budget_is_spent(monkeypatch):
    import asyncio
    import pipeline.orchestrator as orch
    import db
    monkeypatch.setattr(TB.TokenBudget, "exhausted", lambda self, headroom=20_000: True)
    monkeypatch.setattr("github_bridge.claude_lane.triage_enabled", lambda: False)     # Gemini does it all
    monkeypatch.setattr(db, "get_pending_pdfs",
                        lambda **k: (_ for _ in ()).throw(AssertionError("queue must not be read")))
    assert asyncio.run(orch.process_pending_queue()) == []


def test_the_count_survives_a_restart_2026_12_16(monkeypatch):
    """The batch process replaces itself many times on a heavy day, and each
    one used to start at zero."""
    import db
    conn = db.get_connection()
    conn.execute("DELETE FROM gemini_calls")
    conn.commit()
    monkeypatch.setenv("GEMINI_DAILY_TOKEN_BUDGET", "100000")
    monkeypatch.setattr(TB.TokenBudget, "_log_budget_event", lambda *a, **k: None)
    db.record_gemini_call(caller="pdf_deep", model="m", input_tokens=60_000, output_tokens=10_000)
    db.record_gemini_call(caller="ask", model="m", input_tokens=500)
    conn.execute("INSERT INTO gemini_calls (called_at, caller, model, input_tokens) "
                 "VALUES (datetime('now','-1 day'), 'pdf_deep', 'm', 90000)")
    conn.commit()
    try:
        for _restart in range(2):
            TB.reset_for_tests()
            assert TB.get_budget().actual_so_far == 70_000 and TB.get_budget("ask").actual_so_far == 500
        with pytest.raises(TB.BudgetExceeded):
            TB.get_budget().reserve_or_raise(estimated_tokens=40_000, caller="pdf")
        monkeypatch.setattr(db, "gemini_tokens_today", lambda callers: 1 / 0)
        TB.reset_for_tests()
        assert TB.get_budget().actual_so_far == 0          # an unreadable ledger stops nothing
    finally:
        conn.execute("DELETE FROM gemini_calls")
        conn.commit()
        TB.reset_for_tests()


def test_the_ledger_names_the_calls_each_pool_counts():
    """The count is only as good as the caller names it adds up."""
    from ai_analysis import analyzer
    from discord_bot import bot
    assert 'as_caller("pdf_deep")' in inspect.getsource(analyzer) and TB._POOL_CALLERS["default"] == ("pdf_deep",)
    assert 'make_client("ask"' in inspect.getsource(bot) and TB._POOL_CALLERS["ask"] == ("ask",)


def test_a_spent_gemini_budget_does_not_keep_notes_from_claude(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    import db
    import pipeline.orchestrator as orch
    from github_bridge import claude_lane as L
    monkeypatch.setattr(TB.TokenBudget, "exhausted", lambda self, headroom=20_000: True)
    monkeypatch.setattr(L, "triage_enabled", lambda: True)
    monkeypatch.setattr(orch, "extract_text_per_page", lambda p: [SimpleNamespace(text="page")])

    async def gemini(*a, **k):
        raise AssertionError("no Gemini call while its budget is spent")
    monkeypatch.setattr(orch, "triage_pdf", gemini)
    rows = []
    for name in ("taken.pdf", "refused.pdf"):
        f = tmp_path / name
        f.write_bytes(b"%PDF")
        pid = db.insert_pdf_file(f"/Current/Cap/{name}", name, str(f))
        rows.append({"id": pid, "file_name": name, "local_path": str(f), "dropbox_path": f"/Current/Cap/{name}"})
    monkeypatch.setattr(db, "get_pending_pdfs", lambda **k: rows)
    monkeypatch.setattr(db, "get_failed_pdfs_for_retry", lambda **k: [])
    monkeypatch.setattr(L, "hand_off_untriaged", lambda **k: k["file_name"] == "taken.pdf")
    assert asyncio.run(orch.process_pending_queue()) == []
    got = [tuple(db.get_connection().execute("SELECT status, retry_count FROM pdf_files WHERE id=?", (r["id"],)).fetchone())
           for r in rows]
    assert got == [("PROCESSING", 0), ("DOWNLOADED", 0)]      # handed over; waiting, no retry used
