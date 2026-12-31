"""Which entry a sale belongs to, and one sale posted twice (2026-12-31).

Invented trades that copy the shapes found in the log: until then a contract
was a ticker, a strike and a type, whatever expiry its rows named.
"""
import json
import pathlib
import sys
from datetime import date, datetime, timedelta

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import db  # noqa: E402
from analyst_log import positions as P  # noqa: E402
from analyst_log import tally as T  # noqa: E402

TODAY = date(2026, 12, 31)


def _r(at, action, expiry=None, price=None, gain=None, *, text=None, ticker="XYZ", strike=100.0, kind="call"):
    """`text` None is a screenshot, else the words of a text post."""
    return {"author_id": 7, "posted_at": f"{at}:00+00:00" if "T" in at else f"{at}T17:00:00+00:00",
            "ticker": ticker, "contract_type": kind, "strike": strike, "expiry": expiry, "action": action,
            "price": price, "gain_pct": gain, "caption": text or "",
            "extraction_source": "image" if text is None else "text"}


def _build(*rows):
    return P.build([dict(r, id=i + 1) for i, r in enumerate(rows)], TODAY)


def _got(*rows):
    return [(p["expiry"], p["status"], len(p["exits"])) for p in _build(*rows)]


def _tally(*rows):
    return T.build([dict(r, id=i + 1) for i, r in enumerate(rows)], since="2026-01-01", today=TODAY)


def test_a_sale_on_another_expiry_does_not_close_the_expired_entry():
    rows = (_r("2026-10-05", "open", "2026-10-09", 2.0),
            _r("2026-11-16", "open", "2026-11-20", 1.0),
            _r("2026-11-17", "close", "2026-11-20", 3.0, 200.0))
    assert _got(*rows) == [("2026-10-09", "expired_no_exit", 0), ("2026-11-20", "closed", 1)]
    t = _tally(*rows)
    assert (t["wins"], t["expired_no_exit"]) == (1, 1)
    assert t["win_trades"][0]["entry_price"] == 1.0


def test_two_expiries_held_together_are_closed_by_the_one_named():
    assert _got(_r("2026-11-16", "open", "2026-11-18", 1.0), _r("2026-11-16", "open", "2026-11-20", 2.0),
                _r("2026-11-17", "close", "2026-11-18", 2.0, 100.0)) == [
        ("2026-11-18", "closed", 1), ("2026-11-20", "open" if TODAY < date(2026, 11, 20) else "expired_no_exit", 0)]


def test_an_exit_with_no_expiry_or_a_guessed_one_closes_what_is_held():
    for sale in (_r("2026-11-17", "close", None, 3.0, 50.0),
                 # a text that names no expiry is stored as expiring that day
                 _r("2026-11-17", "close", "2026-11-17", 3.0, 50.0, text="sold the 100c")):
        assert _got(_r("2026-11-16", "open", "2026-11-20", 2.0), sale) == [("2026-11-20", "closed", 1)]


def test_a_misread_date_on_the_exit_still_finds_the_entry():
    assert _got(_r("2026-11-16", "open", "2026-11-20", 2.0),
                _r("2026-11-17", "close", "2026-11-21", 3.0, 50.0)) == [("2026-11-20", "closed", 1)]


def test_two_same_day_lottos_on_one_strike_are_two_trades():
    assert _got(_r("2026-11-16", "open", "2026-11-16", 0.5, text="0dte 100c @0.5"),
                _r("2026-11-17", "open", "2026-11-17", 0.4, text="0dte 100c @0.4"),
                _r("2026-11-17T18:00", "close", "2026-11-17", 0.8, 100.0)) == [
        ("2026-11-16", "expired_no_exit", 0), ("2026-11-17", "closed", 1)]


def test_a_sale_posted_again_the_next_day_is_one_sale():
    rows = (_r("2026-11-16", "open", "2026-11-20", 2.0), _r("2026-11-17", "close", "2026-11-20", None, 61.5),
            _r("2026-11-18", "close", "2026-11-20", None, 61.5))
    assert _got(*rows) == [("2026-11-20", "closed", 1)]
    assert (_tally(*rows)["wins"], _tally(*rows)["exits"]) == (1, 1)
    # a trim and the close after it are two sales even at one price
    assert _got(_r("2026-11-16", "open", "2026-11-20", 2.0), _r("2026-11-17", "trim", "2026-11-20", 3.0),
                _r("2026-11-17T18:00", "close", "2026-11-20", 3.0)) == [("2026-11-20", "closed", 2)]


def test_the_price_in_the_text_and_the_result_on_the_screen_are_one_sale():
    p, = _build(_r("2026-11-16", "open", "2026-11-20", 2.0), _r("2026-11-17", "trim", "2026-11-20", 3.0, text="x"),
                _r("2026-11-17", "close", "2026-11-20", 3.0, 50.0), _r("2026-11-17", "close", "2026-11-20", 3.0))
    assert [e["gain_pct"] for e in p["exits"]] == [None, 50.0]


def test_the_brokers_root_and_the_index_are_one_contract():
    p, = _build(_r("2026-11-16", "open", "2026-11-16", 2.0, ticker="SPX", strike=7000.0),
                _r("2026-11-16T18:00", "close", "2026-11-16", 3.0, 50.0, ticker="SPXW", strike=7000.0))
    assert (p["ticker"], p["status"]) == ("SPX", "closed")
    t = T.build(p["rows"], since="2026-01-01", ticker="SPXW", today=TODAY)
    assert (t["wins"], t["callout_wins"]) == (1, 1)


def test_an_option_bought_again_after_a_partial_sale_is_a_second_trade():
    x = "2026-11-20"
    rows = (_r("2026-11-16", "open", x, 2.0), _r("2026-11-17", "trim", x, 3.0, 50.0),
            _r("2026-11-18", "open", x, 4.0), _r("2026-11-19", "close", x, 3.0, -25.0))
    assert [(len(p["exits"]), P.entry_price(p)) for p in _build(*rows)] == [(1, 2.0), (1, 4.0)]


def test_the_next_weekly_sold_does_not_close_the_one_held():
    assert _got(_r("2026-12-07", "open", "2026-12-11", 2.0), _r("2026-12-08", "close", "2026-12-18", gain=150.0)) \
        == [("2026-12-11", "expired_no_exit", 0), ("2026-12-18", "closed", 1)]


def test_an_add_after_a_partial_sale_stays_in_the_position():
    assert _got(_r("2026-11-16", "open", "2026-11-20", 2.0), _r("2026-11-17", "trim", "2026-11-20", 3.0, 50.0),
                _r("2026-11-17T18:00", "add", "2026-11-20", 2.5),
                _r("2026-11-18", "close", "2026-11-20", 4.0, 60.0)) == [("2026-11-20", "closed", 2)]


def test_shares_sold_months_apart_are_two_trades():
    k = {"strike": None, "kind": "stock"}
    t = _tally(_r("2026-09-02", "close", gain=45.0, **k), _r("2026-12-02", "close", gain=83.0, **k))
    assert sorted(w["gain_pct"] for w in t["win_trades"]) == [45.0, 83.0]


@pytest.mark.parametrize("stored, read", [
    ("2026-12-19", "2026-12-18"),       # a Saturday
    ("2026-12-25", "2026-12-24"),       # a market holiday
    ("2027-01-01", "2027-01-15"),       # "Jan 2027"
    ("2024-12-18", None),               # a misread year
])
def test_an_expiry_is_a_day_the_contract_can_expire(stored, read):
    assert P.expiry_of(_r("2026-12-16", "open", stored))[0] == read


def test_january_contracts_run_past_new_year_and_a_default_date_is_a_guess():
    assert P.expiry_of(_r("2027-01-05", "open", "2027-01-01")) == ("2027-01-15", True)
    # 8 PM in New York is the next day in UTC, and a Saturday is no session
    assert P.expiry_of(_r("2026-12-16T01:00", "open", "2026-12-16", text="long 100c")) == ("2026-12-16", False)
    assert P.expiry_of(_r("2026-12-12", "open", "2026-12-12", text="long 100c")) == ("2026-12-14", False)
    # a sale shown after a contract stored under a holiday
    assert P._told_late(_r("2026-12-28", "close", "2026-12-25")) == "2026-12-24"


def test_the_price_on_a_screen_of_a_held_option_is_not_the_entry():
    held = _r("2026-11-16", "mark", "2026-11-20", 6.0, 50.0)
    p, = _build(held)
    assert P.entry_price(p) == 4.0          # what the return beside it says was paid
    assert P.entry_price(_build({**held, "gain_pct": None})[0]) is None
    # the stock's price in an entry post is no premium
    assert P.entry_price(_build(_r("2026-11-16", "open", "2026-11-20", 98.0))[0]) is None


# ---- the stored log ----

@pytest.fixture(autouse=True)
def _leave_no_messages():
    """The test database is shared, and a chart counts chat messages."""
    yield
    db.get_connection().execute("DELETE FROM chat_messages")
    db.get_connection().commit()


def _store(conn, rows):
    conn.execute("DELETE FROM analyst_trades")
    conn.execute("DELETE FROM chat_messages")
    for i, r in enumerate(rows, 1):
        r = {"gemini_json": None, **r, "discord_message_id": i, "discord_attachment_id": 0, "author": "M",
             "is_trade": 1, "tracking_mode": "member"}
        conn.execute(f"INSERT INTO analyst_trades ({','.join(r)}) VALUES ({','.join('?' * len(r))})", tuple(r.values()))
    conn.commit()


def _ago(days, hours=0):
    return (datetime.utcnow() - timedelta(days=days, hours=hours)).strftime("%Y-%m-%dT%H:%M")


def _ahead(days):
    d = date.today() + timedelta(days=days)
    return (d - timedelta(days=max(0, d.weekday() - 4))).isoformat()


DERIVED = {"gemini_json": json.dumps({"gain_source": "derived_from_price_and_open"})}


def test_a_computed_gain_is_measured_from_its_own_entry():
    conn, x = db.get_connection(), _ahead(20)
    _store(conn, [
        _r(_ago(9), "open", x, 2.0), _r(_ago(8), "close", x, 3.0, 50.0),
        _r(_ago(7), "open", x, 4.0), {**_r(_ago(6), "close", x, 3.0, 50.0), **DERIVED},
        _r(_ago(5), "open", x), {**_r(_ago(4), "close", x, 5.0, 150.0), **DERIVED}])
    assert db.rederive_exits() == 2 and db.rederive_exits() == 0
    rows = conn.execute("SELECT gain_pct, gemini_json FROM analyst_trades WHERE action = 'close' "
                        "ORDER BY posted_at").fetchall()
    assert [r[0] for r in rows] == [50.0, -25.0, None]
    assert json.loads(rows[2][1])["gain_pct_first_stored"] == 150.0


def test_a_new_sale_is_measured_from_the_entry_it_closes():
    conn, x = db.get_connection(), _ahead(20)
    _store(conn, [_r(_ago(9), "open", x, 2.0), _r(_ago(8), "close", x, 3.0, 50.0), _r(_ago(7), "open", x, 4.0)])
    ask = dict(ticker="XYZ", contract_type="call", strike=100.0, expiry=x, author_id=7, tracking_mode="member")
    assert db.entry_price_for_exit(**ask) == 4.0
    assert db.entry_price_for_exit(**{**ask, "author_id": 8}) is None
    # a card with no type and no strike is the one contract held, not one of two
    vague = {**ask, "contract_type": None, "strike": None}
    assert db.entry_price_for_exit(**vague) == 4.0
    _store(conn, [_r(_ago(7), "open", x, 4.0), _r(_ago(3), "open", x, 9.0, strike=90.0)])
    assert db.entry_price_for_exit(**vague) is None
    assert db.entry_price_for_exit(**{**vague, "strike": 90.0}) == 9.0


def test_a_sale_is_not_given_an_expiry_that_has_passed():
    conn, gone = db.get_connection(), (date.today() - timedelta(days=3)).isoformat()
    _store(conn, [_r(_ago(6), "open", gone, 2.0)])
    assert db.find_matching_open_expiry(caller=None, ticker="XYZ", contract_type="call", strike=100.0,
                                        author_id=7, tracking_mode="member") is None
    db.record_analyst_trade(
        discord_message_id=99, discord_attachment_id=0, author="M", author_id=7, posted_at=_ago(0) + ":00",
        image_url=None, caption="sold it", is_trade=True, ticker="XYZ", contract_type="call", strike=100.0,
        expiry=None, action="close", gain_pct=None, tracking_mode="member", gemini_json={"extraction_source": "text"})
    assert conn.execute("SELECT expiry FROM analyst_trades WHERE discord_message_id = 99").fetchone()[0] is None


def test_the_open_book_drops_a_position_closed_under_a_misread_date():
    conn, x = db.get_connection(), _ahead(20)
    near = (date.fromisoformat(x) - timedelta(days=1)).isoformat()
    _store(conn, [_r(_ago(3), "open", x, 2.0), _r(_ago(2), "open", x, 1.0, strike=90.0),
                  _r(_ago(1), "close", near, 3.0, 50.0)])
    assert [(p["strike"], p["entry_price"]) for p in db.get_current_analyst_positions(tracking_mode="member")] \
        == [(90.0, 1.0)]


def test_old_screens_are_checked_and_one_never_read_proves_no_sale():
    conn = db.get_connection()
    _store(conn, [{**_r(_ago(200), "close", gain=80.0), "image_url": "u"},
                  {**_r(_ago(200), "close", gain=70.0, strike=90.0), "image_url": "u", "caption": "sold"},
                  # its text may still be on the way
                  {**_r(_ago(0, 1), "close", gain=60.0, strike=80.0), "image_url": "u"}])
    db.recheck_exits()
    assert [r[0] for r in conn.execute("SELECT action FROM analyst_trades ORDER BY posted_at, id")] \
        == ["mark", "close", "close"]


def test_a_screen_read_late_can_still_show_the_sale():
    conn = db.get_connection()
    _store(conn, [{**_r(_ago(5), "close", gain=80.0), "image_url": "u"}])
    mid = conn.execute("SELECT discord_message_id FROM analyst_trades").fetchone()[0]
    db.recheck_exits()
    assert conn.execute("SELECT action FROM analyst_trades").fetchone()[0] == "mark"
    conn.execute("INSERT INTO chat_messages (discord_message_id, channel_id, channel_name, author_id, content, posted_at, "
                 "image_ocr_status, image_ocr_text) VALUES (?, 1, 'c', 7, '', ?, 'success', 'Sell To Close 2 XYZ')",
                 (mid, _ago(5)))
    assert db.recheck_exits(mid) == 1 and db.recheck_exits(mid) == 0
    assert conn.execute("SELECT action, gain_pct FROM analyst_trades").fetchone()[:] == ("close", 80.0)
