"""The pulse's earnings calendar keeps a large real print (2026-12-18).

A fixed EPS bound of 15 dropped Micron's 12-17 result ($39.93 non-GAAP
EPS, $63.61B revenue, Micron's 8-K) from the 12-18 pulse context.
"""
from datetime import datetime
from unittest.mock import patch

from report import news_data


def _run(rows):
    with patch("report.news_data._fetch_json",
               return_value={"earningsCalendar": rows}), \
         patch("config.settings.finnhub_api_key", "k"):
        return news_data.fetch_earnings_calendar(days_ahead=7)


def test_micron_print_reaches_the_context():
    today = datetime.utcnow().date().isoformat()
    text = _run([{"symbol": "MU", "date": today, "hour": "amc",
                  "epsEstimate": 39.3884, "revenueEstimate": 63849053984,
                  "epsActual": 39.93, "revenueActual": 63613000000}])
    assert "EPS ACTUAL $39.93" in text
    assert "Rev ACTUAL $63.61B" in text


def test_scale_slip_still_dropped():
    today = datetime.utcnow().date().isoformat()
    text = _run([{"symbol": "MU", "date": today, "hour": "amc",
                  "epsEstimate": 39.39, "epsActual": 3993.0}])
    assert "3993" not in text


def test_loss_to_profit_surprise_kept():
    today = datetime.utcnow().date().isoformat()
    text = _run([{"symbol": "MU", "date": today, "hour": "amc",
                  "epsEstimate": -0.60, "epsActual": 0.70}])
    assert "EPS ACTUAL $0.7" in text
