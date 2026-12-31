"""The pulse's news block keeps the whole feed, not the newest few stories."""
from datetime import datetime, timedelta
from unittest.mock import patch

import report.news_data as nd


def _story(hours_ago, headline, source="Reuters", summary=""):
    ts = (datetime.utcnow() - timedelta(hours=hours_ago)).timestamp()
    return {"datetime": ts, "headline": headline, "source": source, "summary": summary}


def _snapshot(stories):
    with patch.object(nd, "_fetch_json", return_value=stories), \
            patch.object(nd.settings, "finnhub_api_key", "k"):
        return nd.fetch_news_snapshot(since_hours=48)


def test_an_afternoon_story_survives_a_busy_night():
    # 2026-12-31: the Fed minutes, 19 hours old, had 51 newer stories above them.
    night = [_story(i * 0.3, f"Overnight story {i}") for i in range(51)]
    out = _snapshot(night + [_story(19, "Fed officials see more rate hikes ahead, minutes show", "CNBC")])
    assert "minutes show" in out
    assert out.index("Overnight story 0") < out.index("minutes show")


def test_a_story_outside_the_window_is_left_out():
    assert "Old story" not in _snapshot([_story(1, "New story"), _story(50, "Old story")])


def test_a_summary_is_printed_only_when_it_adds_to_the_headline():
    out = _snapshot([
        _story(1, "Oil prices up 6% on Iran strike report - Reuters",
               summary="Oil prices up 6% on Iran strike report  Reuters"),
        _story(2, "Fed minutes released", "CNBC", "Nearly all officials expect more increases."),
    ])
    assert out.count("Oil prices up 6%") == 1
    assert "    Nearly all officials expect more increases." in out
