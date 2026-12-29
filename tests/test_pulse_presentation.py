"""How the pulse reads on Discord and on the web page (owner, 2026-12-29)."""
import datetime as dt

from report import formatter as F
from report import synthesizer as S
from report.models import DailyReport

SNAPSHOT = "**Monday close**\nSPY −0.22% · QQQ −0.32%\n\n**Tuesday morning**\nBTC $48,216 (−1.65%) · 10Y 5.06%"


def _pulse(stories=2, words=60):
    briefs = "\n\n".join(f"### Story {i}\n\n" + "word " * words + f"end{i}." for i in range(stories))
    return (f"# Banks split on the rally\n\n## 1. RECAP\n\n{SNAPSHOT}\n\nThe opening.\n\n"
            f"## 2. THE MAIN EVENT\n\n### Who is buying\n\nText.\n\n## 3. BRIEFS\n\n{briefs}\n\n"
            "## 4. WHAT TO WATCH\n\n- **Wed, 2 PM ET:** Fed meeting minutes.\n")


def _embeds(md):
    return F.format_report_embeds(DailyReport(report_date="2026-12-29", report_type="daily",
                                              pdf_count=1, markdown_content=md))


def test_readers_see_plain_section_names_and_a_quiet_timestamp():
    embeds = _embeds(_pulse())
    assert [e.title for e in embeds if e.title and e.title[0].isupper()][:4] == [
        "This morning", "The main event", "Elsewhere on Wall Street", "Coming up"]
    assert embeds[0].description == "# Banks split on the rally"
    now = dt.datetime.now()
    assert " · " in embeds[0].footer.text and embeds[0].footer.text.endswith(" ET")
    assert str(now.year) not in embeds[0].footer.text


def test_a_long_section_splits_between_stories():
    parts = [e for e in _embeds(_pulse(stories=6, words=200)) if "### Story" in (e.description or "")]
    assert len(parts) > 1
    for e in parts:
        assert e.description.startswith("### Story")
        assert e.description.count("### Story") == e.description.count("end")
    assert [bool(e.title) for e in parts] == [True] + [False] * (len(parts) - 1)
    assert not any("continued" in (e.title or "") for e in parts)


def test_the_web_page_has_the_same_names_line_breaks_and_the_old_hooks():
    from scripts.pulse_dashboard import render_pulse_fragment
    html = render_pulse_fragment(_pulse())
    assert ">This morning</h2>" in html and 'class="recap"' in html and 'class="recap-body"' in html
    assert ">Coming up</h2>" in html and 'class="watch"' in html
    assert "RECAP" not in html and "WHAT TO WATCH" not in html
    assert "<strong>Monday close</strong><br" in html


def test_the_writer_sees_the_last_week_of_editions_with_research_in_them(monkeypatch):
    import db
    rows = [{"report_date": f"2026-12-{d}", "report_json": f'{{"body_source": "{src}"}}',
             "report_markdown": _pulse().replace("Text.", f"Text of {d}.")}
            for d, src in ((29, "light"), (28, "omnipulse"), (24, "classic"), (23, "classic"),
                           (22, "omnipulse"), (21, "omnipulse"), (18, "classic"))]
    monkeypatch.setattr(db, "recent_daily_reports", lambda since: rows)
    text = S._render_recent_editions()
    assert "[posted 2026-12-28]" in text and "Text of 21." in text
    assert "Text of 18." not in text and "Text of 29." not in text and "BTC $48,216" not in text
    monkeypatch.setattr(db, "recent_daily_reports", lambda since: [])
    assert S._render_recent_editions() == "(none)"


def _call(**k):
    return {"source": "JPMorgan", "ticker": "MU", "action": "upgrade", "rating": "Overweight", "pt": "",
            "rationale": "", "date": "2026-12-28", **k}


def _board(line):
    return [f"# T\n\n## TRADE BOARD\n\n{line}\n\n## 3. WHAT TO WATCH\n"]


def test_a_changed_rating_or_target_is_a_new_call():
    from report.pulse_sections import _call_line, unpublished_calls as new
    old = _board("- **JPMorgan** $MU (Dec 3) · Hold, PT $50 · why")
    assert new([_call()], old) and new([_call(pt="$50")], old)
    assert not new([_call(rating="Hold", pt="$50")], old)
    assert not new([_call()], _board("- **JPMorgan** $MU · OW · why"))
    now = _board(_call_line(_call(action="price_target_change", rating="Buy", pt="$300", rationale="Hold on.")))
    assert not new([_call(rating="Buy", pt="$300")], now)
    assert new([_call(rating="Buy", pt="$30")], now) and new([_call(rating="Hold")], now)


def test_a_new_call_is_kept_over_the_note_that_restates_it():
    import json
    from report.pulse_sections import _hc_call_lines, extract_state_from_ctx
    def note(action, rating="Equal-weight (from Underweight)"):
        return {"source": "Goldman Sachs", "market_movers": [
            {"ticker": "MU", "conviction": "high", "action": action, "rating": rating, "price_target": "$300"}]}
    ctx = {"analyses_json": json.dumps([note("reiterate"), note("upgrade"), note("reiterate")])}
    assert _hc_call_lines(extract_state_from_ctx(ctx)["hc_calls"]) == [
        "- **Goldman Sachs** upgraded **Micron Technology ($MU)** to Equal-weight, with a price target of $300."]


def test_a_reason_is_not_cut_at_an_abbreviation():
    from report.pulse_sections import _clip_rationale
    long = "The U.S. market is growing and " + "memory demand is strong " * 10
    assert _clip_rationale(long).startswith("The U.S. market is growing") and _clip_rationale(long).endswith("…")
    assert _clip_rationale("Margins rose 5%. " + "x " * 120) .startswith("Margins rose 5%.")


def test_board_reason_is_plain_english_or_absent():
    from report.pulse_sections import _plain_reason
    assert _plain_reason("Self-help is priced in and demand is weak. 2027 EPS of $6.25 is low.") == "Self-help is priced in and demand is weak."
    assert _plain_reason("SOTP shows 37% upside. Production is flat.") == ""
    assert _plain_reason("Growth (~4pts upside to 2027E) not in consensus.") == ""
    assert _plain_reason("Data center revenue for $NVDA should reach $5B in Q3. Buy.") == "Data center revenue for $NVDA should reach $5B in Q3."
    assert _plain_reason("The company is now the clear No. 1 supplier of memory.") == ""      # cut at "No."
    assert _plain_reason("On the Americas Conviction List. More.") == ""
    assert _plain_reason("") == ""
