"""report/calendar_post.py: what Discord and X are both given (2026-12-30).
No network: the feeds, the option chains and the logos are stubbed."""
import json
from datetime import datetime, timedelta, timezone

import pytest

import db
from report import calendar_data as cd
from report import calendar_post as P
from report.calendar_data import CalendarDay, EarnRow, EconRow

DAY = "2026-12-08"            # no agency-schedule release that day
NOW = datetime(2026, 12, 7, 20, tzinfo=timezone.utc)


def _row(sym, cap=20_000, confirmed=True):
    return EarnRow(sym, sym, float(cap), None, b"", confirmed)


@pytest.fixture
def feeds(monkeypatch):
    """`feeds(day)` makes the job build from `day`. Returns what was priced."""
    priced = []

    def go(day, members=None):
        def build(date_iso, full=False):
            assert full, "the selection needs every company, not the 15 largest"
            return day
        monkeypatch.setattr(cd, "build_calendar_day", build)
        monkeypatch.setattr(cd, "_MOVE_PACE_S", 0)
        monkeypatch.setattr(cd, "_implied_move_fetch", lambda s, d, session="amc": priced.append((s, session)) or 7.5)
        monkeypatch.setattr(cd, "_resolve_logos", lambda syms, profiles: {})
        monkeypatch.setattr(P, "room_members", members if callable(members) else lambda: members or {})
        monkeypatch.setattr(P, "bank_coverage", lambda: {})
        return priced
    return go


def _day(**kw):
    kw.setdefault("is_holiday", False)
    return CalendarDay(date_iso=DAY, weekday_label="TUESDAY 12/8", **kw)


def test_only_the_chosen_names_are_priced_and_both_posts_carry_them(feeds):
    d = _day()
    d.bmo = [_row("ZZBIG", 300_000)] + [_row(f"ZQ{a}{b}", 9_000 - i) for i, (a, b) in enumerate(
        (a, b) for a in "ABCDE" for b in "ABCDE")] + [_row("ZZROOM", 400)]
    d.amc = [_row("ORCL", 400_000, confirmed=False), _row("ZZSML")]
    d.econ = [EconRow("10:00", "Factory Orders m/m", "low", False)]
    priced = feeds(d, {"ZZROOM": 3})
    post = P.build(DAY)
    # the room's name was past the old 15-name cut
    assert [r.symbol for r in post.day.bmo] == ["ZZBIG", "ZZROOM"]
    assert sorted(priced) == [("ZZBIG", "bmo"), ("ZZROOM", "bmo")]
    assert post.day.bmo[0].implied_move == 7.5 and post.png[:4] == b"\x89PNG"
    assert "$ZZBIG, ZZROOM" in post.caption and "ZZSML" not in post.caption and "ZQAA" not in post.caption
    assert post.day.dropped_bmo == 25 and post.day.dropped_amc == 1
    # the record keeps every release, what was left out and why
    rec = json.loads(post.lineup_json())
    assert [r["event"] for r in rec["econ"]] == ["Factory Orders m/m"]
    assert [r["symbol"] for r in rec["amc"]] == ["ORCL"] and rec["edition"]["tbd"] == ["ORCL"]
    assert rec["edition"]["reasons"]["ZZROOM"] == ["room"]
    assert any(x[1] == "ZZSML" for x in rec["edition"]["removed"])


def test_the_signature_follows_what_is_shown(feeds):
    def sig(econ, bmo):
        d = _day()
        d.econ, d.bmo = [EconRow("10:00", n, "low", False) for n in econ], [_row(s, c) for s, c in bmo]
        feeds(d)
        return P.build(DAY).signature()
    base = sig(["JOLTS Job Openings"], [("ZZBIG", 300_000)])
    assert base == sig(["JOLTS Job Openings", "Factory Orders m/m"], [("ZZBIG", 300_000), ("ZZSML", 900)])
    assert base != sig([], [("ZZBIG", 300_000)])
    assert base != sig(["JOLTS Job Openings"], [])


def test_a_lost_signal_or_price_costs_that_reason_and_never_the_sheet(feeds, monkeypatch):
    d = _day()
    d.bmo = [_row("ZZBIG", 300_000)]

    def boom(*a, **k):
        raise RuntimeError("down")
    feeds(d, boom)
    monkeypatch.setattr(cd, "_implied_move_fetch", boom)
    monkeypatch.setattr(cd, "_resolve_logos", boom)
    post = P.build(DAY)
    assert [(r.symbol, r.implied_move) for r in post.day.bmo] == [("ZZBIG", None)]
    assert "$ZZBIG" in post.caption


def test_x_gets_a_quiet_day_and_never_a_heading_alone(feeds):
    feeds(_day())
    assert "No major scheduled catalysts" in P.build(DAY).caption
    feeds(_day(earnings_available=False))
    assert P.build(DAY).caption is None
    feeds(_day(is_holiday="Test Day"))
    assert P.build(DAY).caption is None


def test_the_switch_returns_the_long_sheet(monkeypatch):
    d = _day()
    d.bmo = [_row("ZZSML", 900)]
    monkeypatch.setattr("config.settings.calendar_full_sheet", True)
    monkeypatch.setattr(cd, "build_calendar_day", lambda date_iso: d)
    post = P.build(DAY)
    assert post.edition is None and "ZZSML" in post.caption
    assert post.signature() == cd.lineup_signature(d) and post.lineup_json() == cd.lineup_json(d)


def test_the_full_day_keeps_every_company_and_prices_none(monkeypatch):
    raw = [{"symbol": f"ZQ{a}{b}", "hour": "amc"} for a in "ABCDE" for b in "ABCDE"]
    syms = [r["symbol"] for r in raw]
    monkeypatch.setattr(cd.news_data, "fetch_us_econ_events_for_date", lambda d: [])
    monkeypatch.setattr(cd.news_data, "ff_feed_covers", lambda d: True)
    monkeypatch.setattr(cd.news_data, "fetch_earnings_calendar_all", lambda d: raw)
    monkeypatch.setattr(cd, "_nasdaq_rows_for", lambda d: {})
    monkeypatch.setattr(cd, "reconcile_earnings", lambda *a: {
        "bmo": [], "amc": syms, "confirmed": {s: True for s in syms}, "caps": {}, "date_unconfirmed": [],
        "nasdaq_only_added": [], "session_from_nasdaq": [], "finnhub_only_kept": [], "listed_elsewhere": {},
        "nasdaq_only_refused": [], "finnhub_only_refused": []})

    def no(*a, **k):
        raise AssertionError("priced or drew a name nobody chose")
    monkeypatch.setattr(cd, "_implied_move_fetch", no)
    monkeypatch.setattr(cd, "_resolve_logos", no)
    assert len(cd.build_calendar_day(DAY, full=True).amc) == 25


def _say(mid, author, text, channel=1, hours=1):
    db.get_connection().execute(
        "INSERT INTO chat_messages (discord_message_id, channel_id, channel_name, author_id, content, posted_at) "
        "VALUES (?,?,?,?,?,?)", (mid, channel, "c", author, text, (NOW - timedelta(hours=hours)).isoformat()))


def test_room_interest_counts_members_and_needs_one_plain_mention():
    conn = db.get_connection()
    conn.execute("DELETE FROM chat_messages")
    try:
        for i, (who, text, ch, hrs) in enumerate([
                (1, "$DDOG into the print", 1, 1), (1, "$DDOG again", 1, 2), (2, "fc ddog", 1, 3),
                (3, "DDOG looks fine", 1, 4),
                (4, "$DDOG", P._OFF_TOPIC_CHANNELS[0], 1), (5, "$DDOG", 1, 24 * 15),
                (1, "ANET reports soon", 1, 1), (2, "ANET", 1, 1), (3, "ANET", 1, 1)]):
            _say(9_000 + i, who, text, ch, hrs)
        conn.commit()
        got = P.room_members(NOW)
        # a question counts for its own words, not for the message it answers
        for n, (who, q, ch) in enumerate([(7, '[MESSAGE BEING REPLIED TO \u2014 from x \u2014 user_id 1]\n"$DDOG calls"\n\nthoughts?', 1),
                                          (8, "$DDOG?", P._OFF_TOPIC_CHANNELS[0]), (9, "is DDOG a buy", 1)]):
            conn.execute("INSERT INTO ask_bot_answers (asker_user_id, channel_id, question, answer, answered_at) "
                         "VALUES (?,?,?,'a','2026-12-07 19:00:00')", (who, ch, q))
        conn.commit()
        assert P.room_members(NOW)["DDOG"] == 4
        assert got["DDOG"] == 3 and "ANET" not in got
    finally:
        conn.execute("DELETE FROM chat_messages")
        conn.execute("DELETE FROM ask_bot_answers WHERE answered_at = '2026-12-07 19:00:00'")
        conn.commit()


def test_one_bank_is_counted_once_and_a_relay_is_no_bank(monkeypatch):
    monkeypatch.setattr(db, "earnings_coverage", lambda days: {"ZZA": {
        "Mizuho", "Mizuho Securities USA", "Bank of America", "BofA", "ZeroHedge summarizing JPMorgan",
        "Zero Hedge , analyzing HSBC", "The Market Ear", "Reuters", ""}, "ZZB": {
        "JPMorgan", "J.P. Morgan Market Intelligence", "JP Morgan", "Citi", "Citigroup", "GS", "Goldman Sachs",
        "Morgan Stanley", "Bank J. Safra Sarasin", "J. Safra Sarasin", "RBC Capital Markets", "Royal Bank of Canada",
        "Citizens JMP"}})
    assert P.bank_coverage() == {"ZZA": 2, "ZZB": 7}


# ---- Nasdaq down (it stopped answering on 2026-12-29) --------------------
@pytest.fixture
def no_nasdaq(monkeypatch):
    """`no_nasdaq(finnhub_nearby, yahoo)` stubs the two sources left."""
    def go(nearby, yahoo):
        monkeypatch.setattr(P.news_data, "fetch_earnings_calendar_all", lambda a, b=None: nearby)
        monkeypatch.setattr(P, "BELLWETHERS", frozenset({"ZZTSM"}))
        monkeypatch.setattr(P.news_data, "_MAJOR_TICKERS", set())
        monkeypatch.setattr("report.calendar_editorial.BELLWETHERS", frozenset({"ZZTSM"}))
        monkeypatch.setattr(db, "get_market_caps", lambda syms, max_age_days=7: {
            s: {"cap": 300_000.0, "name": s} for s in syms if s != "ZZTINY"})
        monkeypatch.setattr(cd, "yahoo_report_dates", lambda syms, budget_s=0: {
            s: yahoo[s] for s in syms if s in yahoo})
    return go


def test_without_nasdaq_yahoo_decides_the_date_and_the_session(feeds, no_nasdaq):
    d = _day(nasdaq_checked=False)
    d.amc = [_row("ZZJPM", 800_000), _row("ZZDAL", 300_000), _row("ZZLOST", 300_000), _row("ZZSML")]
    feeds(d)
    no_nasdaq([{"symbol": "ZZGE", "hour": "amc"}, {"symbol": "ZZTINY", "hour": "bmo"}],
              {"ZZJPM": {DAY: "bmo"}, "ZZDAL": {"2026-12-09": "bmo", "2026-09-09": "bmo"},
               "ZZGE": {DAY: "bmo"}, "ZZTSM": {DAY: "amc"}, "ZZTINY": {DAY: "bmo"}})
    post = P.build(DAY)
    assert {p.symbol for p in post.edition.bmo} == {"ZZJPM", "ZZGE"}
    assert [p.symbol for p in post.edition.amc] == ["ZZTSM"]      # Finnhub had no row for it at all
    assert d.finnhub_only_refused == {"ZZDAL": "2026-12-09"}
    assert ("amc", "ZZLOST", "report date not confirmed") in post.edition.removed
    assert "ZZDAL" not in post.caption and "ZZLOST" not in post.caption


def test_the_day_s_own_rows_are_asked_first_and_again_when_yahoo_is_slow(feeds, no_nasdaq, monkeypatch):
    d = _day(nasdaq_checked=False)
    d.bmo = [_row("ZZWFC", 300_000)]
    feeds(d)
    no_nasdaq([], {})
    asked = []

    def yahoo(syms, budget_s=0):
        asked.append(list(syms))
        return {s: {DAY: "bmo"} for s in syms} if len(asked) > 1 else {}
    monkeypatch.setattr(cd, "yahoo_report_dates", yahoo)
    assert "ZZWFC" in {p.symbol for p in P.build(DAY).edition.bmo}
    assert asked == [["ZZWFC"], ["ZZTSM"], ["ZZWFC"]]


def test_a_name_dated_elsewhere_does_not_spoil_a_quiet_day_and_an_undated_one_does(feeds, no_nasdaq):
    for yahoo, quiet in (({"ZZDAL": {"2026-12-09": "bmo"}, "ZZTSM": {"2027-01-14": "bmo"}}, True),
                         ({"ZZTSM": {"2027-01-14": "bmo"}}, False)):
        d = _day(nasdaq_checked=False)
        d.amc = [_row("ZZDAL", 300_000)]
        feeds(d)
        no_nasdaq([], yahoo)
        assert P.build(DAY).edition.quiet is quiet


def test_with_yahoo_down_too_finnhub_stands_and_with_nasdaq_up_nothing_is_asked(feeds, no_nasdaq, monkeypatch):
    d = _day(nasdaq_checked=False)
    d.amc = [_row("ZZJPM", 800_000)]
    feeds(d)
    no_nasdaq([], {})
    assert [p.symbol for p in P.build(DAY).edition.amc] == ["ZZJPM"]
    d = _day()
    d.amc = [_row("ZZJPM", 800_000)]
    feeds(d)
    monkeypatch.setattr(cd, "yahoo_report_dates", lambda *a, **k: pytest.fail("Nasdaq answered"))
    assert [p.symbol for p in P.build(DAY).edition.amc] == ["ZZJPM"]


def test_yahoo_clock_gives_the_session():
    assert [cd._session_of(t) for t in ("02:00", "08:00", "16:00", "17:30", "12:00", "00:00")] == [
        "bmo", "bmo", "amc", "amc", "", ""]
