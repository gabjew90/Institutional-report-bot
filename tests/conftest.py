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
