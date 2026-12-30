"""What the omni-calendar says about a report nobody confirms, a sheet
taller than usual, and an options expiry that is not the one asked for
(2026-12-30, the owner's review of the calendar)."""
import io
from unittest.mock import patch

from PIL import Image, ImageDraw

from report import calendar_caption as cap
from report import calendar_data as cd
from report import calendar_render as cr
from report import implied_move as im
from report.calendar_data import CalendarDay, EarnRow, EconRow


def _row(sym, cap_musd, confirmed, **kw):
    return EarnRow(symbol=sym, name=f"{sym.title()} Corp", cap_musd=cap_musd, implied_move=5.0,
                   session_confirmed=confirmed, **kw)


def _day(**kw):
    return CalendarDay(date_iso="2026-11-17", weekday_label="TUESDAY 11/17", is_holiday=False, **kw)


def _draw(day):
    drawn = []
    real = ImageDraw.ImageDraw.text

    def spy(self, xy, text, *a, **k):
        drawn.append((str(text), xy))
        return real(self, xy, text, *a, **k)

    with patch.object(ImageDraw.ImageDraw, "text", spy):
        png = cr.render_calendar_png(day)
    return Image.open(io.BytesIO(png)), drawn


def test_the_caption_states_a_session_only_when_it_is_confirmed():
    day = _day(bmo=[_row("HD", 400_000, True)],
               amc=[_row("BHP", 150_000, False, important=True), _row("QXO", 15_000, False)])
    text = cap.calendar_caption(day, today_iso="2026-11-16")
    assert "Before the open: HD" in text
    assert "After the close" not in text and "BHP" not in text and "QXO" not in text


def test_a_day_with_only_unconfirmed_names_is_not_a_bare_title():
    text = cap.calendar_caption(_day(amc=[_row("BHP", 150_000, False)]), today_iso="2026-11-16")
    assert text.endswith("Earnings, time not confirmed: BHP")


def test_an_unconfirmed_name_never_takes_the_cashtag():
    day = _day(bmo=[_row("HD", 400_000, True, important=True)],
               amc=[_row("BABA", 900_000, False, important=True)])
    assert cap.cashtag_name(day) == "HD"


def test_an_unconfirmed_name_is_drawn_in_a_section_of_its_own():
    day = _day(bmo=[_row("HD", 400_000, True)], amc=[_row("BHP", 150_000, False)],
               finnhub_only_kept=["BHP"])
    _img, drawn = _draw(day)
    at = {t: xy for t, xy in drawn}
    assert at["BHP*"][1] > at["HD"][1]
    assert cr.EMPTY_BAND_TEXT in at          # After Close holds nobody
    assert "* date not confirmed" in at
    # a time that is unknown on a date Nasdaq lists takes no asterisk
    _img, drawn = _draw(_day(bmo=[_row("HD", 400_000, True)], amc=[_row("GME", 10_000, False)]))
    texts = [t for t, _ in drawn]
    assert "GME" in texts and "* date not confirmed" not in texts


def test_a_day_with_every_time_confirmed_has_no_third_section():
    def heights(rows):
        return _draw(_day(bmo=[_row("HD", 400_000, True)], amc=rows))[0].height
    assert heights([_row("AMAT", 300_000, True)]) == 700 <= heights([_row("AMAT", 300_000, False)])


def test_a_day_that_needs_a_taller_sheet_gets_one():
    """The canvas stopped at 1,620 and cropped what was under it."""
    rows = [_row(f"S{i}", 1000.0 - i, True) for i in range(20)]
    econ = [EconRow(time_et="8:30", event=f"Release number {i}", impact="high", important=True) for i in range(24)]
    with patch.object(cr.log, "warning") as warn:
        img, drawn = _draw(_day(econ=econ, bmo=rows, amc=list(rows)))
    assert img.height > 1620 and warn.called
    lowest = max(xy[1] for _t, xy in drawn) / cr._S
    assert lowest < img.height - 40
    assert img.width == 1080


def _reconcile(dates):
    raw = [{"symbol": "CAG", "hour": "", "revenueEstimate": 2.8e9}, {"symbol": "FDX", "hour": "amc"}]
    return cd.reconcile_earnings("2026-12-17", raw, {"FDX": {"hour": "amc", "cap": 60_000.0}},
                                 lambda syms: {}, listed_elsewhere=lambda d, syms: {},
                                 report_dates=dates)


def test_a_finnhub_only_name_yahoo_dates_elsewhere_is_dropped():
    """The 12-17 sheet and its X post carried Conagra from Finnhub alone.
    It reports January 6."""
    out = _reconcile(lambda syms: {"CAG": {"2027-01-06"}} if "CAG" in syms else {})
    assert out["amc"] == ["FDX"] and "CAG" not in out["bmo"]
    assert out["finnhub_only_refused"] == {"CAG": "2027-01-06"}
    assert out["finnhub_only_kept"] == []


def test_yahoo_silent_failing_or_agreeing_keeps_the_name():
    def boom(syms):
        raise TimeoutError
    for dates in (lambda syms: {}, boom, lambda syms: {"CAG": {"2026-12-17"}}):
        out = _reconcile(dates)
        assert out["finnhub_only_kept"] == ["CAG"] and out["finnhub_only_refused"] == {}


def test_only_last_quarters_date_does_not_drop_a_name():
    """A list with no date near this report says nothing about it: the case
    the keep rule was written for (SpaceX, October)."""
    out = _reconcile(lambda syms: {"CAG": {"2026-09-24"}})
    assert out["finnhub_only_kept"] == ["CAG"] and out["finnhub_only_refused"] == {}


def test_yahoo_is_asked_once_for_both_directions():
    asked = []

    def dates(syms):
        asked.append(sorted(syms))
        return {}
    cd.reconcile_earnings("2026-12-17", [{"symbol": "CAG", "hour": "", "revenueEstimate": 2.8e9}],
                          {"FDX": {"hour": "amc", "cap": 60_000.0}}, lambda syms: {},
                          listed_elsewhere=lambda d, syms: {}, report_dates=dates)
    assert asked == [["CAG", "FDX"]]


def test_a_move_from_an_expiry_nobody_asked_for_is_not_printed():
    """The fetcher answers with the nearest expiry when the one asked for is
    missing from its second read. That straddle can end before the report."""
    def chain(expiry):
        leg = [{"strike": 100.0, "bid": 2.9, "ask": 3.1}]
        return {"underlying_spot_price": 100.0, "expiration_dates": ["2026-12-11", "2026-12-18"],
                "chain": {"expiration_iso": expiry, "calls": leg, "puts": leg}}
    for second, printed in (("2026-12-18", True), ("2026-12-11", False)):
        answers = iter([chain("2026-12-11"), chain(second)])
        with patch("report.market_data._fetch_yahoo_options_chain", lambda *a, **k: next(answers)):
            got = im.implied_move_pct("ORCL", "2026-12-14", "amc")
        assert (got is not None) is printed, (second, got)


def test_the_nasdaq_100_list_is_the_index_after_the_december_change():
    n = cd.NDX_TICKERS
    assert cd.NDX_AS_OF == "2026-12-21" and len(n) == 101
    assert {"ANT", "GM", "HLT", "KMB", "MDLN", "WMT"} <= n
    assert not {"ALNY", "CRWV", "DXCM", "MCHP", "ODFL", "KHC"} & n
