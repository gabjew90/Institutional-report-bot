"""Smoke test: earnings-calendar sanity guard.

2026-06-18 dropped MU's EPS est $20.69 as garbage under a fixed bound
(|EPS| <= 15). It was Micron's real consensus (reported $25.11), and on
2026-12-18 the same bound hid Micron's real print ($39.93, $63.61B).
Since then EPS is suspect only when it is not a number or the reported
figure and its estimate are more than 3x apart. Revenue follows the same
rule, with a $1T backstop in place of the old $200B limit.
"""

import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _ok(msg):
    print(f"PASS {msg}")


def _fail(msg):
    print(f"FAIL {msg}")
    sys.exit(1)


def _cal(rows):
    return {"earningsCalendar": rows}


def test_drops_implausible_keeps_good():
    from report import news_data
    from datetime import datetime, timedelta
    soon = (datetime.utcnow().date() + timedelta(days=3)).isoformat()
    rows = [
        # MU 06-18: a real consensus the old bound dropped
        {"symbol": "MU", "date": soon, "hour": "amc",
         "epsEstimate": 20.6923, "revenueEstimate": 35.88e9},
        # a scale slip: reported EPS 100x its estimate
        {"symbol": "NVDA", "date": soon, "hour": "amc",
         "epsEstimate": 1.05, "epsActual": 105.0, "revenueEstimate": 42.0e9},
    ]
    with patch("report.news_data._fetch_json", return_value=_cal(rows)), \
         patch("config.settings.finnhub_api_key", "k"):
        text = news_data.fetch_earnings_calendar(days_ahead=7)
    assert "20.6923" in text and "35.88B" in text, text
    assert "105.0" not in text and "1.05" not in text, text
    _ok("earnings calendar: keeps MU's real consensus, drops a 100x EPS slip")


def test_bounds_helpers_via_output():
    """A merely-high-but-real revenue (AAPL ~$95B/qtr) is kept; an
    one over the $1T backstop is dropped."""
    from report import news_data
    from datetime import datetime, timedelta
    soon = (datetime.utcnow().date() + timedelta(days=2)).isoformat()
    rows = [
        {"symbol": "AAPL", "date": soon, "hour": "amc",
         "epsEstimate": 1.50, "revenueEstimate": 95.0e9},
        {"symbol": "TSM", "date": soon, "hour": "bmo",
         "epsEstimate": 2.0, "revenueEstimate": 1200.0e9},  # over the $1T backstop
    ]
    with patch("report.news_data._fetch_json", return_value=_cal(rows)), \
         patch("config.settings.finnhub_api_key", "k"):
        text = news_data.fetch_earnings_calendar(days_ahead=7)
    assert "95.00B" in text, "real ~$95B quarter must be kept"
    assert "1200.00B" not in text, "a quarter over $1T must be dropped"
    _ok("earnings calendar: keeps realistic high rev, drops absurd rev")


if __name__ == "__main__":
    print("=== earnings est sanity smoke ===")
    test_drops_implausible_keeps_good()
    test_bounds_helpers_via_output()
    print("\nALL EARNINGS EST SANITY SMOKE TESTS PASS")
