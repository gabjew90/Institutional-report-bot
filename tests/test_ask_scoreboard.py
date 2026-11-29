"""scripts/ask_scoreboard.py reads the ask-log format db.append_ask_interaction
writes (2026-10-28)."""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import ask_scoreboard as S  # noqa: E402

LOG = """# /ask interactions — 2026-10-27

## 2026-10-27 14:00:00 UTC

**Asker:** BK (`bankerkyle`) in #stonks

**Route:** `LOCAL/FACT` · ungrounded · 2.19s · guards: data-footer

**Q:** what are abe's open positions

**A:**

- LULU 105C 10-30 @1.07

Data: room trade ledger

**Tools called:**

| tool | args | status | result chars |
|---|---|---|---|
| lookup_trade_log | caller=abe, kind=open | ok | 304 |

<details>
<summary>🔧 Raw model output (before voice-lint / retry rewrites)</summary>

```text
- LULU 105C 10-30 @1.07
```
</details>

---

## 2026-10-27 15:00:00 UTC

**Asker:** Z in #stonks

**Route:** `WEB/FACT` · grounded ✅ (3 sources) · shape: ticker_opinion · retry-calls: 1 · 8.5s · guards: business-line, name-check:Wth, figure-provenance:stripped:1

**Q:** thoughts on MU

**A:**

Micron's memory unit drives it.

<details>
<summary>🔧 Raw model output (before voice-lint / retry rewrites)</summary>

```text
MU looks great; buy it.
```
</details>

---

## 2026-10-27 16:00:00 UTC

**Asker:** Z in #stonks

**Route:** `LOCAL/BANTER` · ungrounded · 3.0s · guards: —

**Q:** LMAOOOO

**A:**

ok — sure

<details>
<summary>🔧 Raw model output (before voice-lint / retry rewrites)</summary>

```text
ok, sure
```
</details>

---
"""


def _entries(tmp_path):
    (tmp_path / "2026-10-27.md").write_text(LOG, encoding="utf-8")
    return S.load(str(tmp_path), datetime(2026, 10, 27, tzinfo=timezone.utc))


def test_parses_route_line_tools_and_logged_shape(tmp_path):
    a, b, c = _entries(tmp_path)
    assert a["route"] == "LOCAL" and a["kind"] == "FACT" and a["latency_s"] == 2.19
    assert a["tools"] == ["lookup_trade_log"] and a["checks"] == ["data-footer"]
    assert b["shape"] == "ticker_opinion" and not b["shape_inferred"]
    assert b["grounded"] and b["retry_calls"] == 1 and b["retried"]
    assert c["checks"] == [] and c["kind"] == "BANTER"


def test_a_footer_or_punctuation_cleanup_is_not_a_change(tmp_path):
    a, b, c = _entries(tmp_path)
    assert not a["answer_changed"] and not a["punctuation_only"]
    assert b["answer_changed"]
    assert not c["answer_changed"] and c["punctuation_only"]


def test_unlogged_shape_is_inferred_and_the_catch_all_splits_by_kind(tmp_path):
    a, _, c = _entries(tmp_path)
    assert a["shape_inferred"] and c["shape_inferred"]
    assert S.group(c) == "unknown/banter"
    s = S.summarize([a, _, c])
    assert s["asks"] == 3 and s["changed"] == 1 and s["punctuation_only"] == 1
    assert s["no_check"] == 1
    assert all(e["question"] != "LMAOOOO" for e in s["unknown_examples"])


def test_check_names_drop_counts_and_trigger_words():
    assert S._base_check("name-check:Wth") == "name-check"
    assert S._base_check("figure-provenance:stripped:1") == "figure-provenance:stripped"
    assert S._base_check("validate:macro-unsourced") == "validate:macro-unsourced"


def test_render_has_both_tables(tmp_path):
    out = S.render(S.summarize(_entries(tmp_path)))
    assert "## By shape" in out and "## By check" in out and "| business-line | 1 |" in out
    # the outcome leads: one number for answers that did not land
    assert "- Did not land (corrected, asked again, or no answer): 0 (0.0%)" in out
    assert "| shape | asks | share | no source | did not land | corrected | asked again |" in out


def test_a_trace_line_is_counted_by_shape():
    """The Trace line (discord_bot/answer_trace.py, 2026-11-29) is the measure
    of answers carrying a fact with no source."""
    traced = ("\n**Asker:** a (`a`) in #general\n\n"
              "**Route:** `WEB/FACT` · shape: unknown · reason: reader: price · ungrounded · 3.0s · guards: —\n\n"
              "**Trace:** id 1 · figures 2 of 3 sourced (unsourced: 38.5) · denials 0 of 0 sourced · "
              "quotes 0 of 0 sourced · code lines 0 of 2\n\n**Q:** why down\n\n**A:**\n\nanswer\n")
    clean = traced.replace("figures 2 of 3 sourced (unsourced: 38.5)", "figures 3 of 3 sourced")
    es = [S.parse_entry("2026-11-29 10:00:00", traced), S.parse_entry("2026-11-29 10:05:00", clean),
          S.parse_entry("2026-11-29 10:09:00", traced.replace("**Trace:**", "**Not:**"))]
    assert es[0]["reason"] == "reader: price" and es[0]["trace_counts"]["figures"] == (2, 3)
    s = S.summarize(es)
    assert s["traced"] == 2 and s["unsourced_answers"] == 1 and s["facts"]["figures"] == [5, 6]
    out = S.render(s)
    assert "- Answers with a fact that has no source" in out and ": 1 of 2 traced (50.0%)" in out
    assert "| unknown/fact | 3 | 100.0% | 50.0% |" in out
    assert "(unsourced: 38.5)" in out
    assert "- Routes chosen by the model's reading of the question: 3 of 3 with a logged reason" in out


def _block(hms: str) -> str:
    """One logged entry's text, the way load() hands it to parse_entry."""
    return LOG.split(f"## 2026-10-27 {hms} UTC", 1)[1].split("\n---\n", 1)[0]


def test_a_name_check_trigger_list_is_not_read_as_check_names():
    """name-check logs its trigger words with commas ("name-check:Stats,
    Last, Play"), which the split read as checks named Last and Play."""
    block = _block("15:00:00").replace("name-check:Wth", "name-check:Stats, Last, Play")
    e = S.parse_entry("2026-10-27 15:00:00", block)
    assert e["checks"] == ["business-line", "name-check:Stats", "figure-provenance:stripped:1"]


def test_a_stripped_source_tag_is_not_a_word_change():
    """The outline hands the model "[live prices]" style tags and code
    strips them. That is not a check changing the answer."""
    block = _block("14:00:00").replace("```text\n- LULU 105C 10-30 @1.07",
                          "```text\n- LULU 105C 10-30 @1.07 [live prices]")
    e = S.parse_entry("2026-10-27 14:00:00", block)
    assert not e["answer_changed"]
