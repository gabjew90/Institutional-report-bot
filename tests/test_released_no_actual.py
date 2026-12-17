"""A released print with no figure: the FRED schedule survives a restart
and a slow reply, the row says which day it printed, and ops is pinged
before the pulse (2026-12-17).

That morning's pulse listed Wednesday's retail sales and the BoE's and the
ECB's decisions as out with only the forecasts. FRED's schedule request had
timed out on every attempt since its timeout went from 8 to 5 seconds on
12-10, the batch process restarted every 20 minutes and lost every cached
copy, the calendar row told the writer "the number hit this morning" for a
release from the day before, and the draft check passed because it can only
ask whether an actual it has was written.
"""
import json
import os
from datetime import datetime, timedelta
from unittest.mock import patch

from config import settings
from report import fred_data as F
from report import news_data as N

ROWS = [{"event": "Retail Sales m/m", "country": "US", "time": "2026-12-16T13:30:00",
         "impact": "high", "estimate": None, "prev": None, "actual": None,
         "unit": "", "source": "fred"}]


def _reset(tmp_path):
    F._SCHEDULE_CACHE.update({"at": None, "rows": None})
    F._SLOW["until"].clear()
    return patch.object(settings, "db_path", str(tmp_path / "reports.db"))


def _write(tmp_path, at, rows):
    (tmp_path / F._SCHEDULE_FILE).write_text(json.dumps({"at": at.isoformat(), "rows": rows}))


def test_a_fresh_process_reads_the_schedule_from_disk(tmp_path):
    with _reset(tmp_path), patch.object(settings, "fred_api_key", "k"), \
            patch("report.fred_data._fred_get") as get:
        _write(tmp_path, datetime.utcnow() - timedelta(hours=1), ROWS)
        assert F.fetch_fred_release_schedule() == ROWS
        get.assert_not_called()


def test_a_failed_fetch_falls_back_to_a_recent_disk_copy(tmp_path):
    with _reset(tmp_path), patch.object(settings, "fred_api_key", "k"), \
            patch("report.fred_data._fred_get", return_value=None):
        _write(tmp_path, datetime.utcnow() - timedelta(hours=30), ROWS)
        assert F.fetch_fred_release_schedule() == ROWS
        F._SCHEDULE_CACHE.update({"at": None, "rows": None})
        _write(tmp_path, datetime.utcnow() - timedelta(days=4), ROWS)
        assert F.fetch_fred_release_schedule() == []


def test_a_fetched_schedule_is_saved_and_the_pulse_waits_longer(tmp_path):
    reply = {"release_dates": [{"release_name": "Advance Monthly Sales for Retail and Food Services",
                                "date": "2026-12-16"}]}
    with _reset(tmp_path), patch.object(settings, "fred_api_key", "k"), \
            patch("report.fred_data._fred_get", return_value=reply) as get:
        rows = F.fetch_fred_release_schedule(patient=True)
        assert get.call_args.kwargs["timeout"] == F._SCHEDULE_TIMEOUT_S
        assert get.call_args.kwargs["force"] is True
        saved = json.loads((tmp_path / F._SCHEDULE_FILE).read_text())
        assert saved["rows"] == rows
        F._SCHEDULE_CACHE.update({"at": None, "rows": None})
        F._SLOW["until"].clear()
        F.fetch_fred_release_schedule()
        # /ask's path: the cached copy, no request
        assert get.call_count == 1


def test_fred_get_uses_the_timeout_it_is_given():
    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b"{}"
    with patch.object(settings, "fred_api_key", "k"), \
            patch("urllib.request.urlopen", return_value=Resp()) as op:
        F._SLOW["until"].clear()
        F._fred_get("releases/dates", {}, timeout=20)
        assert op.call_args.kwargs["timeout"] == 20
        F._fred_get("series/observations", {})
        assert op.call_args.kwargs["timeout"] == F._TIMEOUT_S


def test_the_row_says_which_day_an_older_release_printed():
    now = datetime.utcnow()
    two_days = (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S")
    events = [{"event": "Retail Sales m/m", "country": "US", "impact": "high",
               "time": two_days, "estimate": 0.0, "prev": 0.2, "actual": None, "unit": "%"}]
    with patch.object(N, "_fetch_economic_events_raw", return_value=(events, "forexfactory")):
        out = N.fetch_economic_calendar()
    assert N.PRINTED_EARLIER_MARKER in out and N.PRINTED_TODAY_MARKER not in out, out
    assert "hit this morning" not in out
    assert N._weekday_et(N._utc_to_et(two_days)) in out


def test_released_rows_without_a_figure_are_found():
    text = "\n".join([
        "ECONOMIC EVENTS ALREADY RELEASED (belongs in RECAP, NEVER in WHAT TO WATCH):",
        f"  2026-12-16 08:30 EST | [US] | Retail Sales m/m | impact=high | {N.PRINTED_EARLIER_MARKER} (x) | est=0.0%",
        f"  2026-12-17 07:00 EST | [GB] | BoE Interest Rate Decision | impact=high | {N.PRINTED_TODAY_MARKER} (x) | est=4.25%",
        f"  2026-12-17 08:15 EST | [EU] | ECB Interest Rate Decision | impact=high | {N.PRINTED_TODAY_MARKER} (x) | est=2.9%",
        "  2026-12-17 08:30 EST | [US] | Unemployment Claims | impact=high | ACTUAL=220K | est=225K",
        f"  2026-12-17 08:30 EST | [US] | Philly Fed | impact=medium | {N.PRINTED_TODAY_MARKER} (x)",
    ])
    # 13:45 UTC = 8:45 AM ET: the ECB decision is 30 minutes old and waits
    got = N.released_without_actual(text, datetime(2026, 12, 17, 13, 45))
    assert got == ["[US] Retail Sales m/m (Wed Dec 16 8:30 AM ET)",
                   "[GB] BoE Interest Rate Decision (Thu Dec 17 7:00 AM ET)"]
    later = N.released_without_actual(text, datetime(2026, 12, 17, 14, 5))
    assert "[EU] ECB Interest Rate Decision (Thu Dec 17 8:15 AM ET)" in later


def test_ops_is_pinged_once_per_release_across_restarts(tmp_path):
    from github_bridge import jobs
    ctx = {"economic_calendar": "\n".join([
        "ECONOMIC EVENTS ALREADY RELEASED (belongs in RECAP, NEVER in WHAT TO WATCH):",
        f"  2026-12-16 08:30 EST | [US] | Retail Sales m/m | impact=high | {N.PRINTED_EARLIER_MARKER} (x) | est=0.0%",
    ])}
    now = datetime(2026, 12, 17, 13, 5)
    with patch.object(settings, "db_path", str(tmp_path / "reports.db")), \
            patch("discord_bot.ops_alert.ops_alert_sync") as ping:
        assert jobs._missing_actual_alert(ctx, now) == ["[US] Retail Sales m/m (Wed Dec 16 8:30 AM ET)"]
        assert jobs._missing_actual_alert(ctx, now + timedelta(minutes=20)) == []
        assert ping.call_count == 1
        # outside the hours before the pulse: nothing
        assert jobs._missing_actual_alert(ctx, datetime(2026, 12, 18, 18, 0)) == []
        # the next morning starts a new list
        assert jobs._missing_actual_alert(ctx, datetime(2026, 12, 18, 13, 5)) != []
