"""Second-source report-date check on the omni-calendar (2026-09-14).

The Monday 9/14 sheet listed Cracker Barrel before the open with a
straddle; the company had announced Wednesday 9/23 on 9/9 and Finnhub
still carried the stale date. A Finnhub row now needs Nasdaq's
calendar to list the symbol for the same date. When Nasdaq is down,
the sheet keeps Finnhub alone.
"""
import sys
from unittest.mock import patch

import db
from report import calendar_data as cd
from report import news_data as nd

ROWS = [{"symbol": "CBRL", "hour": "bmo"}, {"symbol": "PLAY", "hour": "amc"},
        {"symbol": "KMTS", "hour": "amc"}]
CAPS = {"CBRL": {"cap": 1102.0, "name": "Cracker Barrel Old Country Store Inc"},
        "PLAY": {"cap": 287.0, "name": "Dave and Buster's Entertainment, Inc"},
        "KMTS": {"cap": 1340.0, "name": "Kestra Medical Technologies Ltd"}}


def _rows(syms, caps=None):
    """Nasdaq rows fixture: session unknown, cap 0 unless given ($M)."""
    if syms is None:
        return None
    return {s: {"hour": "", "cap": float((caps or {}).get(s, 0))} for s in syms}


def _build(nasdaq):
    with patch.object(nd, "fetch_earnings_calendar_all", lambda d: [dict(r) for r in ROWS]), \
         patch.object(nd, "fetch_us_econ_events_for_date", lambda d: []), \
         patch.object(nd, "fetch_nasdaq_earnings_rows", lambda d: nasdaq), \
         patch.object(cd, "_resolve_caps", lambda syms: {s: CAPS[s] for s in syms if s in CAPS}), \
         patch.object(cd, "_implied_move_fetch", lambda s, d, session=None: 9.0), \
         patch.object(cd, "_MOVE_PACE_S", 0), \
         patch.object(cd, "_has_options", lambda s: True), \
         patch.object(cd, "_resolve_logos", lambda syms, caps: {}), \
         patch.object(db, "recently_covered_tickers", lambda days=7: set()), \
         patch.object(db, "conference_sessions_for_date", lambda d, **kw: []):
        return cd.build_calendar_day("2026-09-14")


def test_a_row_nasdaq_does_not_list_for_the_date_is_dropped_and_recorded():
    day = _build(_rows({"PLAY", "KMTS", "RLGT", "HAIN"}))
    shown = [r.symbol for r in day.bmo + day.amc]
    assert "CBRL" not in shown, shown
    assert shown == ["KMTS", "PLAY"], shown
    assert day.date_unconfirmed == ["CBRL"]


def test_nasdaq_unavailable_keeps_finnhub_alone():
    day = _build(None)
    shown = sorted(r.symbol for r in day.bmo + day.amc)
    assert shown == ["CBRL", "KMTS", "PLAY"], shown
    assert day.date_unconfirmed == []


def test_a_lower_case_finnhub_symbol_still_matches():
    rows = [{"symbol": "cbrl", "hour": "bmo"}]
    with patch.object(nd, "fetch_earnings_calendar_all", lambda d: rows), \
         patch.object(nd, "fetch_us_econ_events_for_date", lambda d: []), \
         patch.object(nd, "fetch_nasdaq_earnings_rows", lambda d: _rows({"CBRL"})), \
         patch.object(cd, "_resolve_caps", lambda syms: {s: {"cap": 1102.0, "name": "Cracker Barrel"} for s in syms}), \
         patch.object(cd, "_implied_move_fetch", lambda s, d, session=None: 9.0), \
         patch.object(cd, "_MOVE_PACE_S", 0), \
         patch.object(cd, "_has_options", lambda s: True), \
         patch.object(cd, "_resolve_logos", lambda syms, caps: {}), \
         patch.object(db, "recently_covered_tickers", lambda days=7: set()), \
         patch.object(db, "conference_sessions_for_date", lambda d, **kw: []):
        day = cd.build_calendar_day("2026-09-14")
    assert [r.symbol for r in day.bmo] == ["cbrl"] and day.date_unconfirmed == []


def test_fetcher_parses_the_nasdaq_payload_and_treats_empty_as_unavailable():
    import io
    import json

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    payload = {"data": {"rows": [{"symbol": "PLAY", "time": "time-after-hours", "marketCap": "$287,000,000"},
                                 {"symbol": "kmts", "time": "time-not-supplied"},
                                 {"symbol": "GIS", "time": "time-pre-market", "marketCap": "$19,556,745,200", "name": "General Mills, Inc."}]}}
    with patch("urllib.request.urlopen", lambda req, timeout=15: _Resp(json.dumps(payload).encode())):
        rows = nd.fetch_nasdaq_earnings_rows("2026-09-14")
        assert rows == {"PLAY": {"hour": "amc", "cap": 287.0, "name": ""},
                        "KMTS": {"hour": "", "cap": 0.0, "name": ""},
                        "GIS": {"hour": "bmo", "cap": 19556.7452, "name": "General Mills, Inc."}}, rows
    with patch("urllib.request.urlopen", lambda req, timeout=15: _Resp(b'{"data": {"rows": []}}')):
        assert nd.fetch_nasdaq_earnings_rows("2026-09-14") is None
    with patch("urllib.request.urlopen", side_effect=OSError("down")):
        assert nd.fetch_nasdaq_earnings_rows("2026-09-14") is None


def test_the_calendar_job_path_calls_the_check():
    import inspect
    src = inspect.getsource(cd.build_calendar_day)
    # the check moved into reconcile_earnings, shared with /ask's slate tool
    # (2026-10-18 audit A2)
    assert "reconcile_earnings(date_iso, raw, _nasdaq_rows_for(date_iso)" in src
    assert src.index("fetch_earnings_calendar_all(date_iso)") < src.index("_nasdaq_rows_for(date_iso)")
    assert "fetch_nasdaq_earnings_rows(date_iso)" in inspect.getsource(cd._nasdaq_rows_for)


# 2026-09-16: the reverse case. Finnhub parked General Mills on an
# estimated 9/15; Nasdaq carried the announced 9/23 with the session.
# The check only removed rows, so the real date never reached the sheet.

def test_a_nasdaq_only_name_above_the_cap_floor_is_added_with_its_session():
    nasdaq = {"PLAY": {"hour": "", "cap": 0.0}, "KMTS": {"hour": "", "cap": 0.0},
              "GIS": {"hour": "bmo", "cap": 19556.0}, "NEOV": {"hour": "amc", "cap": 194.0}}
    caps = dict(CAPS, GIS={"cap": 19556.0, "name": "General Mills, Inc."})
    with patch.dict(CAPS, caps):
        day = _build(nasdaq)
    assert [r.symbol for r in day.bmo] == ["GIS"], [r.symbol for r in day.bmo]
    assert "NEOV" not in [r.symbol for r in day.bmo + day.amc]
    assert day.nasdaq_only_added == ["GIS"]
    assert day.date_unconfirmed == ["CBRL"]


if __name__ == "__main__":
    sys.exit("run via: py -3.12 tests/run_tests.py")


def test_an_added_name_survives_a_failed_finnhub_profile_on_nasdaq_cap_and_name():
    # Review 2026-09-17: the added row went through _resolve_caps, and a
    # failed profile call (cached as 0) dropped an unconfirmed-session
    # name after it was logged as added, while "+N more" still counted it.
    nasdaq = {"PLAY": {"hour": "", "cap": 0.0, "name": ""}, "KMTS": {"hour": "", "cap": 0.0, "name": ""},
              "GIS": {"hour": "", "cap": 19556.0, "name": "General Mills, Inc."}}
    day = _build(nasdaq)  # CAPS has no GIS: the profile fetch failed
    gis = [r for r in day.amc if r.symbol == "GIS"]
    assert gis and gis[0].cap_musd == 19556.0 and gis[0].name == "General Mills, Inc.", [r.symbol for r in day.amc]
    assert day.dropped_amc == 0
    assert day.nasdaq_only_added == ["GIS"]


def test_nasdaq_session_fills_a_blank_finnhub_hour_and_wins_a_conflict():
    # 2026-09-17: Finnhub had Darden and General Mills with no session and
    # Accenture after the close; Nasdaq had all three before the open.
    rows = [{"symbol": "DRI", "hour": ""}, {"symbol": "ACN", "hour": "amc"}, {"symbol": "COST", "hour": "amc"}]
    nasdaq = {"DRI": {"hour": "bmo", "cap": 23700.0, "name": "Darden Restaurants, Inc."},
              "ACN": {"hour": "bmo", "cap": 126600.0, "name": "Accenture plc"},
              "COST": {"hour": "amc", "cap": 396400.0, "name": "Costco Wholesale Corporation"}}
    caps = {s: {"cap": nasdaq[s]["cap"], "name": nasdaq[s]["name"]} for s in nasdaq}
    with patch.object(nd, "fetch_earnings_calendar_all", lambda d: [dict(r) for r in rows]),          patch.object(nd, "fetch_us_econ_events_for_date", lambda d: []),          patch.object(nd, "fetch_nasdaq_earnings_rows", lambda d: nasdaq),          patch.object(cd, "_resolve_caps", lambda syms: {s: caps[s] for s in syms if s in caps}),          patch.object(cd, "_implied_move_fetch", lambda s, d, session=None: 4.0),          patch.object(cd, "_MOVE_PACE_S", 0),          patch.object(cd, "_has_options", lambda s: True),          patch.object(cd, "_resolve_logos", lambda syms, caps: {}),          patch.object(db, "recently_covered_tickers", lambda days=7: set()),          patch.object(db, "conference_sessions_for_date", lambda d, **kw: []):
        day = cd.build_calendar_day("2026-09-24")
    assert [r.symbol for r in day.bmo] == ["ACN", "DRI"], [r.symbol for r in day.bmo]
    assert all(r.session_confirmed for r in day.bmo)
    assert [r.symbol for r in day.amc] == ["COST"]
    assert day.session_from_nasdaq == ["DRI", "ACN"]



# 2026-12-01 (audit runs 14 and 15): BHP was on the 11-24 and 12-01 sheets
# and their X posts from Nasdaq's calendar alone. Yahoo lists its next
# report in February 2027. A name only Nasdaq lists needs Yahoo to agree.

def test_a_nasdaq_only_name_yahoo_dates_elsewhere_is_not_added():
    nasdaq = {"PLAY": {"hour": "", "cap": 0.0}, "KMTS": {"hour": "", "cap": 0.0},
              "BHP": {"hour": "", "cap": 186154.0, "name": "BHP Group Ltd"},
              "TCOM": {"hour": "amc", "cap": 25622.0, "name": "Trip.com Group Ltd"},
              "GIS": {"hour": "bmo", "cap": 19556.0, "name": "General Mills, Inc."}}
    seen = []

    def dates(syms):
        seen.extend(syms)
        # BHP elsewhere, TCOM on the date, GIS: Yahoo silent
        return {"BHP": {"2026-08-18", "2027-02-15"}, "TCOM": {"2026-09-15", "2026-12-01"}}

    raw = [dict(r) for r in ROWS]
    rec = cd.reconcile_earnings("2026-12-01", raw, nasdaq,
                                lambda syms: {s: CAPS[s] for s in syms if s in CAPS},
                                listed_elsewhere=lambda d, s: {}, report_dates=dates)
    assert sorted(seen) == ["BHP", "GIS", "TCOM"]
    assert rec["nasdaq_only_added"] == ["GIS", "TCOM"]
    assert rec["nasdaq_only_refused"] == {"BHP": "2027-02-15"}
    assert "BHP" not in rec["bmo"] + rec["amc"]


def test_the_yahoo_check_is_skipped_offline_and_when_nothing_is_nasdaq_only():
    assert cd.yahoo_report_dates(["BHP"]) == {}      # tests run offline
    called = []
    rec = cd.reconcile_earnings("2026-12-01", [dict(r) for r in ROWS], _rows({"CBRL", "PLAY", "KMTS"}),
                                lambda syms: {}, listed_elsewhere=lambda d, s: {},
                                report_dates=lambda syms: called.append(syms) or {})
    assert called == [] and rec["nasdaq_only_refused"] == {}
