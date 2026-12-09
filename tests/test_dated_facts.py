"""Where the Fed stands, read from the bot's own FOMC record
(discord_bot/dated_facts.py, 2026-12-08). An answer of 2026-12-07 spoke of
"rate-cut pricing" on a day the market priced a hike: nothing in the turn
said which way the Fed had last moved."""
import inspect
from datetime import date, datetime
from zoneinfo import ZoneInfo

from discord_bot import dated_facts as F

# the two entries the ledger held on 2026-12-08, in their stored shapes
SEP = {"at": "2026-09-16T18:00:30Z",
       "lines": ["**Fed hikes** · target range 3.75%–4.00% · consensus upper bound 4.00%"]}
OCT = {"at": "2026-10-28T18:00:27Z", "lines": ["**Fed holds**", "• Target range: 3.75% to 4.00% (in line)"],
       "rows": [{"label": "Target range", "actual_value": 4.0}]}
SCHEDULE = {"2026-10-28": ("fomc",), "2026-12-09": ("fomc",), "2026-12-10": ("cpi",), "2027-01-27": ("fomc",)}


def test_the_last_decision_the_last_change_and_the_next_meeting():
    f = F.fed_facts(date(2026, 12, 8), [OCT, SEP], SCHEDULE)
    assert f["last"] == {"date": "2026-10-28", "action": "hold", "range": "3.75% to 4.00%"}
    assert f["change"] == {"date": "2026-09-16", "action": "hike", "range": "3.75% to 4.00%"}
    assert f["next"] == "2026-12-09"
    assert F.fed_lines(date(2026, 12, 8), [OCT, SEP], SCHEDULE) == [
        "- Last decision, Wed Oct 28, 2026: the Fed held its target range at 3.75% to 4.00%.",
        "- Last change in rates, Wed Sep 16, 2026: a hike to 3.75% to 4.00%.",
        "- So the Fed's most recent move was up: it has been raising rates, not cutting them.",
        "- Next decision: Wed Dec 9, 2026, 2:00 PM ET."]


def test_on_the_day_of_a_decision():
    # before the statement: the next decision is today
    assert F.fed_lines(date(2026, 12, 9), [OCT, SEP], SCHEDULE)[-1] == "- Next decision: today, 2:00 PM ET."
    # after it is recorded: today's is the last decision and the next is January's
    dec = {"at": "2026-12-09T19:00:20Z", "action": "hike", "low": 4.0, "high": 4.25, "lines": []}
    lines = F.fed_lines(date(2026, 12, 9), [dec, OCT, SEP], SCHEDULE)
    assert lines == ["- Last decision, Wed Dec 9, 2026: the Fed raised its target range to 4.00% to 4.25%.",
                     "- So the Fed's most recent move was up: it has been raising rates, not cutting them.",
                     "- Next decision: Wed Jan 27, 2027, 2:00 PM ET."]


def test_a_record_with_no_change_says_nothing_about_direction():
    lines = F.fed_lines(date(2026, 12, 8), [OCT], SCHEDULE)
    assert not any("most recent move" in l or "Last change" in l for l in lines)
    assert F.fed_lines(date(2026, 12, 8), [], {}) == []


def test_the_block_is_for_questions_about_the_fed(monkeypatch):
    real = F.fed_lines
    monkeypatch.setattr(F, "fed_lines", lambda today, *a, **k: real(today, [OCT, SEP], SCHEDULE))
    now = datetime(2026, 12, 8, 20, 0, tzinfo=ZoneInfo("America/New_York"))
    for q in ("fed only raising by 25bps?", "is the FOMC going to cut rates tomorrow", "when is the next rate hike",
              "what does warsh do wednesday", "will they hike 50 bps", "are interest rates going up"):
        note = F.fed_note(q, now)
        assert note.startswith("FED FACTS") and "raising rates, not cutting" in note, q
        assert "Next decision: Wed Dec 9, 2026" in note
    for q in ("what do you think of MU", "who has the most points", "nvda earnings date", ""):
        assert F.fed_note(q, now) == "", q


def test_no_recorded_decision_means_no_block(monkeypatch):
    monkeypatch.setattr(F, "fed_lines", lambda today, *a, **k: ["- Next decision: today, 2:00 PM ET."])
    assert F.fed_note("is the fed cutting") == ""
    monkeypatch.setattr(F, "fed_lines", lambda today, *a, **k: 1 / 0)
    assert F.fed_note("is the fed cutting") == ""


def test_phase_2_adds_the_block_beside_the_world_clock():
    from discord_bot import bot
    src = inspect.getsource(bot)
    assert "from discord_bot.dated_facts import fed_note as _fed_note" in src
    assert '_ask_meta["guards"].append("fed-facts")' in src


# ---- US trading hours (2026-12-09) ----------------------------------------

def test_the_hours_block_is_the_filings_lines_with_their_date():
    now = datetime(2026, 12, 7, 20, 29, tzinfo=ZoneInfo("America/New_York"))
    note = F.hours_note("After tonight can I short ?", now)
    assert note.startswith("TRADING HOURS FACTS, from Nasdaq's rule filing, published by the SEC on Dec 7, 2026 "
                           "(Release No. 34-107074")
    assert "- Night (overnight) session: 9:00 PM to 4:00 AM ET, Sunday night through Thursday night" in note
    assert "- Day session: 4:00 AM to 8:00 PM ET on business days. It comprises the pre-market" in note
    assert "- No session from 8:00 PM to 9:00 PM ET, and none from 8:00 PM Friday to 9:00 PM Sunday." in note
    # what the filing does not say is said to be unknown, not filled in
    assert "Not stated there: whether a given broker offers the night session" in note
    assert "and option trading hours (the record covers stocks and exchange-traded products only)" in note
    assert "do not give a broker's rule from memory" in note
    assert "Bring up options only when the question asks about them" in note


def test_the_hours_block_is_for_questions_about_when_stocks_trade():
    now = datetime(2026, 12, 9, 12, 0, tzinfo=ZoneInfo("America/New_York"))
    for q in ("After tonight can I short ?", "can you short overnight", "is there 24/5 trading now",
              "what time does the market open", "can i buy nvda after hours", "premarket hours?",
              "can I trade on sunday night"):
        assert F.hours_note(q, now), q
    for q in ("what do you think of MU", "who has the most points", "is the fed cutting", "short interest on GME",
              "should I short nvda", "",
              # a session named, something else asked
              "any earnings after hours today", "who's reporting today after hours",
              "what happened with CRWD and ZS stocks right now after hours", "why is nvda down overnight",
              "should I sell before tonight", "what happened in overnight trading",
              "can I trade for a running back before sunday", "list of earnings after hours today"):
        assert F.hours_note(q, now) == "", q
    for q in ("clanker what's extended trading hours", "why can't I short overnight",
              "what time do soxl options start trading in premarket", "is there overnight trading now",
              # an hours question that also names a report is still an hours question
              "can I buy after hours when nvda reports", "can I short overnight after earnings"):
        assert F.hours_note(q, now), q


def test_before_the_change_there_is_no_block():
    before = datetime(2026, 12, 5, 12, 0, tzinfo=ZoneInfo("America/New_York"))
    assert F.trading_hours(date(2026, 12, 5)) is None and F.hours_note("can you short overnight", before) == ""
    assert F.trading_hours(date(2026, 12, 6))["since"] == "2026-12-06"
    assert all(e["source"] and e["lines"] and e["not_stated"] for e in F.TRADING_HOURS)
    assert [e["since"] for e in F.TRADING_HOURS] == sorted(e["since"] for e in F.TRADING_HOURS)


def test_phase_2_adds_the_hours_block():
    from discord_bot import bot
    src = inspect.getsource(bot)
    assert "from discord_bot.dated_facts import hours_note as _hours_note" in src
    assert '_ask_meta["guards"].append("hours-facts")' in src
    # a league question never gets it
    assert '_hours = ("" if _ask_route.shape == _ask_router.FANTASY else' in src
