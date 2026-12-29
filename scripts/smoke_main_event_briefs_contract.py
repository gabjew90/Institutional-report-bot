"""Smoke: the 2026-08-12 MAIN EVENT / BRIEFS overhaul is wired end to end.

Reduced 2026-12-29 with the shared style guide: the smoke used to pin a
story arc, three brief shapes and a stake in every story, which the owner
removed. It keeps the accuracy rules and the context wiring.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _ok(msg):
    print(f"PASS {msg}")


def _fail(msg):
    print(f"FAIL {msg}")
    sys.exit(1)


def _need(text, where, *markers):
    for marker in markers:
        if marker not in text:
            _fail(f"{where} is missing {marker!r}")


def test_both_stages_carry_what_readers_return_for():
    """The five-movement arc, the three brief shapes and the demand for a
    stake in every story went on 2026-12-29 (owner): the writer and editor
    choose. What stays is accuracy and the two one-sentence callbacks, on
    both sides, or EDIT deletes what DRAFT was told to write."""
    import ai_analysis.prompts as p
    _need(p.DRAFT_USER, "DRAFT_USER",
          "name at least one bank on each side", "SETTLE resolved reads",
          "{open_reads_block}", "{recent_editions}",
          "When today's view reverses the one published, say so in one sentence",
          "No trades of your own")
    _need(p.AUDIT_SYSTEM, "AUDIT_SYSTEM",
          "a named bank-against-bank split", "a positioning or options figure",
          "settles or reverses an earlier edition's read",
          "No trades of our own")
    _ok("splits, positioning, settlements and reversals on both sides")


def test_one_style_guide_reaches_every_writer():
    """The style guide is one text. The classic writer, the classic editor
    and the Omnipulse editor all get it."""
    import ai_analysis.prompts as p
    from ai_analysis.voice_rules import EDITORIAL_STYLE
    from scripts.pilot_editor_prompt import compose
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as fh:
        fh.write("PACK")
    omni = compose(fh.name)
    os.unlink(fh.name)
    for name, text in (("DRAFT", p.DRAFT_SYSTEM), ("AUDIT", p.AUDIT_SYSTEM),
                       ("Omnipulse editor", omni)):
        if text.count(EDITORIAL_STYLE) != 1:
            _fail(f"{name} does not carry the style guide exactly once")
    _ok("one style guide, once each, in all three prompts")


def test_ctx_supplies_open_reads():
    """build_pulse_context must define the placeholder's ctx key — its
    docstring promises keys map 1:1 to DRAFT_USER placeholders."""
    import inspect
    import report.synthesizer as syn
    src = inspect.getsource(syn.build_pulse_context)
    if '"open_reads_block"' not in src:
        _fail("build_pulse_context does not supply open_reads_block — the "
              "routine would ship the literal placeholder text")
    _ok("build_pulse_context supplies open_reads_block")


def test_open_reads_block_renders_from_leans():
    import sqlite3
    import db as dbmod
    from report.synthesizer import _render_open_reads_block
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    dbmod._init_schema(conn)
    dbmod._conn = conn
    # empty state
    if _render_open_reads_block("2026-08-13") != "(none)":
        _fail("empty pulse_leans must render '(none)'")
    dbmod.upsert_pulse_leans("2026-08-10", [
        {"instrument": "SLV", "direction": "long",
         "context": "Long $SLV · $64 hold is the trigger"}])
    dbmod.upsert_pulse_leans("2026-08-12", [
        {"instrument": "QQQ", "direction": "short",
         "context": "$QQQ puts · credit repricing AI"}])
    out = _render_open_reads_block("2026-08-13")
    if "LONG $SLV (since 2026-08-10)" not in out:
        _fail(f"open read missing or mis-rendered:\n{out}")
    if "$64 hold" not in out:
        _fail(f"read context lost:\n{out}")
    if out.splitlines()[0].find("SLV") < 0:
        _fail(f"oldest read must lead (most overdue for settlement):\n{out}")
    _ok("open reads render oldest-first with direction, date and context")


def test_placeholder_is_format_style_not_composition():
    """{open_reads_block} is a routine-substituted placeholder like
    {today}, NOT a <<...>> composition token — dump_prompts must not
    reject it."""
    import subprocess
    import tempfile
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with tempfile.TemporaryDirectory() as td:
        r = subprocess.run(
            [sys.executable, os.path.join(repo, "scripts", "dump_prompts.py"),
             td],
            capture_output=True, text=True, cwd=repo,
            env={**os.environ, "PYTHONPATH": repo,
                 "PYTHONIOENCODING": "utf-8"},
        )
        if r.returncode != 0:
            _fail(f"dump_prompts rejects the new placeholder: "
                  f"{r.stderr[:300]}")
    _ok("dump_prompts accepts the new placeholder")


def test_theme_map_names_both_sides_of_a_split():
    """E2E review finding #1: Movement 3 requires a named debate, but
    theme_map carried only skeptical_sources — DRAFT had to guess the
    supporting side, the round-robin attribution failure class."""
    import inspect
    import report.synthesizer as syn
    src = inspect.getsource(syn)
    if '"supportive_sources"' not in src:
        _fail("theme_map has no supportive_sources — DRAFT must guess who "
              "supports, inviting wrong-side attribution")
    if "SPLIT, name both sides" not in src:
        _fail("theme_coverage does not render both sides' names on a "
              ">=2/>=2 split")
    _ok("theme_map + coverage name banks on both sides of a split")


def test_qc_can_grade_the_overhaul():
    """E2E review finding #3: the QC loop is the only measurement of
    whether the overhaul works. It must see the open-reads list and be
    told to grade shapes, named debates, dated stakes and settlement."""
    import ai_analysis.prompts as p
    q = p.QC_USER
    for marker, why in (
        ("{open_reads_block}", "settlement input"),
        ("Length and choice", "length grading"),
        ("Named debates", "debate-side grading"),
        ("**Dates**", "date grading"),
        ("Settlement", "settlement grading"),
    ):
        if marker not in q:
            _fail(f"QC_USER missing {why} ({marker!r})")
    _ok("QC grades length, debates, dates and settlement with real input")


if __name__ == "__main__":
    test_both_stages_carry_what_readers_return_for()
    test_one_style_guide_reaches_every_writer()
    test_ctx_supplies_open_reads()
    test_open_reads_block_renders_from_leans()
    test_placeholder_is_format_style_not_composition()
    test_theme_map_names_both_sides_of_a_split()
    test_qc_can_grade_the_overhaul()
    print("\nAll MAIN EVENT / BRIEFS contract smoke tests passed.")
