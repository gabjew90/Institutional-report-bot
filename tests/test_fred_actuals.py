"""FRED actuals must be the print, or nothing (2026-09-11).

One minute after the August 2026 CPI release, /ask answered "what was
the economic print" with +0.07% m/m and 3.52% y/y. BLS printed +0.4%
and 3.4%. Two defects, both in report/fred_data.py:

1. FRED had not yet posted August, and the 75-day staleness guard let
   July's observation ride on the August row as its "actual".
2. FRED has no October 2025 CPI (the shutdown month), so "12
   observations back" was 13 months back and every year-over-year the
   feed produced was a 13-month change (3.69% for August once FRED
   updated, against the printed 3.4%).
"""
import sys
from unittest.mock import patch

from report import fred_data as F

# FRED's CPIAUCNS window as fetched on 2026-09-11 (newest first). Note
# the missing 2025-10 observation.
NSA = [("2026-08", 334.98), ("2026-07", 333.918), ("2026-06", 333.952), ("2026-05", 335.123),
       ("2026-04", 333.02), ("2026-03", 330.213), ("2026-02", 326.785), ("2026-01", 325.252),
       ("2025-12", 324.054), ("2025-11", 324.122), ("2025-09", 324.8), ("2025-08", 323.976),
       ("2025-07", 323.048), ("2025-06", 322.561)]


def _obs(pairs):
    return {"observations": [{"date": f"{d}-01", "value": str(v)} for d, v in pairs]}


def _with(pairs):
    F._OBS_CACHE.clear()
    return patch("config.settings.fred_api_key", "k"), patch("report.fred_data._fred_get", return_value=_obs(pairs))


def test_month_shift_and_reference_period():
    assert F.month_shift("2026-08", -12) == "2025-08"
    assert F.month_shift("2026-01", -1) == "2025-12"
    assert F.month_shift("2025-12", 1) == "2026-01"
    assert F.reference_period("2026-09-11T12:30:00") == "2026-08"
    assert F.reference_period("2026-01-14T13:30:00") == "2025-12"


def test_year_over_year_uses_the_calendar_month_not_the_index():
    a, b = _with(NSA)
    with a, b:
        v, period = F._compute_actual("CPIAUCNS", "yoy_pct")
    # 2025-08 is in the window, so the true 12-month change exists
    assert period == "2026-08" and v == round((334.98 / 323.976 - 1) * 100, 2) == 3.4
    # drop the true base month: the index-based code would have used
    # 2025-07 and reported 3.69; the date-based code reports nothing
    a, b = _with([p for p in NSA if p[0] != "2025-08"])
    with a, b:
        v, period = F._compute_actual("CPIAUCNS", "yoy_pct")
    assert v is None and period is None


def test_month_over_month_needs_the_previous_calendar_month():
    a, b = _with(NSA)
    with a, b:
        v, _ = F._compute_actual("CPIAUCNS", "mom_pct")
    assert v == 0.32
    a, b = _with([p for p in NSA if p[0] != "2026-07"])
    with a, b:
        v, _ = F._compute_actual("CPIAUCNS", "mom_pct")
    assert v is None
    a, b = _with([("2026-08", 159.9), ("2026-06", 159.5)])
    with a, b:
        v, _ = F._compute_actual("PAYEMS", "m_change")
    assert v is None, "a level change across a missing month is not the monthly print"


def test_the_0831_scenario_attaches_nothing_when_fred_lags_the_release():
    """CPI row for 2026-09-11 08:30 ET, FRED still ending at July: the
    July figures must NOT become the August 'actual'."""
    july_only = [p for p in NSA if p[0] != "2026-08"]
    rows = [{"event": "CPI y/y", "country": "US", "time": "2026-09-11T12:30:00",
             "actual": None, "unit": "%", "source": "forexfactory"},
            {"event": "CPI m/m", "country": "US", "time": "2026-09-11T12:30:00",
             "actual": None, "unit": "%", "source": "forexfactory"}]
    a, b = _with(july_only)
    with a, b, patch("report.fred_data.datetime") as dt:
        from datetime import datetime as real_dt
        dt.utcnow.return_value = real_dt(2026, 9, 11, 12, 31)
        dt.strptime = real_dt.strptime
        out = F.enrich_rows_with_fred_actuals(rows)
    assert out[0]["actual"] is None and out[1]["actual"] is None
    assert "actual_period" not in out[0]
    # once August lands, the row carries August and names it
    a, b = _with(NSA)
    with a, b, patch("report.fred_data.datetime") as dt:
        from datetime import datetime as real_dt
        dt.utcnow.return_value = real_dt(2026, 9, 11, 13, 0)
        dt.strptime = real_dt.strptime
        out = F.enrich_rows_with_fred_actuals(rows)
    assert out[0]["actual"] == 3.4 and out[0]["actual_period"] == "2026-08"
    assert out[1]["actual"] == 0.32


def _gdp_fill(time, pairs, now):
    rows = [{"event": "Final GDP q/q", "country": "US", "time": time,
             "actual": None, "unit": "%", "source": "forexfactory"}]
    a, b = _with(pairs)
    with a, b, patch("report.fred_data.datetime") as dt:
        from datetime import datetime as real_dt
        dt.utcnow.return_value = real_dt(*now)
        dt.strptime = real_dt.strptime
        return F.enrich_rows_with_fred_actuals(rows)[0]


def test_reference_quarter():
    assert F.reference_quarter("2026-12-23T13:30:00") == "2026-07"
    assert F.reference_quarter("2026-10-29T12:30:00") == "2026-07"
    assert F.reference_quarter("2027-01-28T13:30:00") == "2026-10"
    assert F.reference_quarter("2026-06-25T12:30:00") == "2026-01"


def test_final_gdp_estimate_fills_176_days_after_its_quarter_starts():
    # 2026-12-23: final Q3 GDP (dated Jul 1, 175 days earlier) was refused
    # by the old 160-day window and never filled.
    row = _gdp_fill("2026-12-23T13:30:00", [("2026-07", 4.4), ("2026-04", 3.8)], (2026, 12, 23, 14, 0))
    assert row["actual"] == 4.4 and row["actual_period"] == "2026-07"


def test_gdp_price_index_row_gets_no_real_gdp_figure():
    assert F._resolve_actual_series("Final GDP Price Index q/q") is None
    assert F._resolve_actual_series("Final GDP q/q")[0] == "A191RL1Q225SBEA"


def test_gdp_release_never_takes_the_previous_quarter():
    # Advance Q4 estimate before FRED posts Q4: Q3's figure is not that print.
    row = _gdp_fill("2027-01-28T13:30:00", [("2026-07", 4.4), ("2026-04", 3.8)], (2027, 1, 28, 13, 31))
    assert row["actual"] is None


def test_second_gdp_estimate_fills():
    rows = [{"event": "GDP q/q", "country": "US", "time": "2026-08-28T12:30:00",
             "actual": None, "unit": "%", "source": "forexfactory"}]
    a, b = _with([("2026-04", 3.0), ("2026-01", 2.1)])
    with a, b, patch("report.fred_data.datetime") as dt:
        from datetime import datetime as real_dt
        dt.utcnow.return_value = real_dt(2026, 9, 11, 13, 0)
        dt.strptime = real_dt.strptime
        out = F.enrich_rows_with_fred_actuals(rows)
    assert out[0]["actual"] == 3.0 and out[0]["actual_period"] == "2026-04"


def test_econ_injection_tells_the_model_what_past_no_data_means():
    from discord_bot import ask_router as R
    txt = R.inject_text(R.T_ECON, {"status": "ok", "events": [
        {"event": "CPI y/y", "status": "past_no_data", "consensus": 3.4, "prev": 3.4, "actual": None}]})
    assert "past_no_data" in txt and "never fill the actual from memory" in txt


if __name__ == "__main__":
    sys.exit("run via: py -3.12 tests/run_tests.py")


# ---- a slow FRED endpoint is skipped for a while (2026-12-10, 2026-12-17) --

def _clear_slow():
    F._SLOW["until"].clear()
    F._OBS_CACHE.clear()


def test_one_observation_timeout_skips_the_other_series_instead_of_waiting_for_each():
    calls = []

    def slow(req, timeout=None):
        calls.append(timeout)
        raise TimeoutError("The read operation timed out")

    _clear_slow()
    try:
        with patch("config.settings.fred_api_key", "k"), patch("urllib.request.urlopen", slow):
            assert F._fred_get("series/observations", {"series_id": "CPIAUCSL"}) is None
            assert F._fred_get("series/observations", {"series_id": "PAYEMS"}) is None
            assert F._fred_get("series/observations", {"series_id": "RSAFS"}) is None
        # one request went out, under the /ask calendar lookup's 8-second budget
        assert calls == [F._TIMEOUT_S] and F._TIMEOUT_S < 8
    finally:
        _clear_slow()


def test_a_schedule_timeout_does_not_skip_the_series_requests():
    """2026-12-17: the schedule request timed out 14 times between 6:04 and
    10:26 AM ET, every timeout skipped all of FRED for 90 s, and the pulse
    carried November retail sales as released with no figure."""
    sent = []

    def fake(req, timeout=None):
        url = req.full_url
        sent.append(url.split("?")[0].rsplit("/", 2)[-2:])
        if "releases/dates" in url:
            raise TimeoutError("The read operation timed out")
        raise AssertionError("observations are tested through _fred_get's result")

    _clear_slow()
    try:
        with patch("config.settings.fred_api_key", "k"), patch("urllib.request.urlopen", fake):
            assert F._fred_get("releases/dates", {}) is None
            assert F._skipped("releases/dates")
            assert not F._skipped("series/observations")
            assert F._fred_get("releases/dates", {}) is None
        assert sent == [["releases", "dates"]], "the skipped schedule sent no second request"
    finally:
        _clear_slow()


def _retail_rows():
    # Wednesday 2026-12-17, 8:30 ET: November retail sales.
    return [{"event": "Retail Sales m/m", "country": "US", "time": "2026-12-17T13:30:00",
             "actual": None, "unit": "%", "source": "forexfactory"}]


_RSAFS = {"observations": [{"date": "2026-11-01", "value": "735.0"},
                           {"date": "2026-10-01", "value": "730.0"}]}


def _run_enrich(rows, fake_urlopen, patient):
    from datetime import datetime as real_dt
    with patch("config.settings.fred_api_key", "k"), \
         patch("urllib.request.urlopen", fake_urlopen), \
         patch.object(F, "_RETRY_PAUSE_S", 0), \
         patch("report.fred_data.datetime") as dt:
        dt.utcnow.return_value = real_dt(2026, 12, 17, 14, 45)
        dt.strptime = real_dt.strptime
        return F.enrich_rows_with_fred_actuals(rows, patient=patient)


class _Resp:
    def __init__(self, payload):
        import json
        self._b = json.dumps(payload).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_a_released_series_is_retried_once_before_the_pulse():
    """The first RSAFS request times out; the pulse's context retries it
    once, through the skip, and the row carries the print."""
    n = {"obs": 0}

    def flaky(req, timeout=None):
        n["obs"] += 1
        if n["obs"] == 1:
            raise TimeoutError("The read operation timed out")
        return _Resp(_RSAFS)

    _clear_slow()
    try:
        out = _run_enrich(_retail_rows(), flaky, patient=True)
        assert out[0]["actual"] == 0.68 and out[0]["actual_period"] == "2026-11"
        assert n["obs"] == 2
    finally:
        _clear_slow()


def test_a_skipped_endpoint_does_not_drop_the_pulse_figure():
    """The endpoint is already skipped when the pulse's context is built
    (a timeout a minute earlier): the patient pass still sends one request."""
    n = {"obs": 0}

    def ok(req, timeout=None):
        n["obs"] += 1
        return _Resp(_RSAFS)

    _clear_slow()
    from datetime import datetime as real_dt, timedelta
    F._SLOW["until"]["series/observations"] = real_dt(2026, 12, 17, 14, 46)
    try:
        out = _run_enrich(_retail_rows(), ok, patient=True)
        assert out[0]["actual"] == 0.68 and n["obs"] == 1
    finally:
        _clear_slow()


def test_an_expired_cache_entry_does_not_hide_a_failed_request():
    """The pulse asked for RSAFS an hour ago (October's figure is cached,
    expired). Today's request times out: the retry must still run."""
    from datetime import datetime as real_dt
    n = {"obs": 0}

    def flaky(req, timeout=None):
        n["obs"] += 1
        if n["obs"] == 1:
            raise TimeoutError("The read operation timed out")
        return _Resp(_RSAFS)

    _clear_slow()
    F._OBS_CACHE["RSAFS"] = {"at": real_dt(2026, 12, 17, 13, 40),
                             "obs": [{"date": "2026-10-01", "value": 730.0},
                                     {"date": "2026-09-01", "value": 725.0}]}
    try:
        out = _run_enrich(_retail_rows(), flaky, patient=True)
        assert out[0]["actual"] == 0.68 and n["obs"] == 2
    finally:
        _clear_slow()


def test_ask_is_not_kept_waiting_by_the_retry():
    n = {"obs": 0}

    def slow(req, timeout=None):
        n["obs"] += 1
        raise TimeoutError("The read operation timed out")

    _clear_slow()
    try:
        out = _run_enrich(_retail_rows(), slow, patient=False)
        assert out[0]["actual"] is None and n["obs"] == 1
    finally:
        _clear_slow()


def test_a_series_that_answered_without_the_print_is_not_retried():
    """FRED answered but has not posted November yet: no retry, no fill."""
    n = {"obs": 0}
    october_only = {"observations": [{"date": "2026-10-01", "value": "730.0"},
                                     {"date": "2026-09-01", "value": "725.0"}]}

    def lagging(req, timeout=None):
        n["obs"] += 1
        return _Resp(october_only)

    _clear_slow()
    try:
        out = _run_enrich(_retail_rows(), lagging, patient=True)
        assert out[0]["actual"] is None and n["obs"] == 1
    finally:
        _clear_slow()


def test_an_error_that_comes_back_at_once_does_not_skip_fred():
    import urllib.error
    calls = []

    def refused(req, timeout=None):
        calls.append(1)
        raise urllib.error.HTTPError("u", 400, "Bad Request", None, None)

    _clear_slow()
    with patch("config.settings.fred_api_key", "k"), patch("urllib.request.urlopen", refused):
        assert F._fred_get("series/observations", {"series_id": "X"}) is None
        assert F._fred_get("series/observations", {"series_id": "Y"}) is None
    assert len(calls) == 2 and not F._SLOW["until"]
