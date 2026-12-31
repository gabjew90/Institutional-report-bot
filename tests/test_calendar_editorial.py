"""The selection policy and phone sheet (2026-12-30). No network: every input is built here."""
import io

import pytest
from PIL import Image

from report import calendar_editorial as E
from report import calendar_sheet as S
from report.calendar_caption import X_LIMIT, x_length
from report.calendar_data import CalendarDay, EarnRow, EconRow, build_conference_rows

QUIET_DAY = "2026-12-08"      # no agency-schedule release that day


def _day(date_iso=QUIET_DAY, econ=(), bmo=(), amc=(), conf=(), **kw):
    kw.setdefault("is_holiday", False)
    d = CalendarDay(date_iso=date_iso, weekday_label="TUESDAY 12/8", **kw)
    d.econ = [EconRow(t, n, i, i == "high") for t, n, i in econ]
    d.bmo, d.amc, d.conferences = list(bmo), list(amc), list(conf)
    return d


def _co(sym, cap=20_000, move=5.0, confirmed=True):
    return EarnRow(sym, sym, float(cap), move, b"", confirmed)


def _why(e, what):
    return next(w for _, x, w in e.removed if x == what)


def test_parts_of_one_release_are_one_row():
    e = E.edit(_day("2026-12-04", econ=[
        ("8:30", "Average Hourly Earnings m/m", "high"), ("8:30", "Non-Farm Employment Change", "high"),
        ("8:30", "Unemployment Rate", "high")]))
    assert [(x.title, len(x.parts)) for x in e.events] == [("Jobs Report", 3)]
    e = E.edit(_day("2026-12-10", econ=[("8:30", n, "high") for n in ("Core CPI m/m", "CPI m/m", "CPI y/y")]))
    assert [x.title for x in e.events] == ["CPI & Core CPI"]
    e = E.edit(_day("2026-12-09", econ=[
        ("14:00", "Federal Funds Rate", "high"), ("14:00", "FOMC Economic Projections", "high"),
        ("14:00", "FOMC Statement", "high"), ("14:30", "FOMC Press Conference", "high")]))
    assert [(x.time_et, x.title, x.detail) for x in e.events] == [
        ("14:00", "Fed Rate Decision", "With new projections"), ("14:30", "Fed Press Conference", "")]


@pytest.mark.parametrize("name,shown", [
    ("Crude Oil Inventories", False), ("Factory Orders m/m", False), ("Trade Balance", False),
    ("ADP Weekly Employment Change", False), ("Final GDP q/q", False), ("Revised UoM Consumer Sentiment", False),
    ("Final Services PMI", False), ("ADP Non-Farm Employment Change", True), ("Advance GDP q/q", True),
    ("Prelim UoM Consumer Sentiment", True), ("Flash Services PMI", True), ("JOLTS Job Openings", True),
    ("Fed Chair Warsh Speaks", True)])
def test_routine_releases_and_revisions_are_left_out_with_a_reason(name, shown):
    e = E.edit(_day(econ=[("10:00", name, "low")]))
    assert bool(e.events) is shown
    assert shown or _why(e, name)


def test_a_release_nobody_classified_shows_only_when_the_feed_rates_it_high():
    assert E.edit(_day(econ=[("10:00", "Brand New Index", "high")])).events
    assert not E.edit(_day(econ=[("10:00", "Brand New Index", "medium")])).events


def test_the_agency_schedule_stands_in_only_where_the_live_feed_did_not_cover_the_day():
    for kw in ({"econ_available": False}, {"econ_partial_reason": "next_week"}, {"econ_partial_reason": "feed_down"}):
        assert [x.title for x in E.edit(_day("2026-12-10", **kw)).events] == ["CPI & Core CPI"]
    e = E.edit(_day("2026-12-10", econ=[("8:30", "Unemployment Claims", "medium")]))
    assert [x.title for x in e.events] == ["Jobless Claims"] and _why(e, "CPI & Core CPI") == E.NOT_IN_FEED
    assert not E.edit(_day("2026-12-10")).quiet       # the two disagree: no claim that nothing is due


def test_every_release_name_of_the_fallback_schedule_has_a_class():
    from report import fred_data as F
    names = list(F._RELEASE_EVENT_MAP.values()) + [n for n, _ in F._MEDIUM_RELEASES.values()]
    shown = lambda n, d: bool(E.edit(_day(d, econ=[("8:30", n, "medium")], econ_partial_reason="feed_down")).events)
    routine = {n for n in names if not shown(n, "2026-10-16")}
    assert routine == {"Housing Starts and Building Permits", "Trade Balance", "Industrial Production",
                       "New Home Sales", "Existing Home Sales", "Construction Spending"}
    # one FRED name covers every estimate: the later ones are routine
    assert not shown("GDP (Gross Domestic Product)", "2026-12-22")
    assert not shown("University of Michigan Consumer Sentiment", "2026-10-23")


def test_each_earnings_reason_and_no_minimum():
    big, small = _co("ZZBIG", 300_000), _co("ZZSML", 9_000, move=25.0)
    e = E.edit(_day(bmo=[big, small]))
    assert [p.symbol for p in e.bmo] == ["ZZBIG"]          # a large move is no reason
    assert E.edit(_day(bmo=[small]), {"ZZSML": 2}).bmo == []
    assert E.edit(_day(bmo=[small]), {"ZZSML": 3}).bmo[0].reasons == ("room",)
    assert E.edit(_day(bmo=[small]), {}, {"ZZSML": 3}).bmo[0].reasons == ("research",)
    assert E.edit(_day(bmo=[_co("COIN", 60_000)])).bmo[0].reasons[0] == "bellwether"
    assert E.edit(_day(bmo=[_co("NVS", 300_000)])).bmo == []
    assert E.edit(_day(bmo=[_co("ES", 25_000)]), {"ES": 9}).bmo == []      # the S&P future


def test_the_ceiling_and_the_share_classes():
    rows = [_co(f"ZZ{c}", 200_000 + i) for i, c in enumerate("ABCDEFGHIJK")]
    e = E.edit(_day(amc=rows))
    assert len(e.amc) == E.CEILING and len([1 for r in e.removed if "ceiling" in r[2]]) == 3
    e = E.edit(_day(amc=[_co("GOOGL", 3e6), _co("GOOG", 3e6)]))
    assert len(e.amc) == 1


def test_unconfirmed_dates_and_sessions():
    d = _day(amc=[_co("ORCL", 400_000, confirmed=False), _co("ZZSML", confirmed=False), _co("COIN", 60_000)])
    d.finnhub_only_kept = ["COIN"]
    e = E.edit(d)
    assert [p.symbol for p in e.tbd] == ["ORCL"] and not e.amc
    assert "date" in _why(e, "COIN") and "time" in _why(e, "ZZSML")
    assert "After close" not in S.caption(e, "2026-12-07")   # X never states a session for it


def test_one_release_listed_a_minute_apart_is_one_row():
    e = E.edit(_day("2026-12-10", econ=[("8:30", "CPI m/m", "high"), ("8:31", "Core CPI m/m", "high")]))
    assert len(e.events) == 1


def test_a_day_of_unconfirmed_sessions_is_capped_and_still_has_a_caption():
    rows = [_co(s, 3e6 - i, confirmed=False) for i, s in enumerate(
        ["AAPL", "MSFT", "GOOGL", "GOOG", "AMZN", "META", "NVDA", "TSLA", "ORCL", "COST"])]
    e = E.edit(_day(amc=rows))
    assert "GOOG" not in [p.symbol for p in e.tbd] and len(e.tbd) <= E.CEILING_MAJOR
    assert "Time TBD · $AAPL, MSFT" in S.caption(e, "2026-12-07")
    assert Image.open(io.BytesIO(S.render(e))).height >= 608
    down = S.caption(E.edit(_day(earnings_available=False)), "2026-12-07")
    assert "Earnings calendar unavailable" in down


def test_a_conference_needs_a_catalyst():
    def rows(*sessions):
        return build_conference_rows([{"conference": "Growth Summit", "tickers": t, "anchor": a, "time_local": h,
                                       "tz": "ET"} for t, a, h in sessions], QUIET_DAY)
    plain = (["INTC"], "INTC fireside chat", "09:00")
    assert not E.edit(_day(conf=rows(plain))).events
    # the row is the keynote's: its company and its start, not the first session's
    (r,) = rows(plain, (["NVDA", "MU"], "NVDA CEO keynotes", "13:00"))
    assert r.catalyst == "keynote" and r.catalyst_tickers == ["NVDA"] and set(r.tickers) == {"INTC", "NVDA", "MU"}
    v = E.edit(_day(conf=[r])).events[0]
    assert (v.title, v.detail, v.time_et) == ("Growth Summit keynote", "NVDA", r.catalyst_time_et)


def test_quiet_is_claimed_only_when_the_sources_answered():
    e = E.edit(_day())
    assert e.quiet and e.next_up[0] == ("2026-12-09", "Fed Rate Decision")
    down = E.edit(_day(econ_available=False))
    assert not down.quiet and down.econ_note
    assert not E.edit(_day(earnings_available=False)).quiet
    assert not E.edit(_day(econ_partial=True, econ_partial_reason="feed_down")).quiet
    monday = E.edit(_day(econ_partial=True, econ_partial_reason="next_week"))
    assert monday.quiet and "Major releases only" in monday.econ_note
    apple = _day(amc=[_co("AAPL", 3e6)])
    apple.finnhub_only_kept = ["AAPL"]
    assert not E.edit(apple).quiet           # left out for its date, which is not a quiet day
    assert "No major scheduled catalysts" in S.caption(e, "2026-12-07")
    assert "No major" not in S.caption(down, "2026-12-07")


@pytest.mark.parametrize("day", [
    _day(), _day("2026-12-24"), _day("2026-12-25", is_holiday="Christmas"), _day(econ_available=False),
    _day("2026-12-10", econ=[("8:30", "CPI m/m", "high")], bmo=[_co(f"ZZ{c}", 250_000) for c in "ABCDEFGH"],
         amc=[_co("COIN", 60_000, None), _co("ORCL", 400_000, confirmed=False)])])
def test_every_kind_of_day_draws_and_captions(day):
    e = E.edit(day)
    img = Image.open(io.BytesIO(S.render(e)))
    assert img.width == 1080 and 608 <= img.height <= 1400
    text = S.caption(e, "2026-12-07")
    assert x_length(text) <= X_LIMIT and text.count("$") <= 1 and "#" not in text
