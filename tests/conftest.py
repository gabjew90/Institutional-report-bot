"""Point config at a throwaway DB before any project module imports."""
import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="report_bot_tests_")
os.environ.setdefault("DB_PATH", os.path.join(_tmp, "test_reports.db"))
os.environ.setdefault("PDF_DOWNLOAD_DIR", os.path.join(_tmp, "pdfs"))
# analyst_log.strike_check prices strikes from Yahoo; tests stub it
os.environ.setdefault("STRIKE_CHECK_OFFLINE", "1")
# the calendar's Yahoo report-date check (calendar_data.yahoo_report_dates)
os.environ.setdefault("CALENDAR_YAHOO_DATES_OFFLINE", "1")
# the shadow reading of every /ask question (discord_bot/ask_request.py) is a
# model call; tests that want it turn it on themselves
os.environ.setdefault("ASK_REQUEST_SHADOW", "false")
# print_watch fetches FRED vintages in the jobs job; tests never reach FRED
os.environ["FRED_API_KEY"] = ""


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _fred_schedule_on_disk_per_test(tmp_path, monkeypatch):
    """The FRED schedule is kept in a file beside the database (2026-12-17).
    Each test gets its own, so no test reads rows another one saved."""
    from report import fred_data
    monkeypatch.setattr(fred_data, "_schedule_path",
                        lambda: str(tmp_path / fred_data._SCHEDULE_FILE))
