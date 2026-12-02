"""Who holds what, read from the trade log as positions (2026-12-02, audit
run 15 A2). "what ACCH positions do people have" was answered "zero
unclosed positions" while three members held the stock: nothing read the
log as positions for that question. Names here are made up."""
import pathlib
import sys
from datetime import date

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from analyst_log import holdings as H  # noqa: E402
from discord_bot import holdings_question as Q  # noqa: E402

TODAY = date(2026, 12, 2)
SINCE = "2026-11-02T00:00:00"
_n = [0]


def row(author_id, author, action, at, ticker="ZZHOLD", ctype="stock", strike=None, expiry=None,
        gain=None, price=None):
    _n[0] += 1
    return {"id": _n[0], "author_id": author_id, "author": author, "caller": None,
            "tracking_mode": "member", "ticker": ticker, "contract_type": ctype, "strike": strike,
            "expiry": expiry, "action": action, "gain_pct": gain, "price": price, "posted_at": at}


def incident():
    """The shape of 2026-11-30: three members, every 'close' a screenshot of
    a position still held (stored as marks since 12-01)."""
    return [
        row(1, "Ann", "open", "2026-11-17T15:00:00+00:00", price=0.031),
        row(1, "Ann", "mark", "2026-11-19T19:41:00+00:00", gain=72.68),
        row(1, "Ann", "mark", "2026-11-28T21:40:00+00:00", gain=179.52),
        row(2, "Bo", "mark", "2026-11-26T06:22:00+00:00", gain=22.57, price=0.0429),
        row(3, "Cy", "mark", "2026-11-19T19:50:00+00:00", gain=50.26),
        row(3, "Cy", "add", "2026-12-01T18:27:00+00:00", gain=195.56),
    ]


def test_three_members_who_only_showed_their_position_all_hold_it():
    res = H.build(incident(), since=SINCE, today=TODAY)
    assert [i["name"] for i in res["held"]] == ["Cy", "Ann", "Bo"]      # newest event first
    assert res["closed"] == [] and res["expired"] == []
    ann = next(i for i in res["held"] if i["name"] == "Ann")
    assert ann["label"] == "shares" and ann["entry_price"] == 0.031 and not ann["first_seen_held"]
    assert ann["shown_gain"] == 179.52 and ann["shown_at"].startswith("2026-11-28")
    bo = next(i for i in res["held"] if i["name"] == "Bo")
    assert bo["first_seen_held"] and bo["shown_gain"] == 22.57
    assert next(i for i in res["held"] if i["name"] == "Cy")["adds"] == 1


def test_a_close_ends_one_contract_and_an_expiry_ends_another():
    rows = [
        # two contracts in one name: the close of the first leaves the second held
        row(1, "Ann", "open", "2026-11-20T15:00:00+00:00", ctype="call", strike=150, expiry="2026-12-18"),
        row(1, "Ann", "open", "2026-11-21T15:00:00+00:00", ctype="call", strike=160, expiry="2026-12-18"),
        row(1, "Ann", "close", "2026-11-24T15:00:00+00:00", ctype="call", strike=150, gain=41.0),
        # an option that expired last week is not held, whatever the log lacks
        row(2, "Bo", "open", "2026-11-18T15:00:00+00:00", ctype="put", strike=140, expiry="2026-11-27"),
        # a trim leaves the rest held
        row(3, "Cy", "open", "2026-11-19T15:00:00+00:00"),
        row(3, "Cy", "trim", "2026-11-25T15:00:00+00:00", gain=30.0),
        # renamed mid-window: one member, the newest name
        row(4, "Old Name", "open", "2026-11-10T15:00:00+00:00"),
        row(4, "Dee", "add", "2026-11-26T15:00:00+00:00"),
    ]
    res = H.build(rows, since=SINCE, today=TODAY)
    held = {(i["name"], i["label"]) for i in res["held"]}
    assert held == {("Ann", "160C Dec 18"), ("Cy", "shares"), ("Dee", "shares")}
    assert [(i["name"], i["label"], i["gain"]) for i in res["closed"]] == [("Ann", "150C Dec 18", 41.0)]
    assert [(i["name"], i["label"]) for i in res["expired"]] == [("Bo", "140P Nov 27")]
    assert next(i for i in res["held"] if i["name"] == "Cy")["trims"] == 1
    assert res["entered"]["ZZHOLD"] == {1, 2, 3, 4}


def test_a_position_with_nothing_posted_inside_the_window_is_not_listed():
    rows = [row(1, "Ann", "open", "2026-09-01T15:00:00+00:00"),
            row(2, "Bo", "open", "2026-08-01T15:00:00+00:00"),
            row(2, "Bo", "close", "2026-11-20T15:00:00+00:00", gain=12.0)]
    res = H.build(rows, since=SINCE, today=TODAY)
    assert res["held"] == []                       # shares never expire: a date bounds them
    assert [i["name"] for i in res["closed"]] == ["Bo"]      # the open before the window is found


def test_the_posted_lines_for_the_incident():
    res = H.build(incident(), since=SINCE, today=TODAY)
    res.update(ticker="ZZHOLD", window_days=30)
    out = Q.lines(res)
    assert out[0] == ("→ **ZZHOLD**: 3 members hold it with no exit posted, "
                      "in the trade log of the last 30 days.")
    assert out[1] == "→ **Cy**: shares, first shown Nov 19, added to once, last shown Dec 1 at **+195.6%**."
    assert out[2] == "→ **Ann**: shares, opened Nov 17 at $0.031, last shown Nov 28 at **+179.5%**."
    assert out[3] == "→ **Bo**: shares, first shown Nov 26, at **+22.6%** on that screen."
    assert out[-1].startswith("→ This is what members posted.") and "how many shares" in out[-1]
    assert len(out) == 5 and not any("Exits posted" in ln for ln in out)


def test_exits_expiries_and_an_empty_log_are_said():
    rows = [row(1, "Ann", "open", "2026-11-20T15:00:00+00:00", ctype="call", strike=150, expiry="2026-12-18"),
            row(1, "Ann", "close", "2026-11-24T15:00:00+00:00", ctype="call", strike=150, gain=41.0),
            row(2, "Bo", "open", "2026-11-18T15:00:00+00:00", ctype="put", strike=140, expiry="2026-11-27")]
    res = H.build(rows, since=SINCE, today=TODAY)
    res.update(ticker="ZZHOLD", window_days=30)
    out = Q.lines(res)
    assert out[0] == "→ **ZZHOLD**: nobody has a position with no exit posted in the trade log of the last 30 days."
    assert out[1] == "→ Exits posted in that time: **Ann** closed 150C Dec 18 on Nov 24 at **+41.0%**."
    assert out[2] == "→ Expired with no exit posted: **Bo** 140P Nov 27."


LOGGED = {"ACCH", "NVDA", "SPY", "HAS", "TOP", "IN", "MU", "OPEN", "CHAT"}


def test_the_question_is_read_from_the_askers_words():
    ok = {
        "what ACCH positions do people have and how are they performing": "ACCH",
        "who is holding NVDA": "NVDA",
        "who's still in $mu": "MU",
        "anyone holding acch here": "ACCH",
        "who has NVDA calls": "NVDA",
        "how many people are in SPY": "SPY",
        "holders of ACCH?": "ACCH",
        # a lowercase word in a symbol's place
        "who has mu calls": "MU",
        "anyone still in spy puts": "SPY",
        "who is long nvda here": "NVDA",
    }
    for text, sym in ok.items():
        assert Q.parse(text, LOGGED) == {"ticker": sym, "days": 30}, text


def test_what_it_leaves_to_the_router_and_the_model():
    for text in (
        "who is in the top 5",                          # the league table (logged 2026-11-30)
        "and what open positions does the chat have rn",   # every position: the room tool
        "what open positions do people have",           # "open" is a word, not Opendoor
        "who has earnings tomorrow",                    # "has" is a word here, not HAS
        "anyone have NVDA earnings date",
        "who has the best record on NVDA",              # a record question
        "why is everyone in NVDA",                      # a why
        "who holds NVDA and SPY",                       # two symbols
        "what does BK have in NVDA",                    # one member: the trade log tool
        "should we all be in SPY",
        "who is holding the bag",
    ):
        assert Q.parse(text, LOGGED) is None, text


def test_the_room_tool_reads_holders_from_positions(monkeypatch):
    import db
    conn = db.get_connection()
    t = "ZZHOLDB"

    def ins(mid, aid, author, action, when, ctype=None, strike=None, expiry=None):
        conn.execute(
            "INSERT INTO analyst_trades (discord_message_id, discord_attachment_id, author, posted_at, "
            "is_trade, ticker, action, author_id, contract_type, strike, expiry, tracking_mode, "
            "extraction_source) VALUES (?, 0, ?, datetime('now', ?), 1, ?, ?, ?, ?, ?, ?, 'member', 'test')",
            (mid, author, when, t, action, aid, ctype, strike, expiry))

    conn.execute("DELETE FROM analyst_trades WHERE ticker = ?", (t,))
    try:
        ins(880001, 921, "Ann", "open", "-6 day", "call", 150, "2020-01-17")     # expired long ago
        ins(880002, 922, "Bo", "open", "-5 day", "call", 150, "2099-01-15")
        ins(880003, 922, "Bo", "open", "-4 day", "call", 160, "2099-01-15")
        ins(880004, 922, "Bo", "close", "-3 day", "call", 150, None)             # closes one of the two
        ins(880005, 923, "Cy", "mark", "-2 day", "stock")                        # a screen of shares held
        conn.commit()
        row_ = next(p for p in db.get_room_positions(days=14, min_members=1, limit=50)["positions"]
                    if p["ticker"] == t)
        holders = {(h["who"], h["contract"]) for h in row_["holders_no_exit_logged"]}
        assert holders == {("Bo", "160C Jan 15"), ("Cy", "shares")}
        assert row_["members_entered"] == 3 and row_["members_entered_not_exited"] == 2
        res = db.room_holdings(ticker=t.lower(), days=30)
        assert res["ticker"] == t and len(res["held"]) == 2
        assert [i["name"] for i in res["expired"]] == [] and [i["name"] for i in res["closed"]] == ["Bo"]
        assert t in db.logged_tickers()
    finally:
        conn.execute("DELETE FROM analyst_trades WHERE ticker = ?", (t,))
        conn.commit()


def test_sql_is_cited_by_the_tables_it_read():
    from discord_bot import data_footer as D
    trade = [{"tool": "query_data", "status": "ok",
              "args": {"sql": "SELECT author_id, action FROM analyst_trades WHERE ticker='ACCH'"}}]
    assert D.footer(trade) == "\n\nData: room trade ledger"
    notes = [{"tool": "query_data", "status": "ok",
              "args": {"sql": "SELECT source FROM latest_pdf_analyses"}}]
    assert D.footer(notes) == "\n\nData: research database"
