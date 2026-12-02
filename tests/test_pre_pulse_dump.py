"""The context dump keeps live data fresh before the pulse even with no new
research (github_bridge/jobs.py, 2026-10-08 audit: the 10-06 pulse quoted
4:34 AM ET prices)."""
from datetime import datetime

from github_bridge.jobs import _before_scheduled_pulse as f


def test_the_window_covers_the_routine_in_summer_and_winter():
    assert f(datetime(2026, 10, 6, 13, 30))       # 9:30 AM EDT
    assert f(datetime(2026, 12, 8, 14, 45))       # 9:45 AM EST
    assert not f(datetime(2026, 10, 6, 8, 34))    # the 4:34 AM ET dump
    assert not f(datetime(2026, 10, 10, 13, 30))  # Saturday


def test_a_quiet_feed_still_gets_a_dump_from_the_newest_notes(monkeypatch):
    """2026-12-01: the newest note was 109 hours old, the 96-hour look-back
    was empty, every pre-pulse dump was skipped and the pulse read a
    context from the day before."""
    from datetime import timedelta
    from github_bridge import jobs as J
    now = datetime(2026, 12, 1, 13, 0)
    newest = now - timedelta(hours=109)
    notes = [{"priority": "high", "at": newest}, {"priority": "low", "at": now - timedelta(hours=20)}]

    def since(cutoff):
        return [n for n in notes if n["at"].isoformat() > cutoff]

    monkeypatch.setattr(J.db, "get_analyses_since", since)
    cutoff, label, rows = J._stale_research_window(now)
    assert label == "no new research: last 7d, live data refreshed"
    assert any(r["priority"] == "high" for r in rows)
    assert cutoff == (now - timedelta(days=7)).isoformat()
    # research inside 96 hours keeps the short window; a LOW note alone is not research
    notes.append({"priority": "medium", "at": now - timedelta(hours=50)})
    assert J._stale_research_window(now)[1] == "no new research: last 96h, live data refreshed"
    del notes[:]
    notes.append({"priority": "low", "at": now - timedelta(hours=5)})
    assert J._stale_research_window(now)[2] == []
