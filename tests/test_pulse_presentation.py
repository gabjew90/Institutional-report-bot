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


def test_the_writer_sees_the_last_two_editions(monkeypatch):
    import db
    monkeypatch.setattr(db, "get_last_daily_pulses", lambda limit: [
        {"report_date": f"2026-12-{d}", "report_markdown": _pulse().replace("Text.", f"Text of {d}.")}
        for d in (28, 24, 23)])
    text = S._render_recent_editions()
    assert "[posted 2026-12-28]" in text and "Text of 24." in text
    assert "Text of 23." not in text and "BTC $48,216" not in text
    monkeypatch.setattr(db, "get_last_daily_pulses", lambda limit: [])
    assert S._render_recent_editions() == "(none)"
