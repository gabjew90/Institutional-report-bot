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


# ---- the prints the system posted (2026-12-10) -----------------------------

# the two entries the ledger held on the morning of 2026-12-10, as stored
CPI_DEC = {"day": "2026-12-10", "at": "2026-12-10T13:31:06Z", "content": "Nov CPI: In line with expectations",
           "lines": ["Core CPI +0.2% on the month vs +0.2% expected",
                     "Core CPI 2.9% over the year vs 2.9% expected",
                     "Headline CPI -0.1% on the month vs -0.1% expected",
                     "Headline CPI 3.7% over the year vs 3.7% expected",
                     "", "Energy -4.6% on the month", "",
                     "Takeaway: Core and headline inflation matched expectations."]}
FOMC_DEC = {"day": "2026-12-09", "at": "2026-12-09T19:13:47Z", "content": "Dec FOMC: Hike, mixed signals",
            "lines": ["Decision: Hike, as expected", "Target range: 4.00% to 4.25%", "Vote: 12-0"],
            "statement": "Today's policy action will help support a timely return of inflation to the "
                         "Committee's 2 percent goal."}
POSTS = {"cpi": CPI_DEC, "fomc": FOMC_DEC}
AT_833 = datetime(2026, 12, 10, 8, 33, tzinfo=ZoneInfo("America/New_York"))
REPLY = ('[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n"@everyone Nov CPI: In line with expectations'
         '\n\nCore CPI +0.2% on the month vs +0.2% expected"\n\n[Alex\'s message to you]\n')


def test_a_question_about_a_posted_print_gets_its_figures():
    block = F.print_note("Is the 2% cpi target in the room with us warsh", "", AT_833, POSTS)
    assert block.startswith("PRINT FACTS")
    assert "Nov CPI: In line with expectations (released Thu Dec 10, 2026)" in block
    assert "- Core CPI 2.9% over the year vs 2.9% expected" in block
    assert "- Headline CPI 3.7% over the year vs 3.7% expected" in block
    # the next release is on the agencies' schedule, and the goal is the Fed's own wording
    assert "- Next CPI: Wed Jan 13, 2027, 8:30 AM ET." in block
    assert "- The Fed's inflation goal, in its statement of Wed Dec 9, 2026: 2%." in block
    assert "FOMC" not in block


def test_a_reply_to_an_alert_gets_that_print_whatever_its_words():
    block = F.print_note("what does this mean", REPLY + "what does this mean", AT_833, POSTS)
    assert "Nov CPI: In line with expectations" in block and "Core CPI 2.9%" in block
    assert F.print_keys("so are they done", "x Dec FOMC: Hike, mixed signals y", POSTS) == ["fomc"]


def test_a_reaction_under_an_alert_gets_no_figures():
    for own in ("https://klipy.com/gifs/gordon-ramsay-bully", "\U0001F480", "<:kek:123456>", "lol", "wow"):
        assert F.print_note(own, REPLY + own, AT_833, POSTS) == "", own
    # a question mark, a word that asks, and a print named in the reply still get them
    for own in ("?", "explain", "lol what was core cpi"):
        assert F.print_note(own, REPLY + own, AT_833, POSTS).startswith("PRINT FACTS"), own


def test_no_print_named_means_no_block_and_a_print_not_on_record_is_not_made_up():
    assert F.print_note("how is nvda doing", "how is nvda doing", AT_833, POSTS) == ""
    assert F.print_note("what was the jobs report", "", AT_833, POSTS) == ""
    assert F.print_note("what was cpi", "", AT_833, {}) == ""


def test_the_block_reads_the_plain_record_when_the_entry_has_one():
    entry = {**CPI_DEC, "lines": ["**On the month**", "\U0001F534 Core **+0.3%** vs +0.2% expected"],
             "facts": ["Core CPI +0.3% on the month vs +0.2% expected", "Shelter +0.4% on the month"]}
    block = F.print_note("what did shelter do in cpi", "", AT_833, {"cpi": entry})
    assert "- Shelter +0.4% on the month" in block and "**" not in block and "\U0001F534" not in block


def test_a_record_older_than_the_next_release_says_so():
    # the morning of the January release, before it is posted
    jan = datetime(2027, 1, 13, 9, 0, tzinfo=ZoneInfo("America/New_York"))
    lines = F.print_lines("cpi", CPI_DEC, jan.date(), {"2026-12-10": ("cpi",), "2027-01-13": ("cpi",)})
    assert lines[-1].startswith("- A newer CPI was due Wed Jan 13, 2027 at 8:30 AM ET and is not in this record")


def test_the_response_check_accepts_a_figure_the_block_carries():
    sys_path_scripts()
    import ask_response_validate as V
    block = F.print_note("Is the 2% cpi target in the room with us warsh", "", AT_833, POSTS)
    draft = ("→ No. Core CPI is 2.9% over the year and headline 3.7%, against the Fed's 2% goal. "
             "Headline fell 0.1% on the month.")
    # with no calendar call and no block, the draft is what was thrown away on 2026-12-10
    assert [v.rule for v in V.check_macro_unsourced(draft, [])] == ["macro-unsourced"]
    assert V.check_macro_unsourced(draft, [], sourced_text=block) == []
    # a figure the block does not carry is still flagged
    assert V.check_macro_unsourced("→ Core CPI is running at 3.4%.", [], sourced_text=block)


def sys_path_scripts():
    import sys
    if "scripts" not in sys.path:
        sys.path.insert(0, "scripts")


def test_phase_2_adds_the_print_block_and_hands_it_to_the_response_check():
    from discord_bot import bot
    src = inspect.getsource(bot)
    assert "from discord_bot.dated_facts import print_note as _print_note" in src
    assert '_ask_meta["guards"].append("print-facts")' in src
    assert '"sourced_text": _ask_meta.get("dated_facts") or ""' in src


# ---- the market's reaction to a print posted today -------------------------

def test_a_print_is_todays_only_on_the_day_it_was_posted():
    assert F.print_today("what did cpi come in at", "", AT_833, POSTS)
    assert F.print_today("thoughts", REPLY + "thoughts", AT_833, POSTS)
    next_day = datetime(2026, 12, 11, 10, 0, tzinfo=ZoneInfo("America/New_York"))
    assert not F.print_today("what did cpi come in at", "", next_day, POSTS)
    # the FOMC decision was the day before, and a stock question names no print
    assert not F.print_today("how hawkish was the fomc", "", AT_833, POSTS)
    assert not F.print_today("how is nvda", "", AT_833, POSTS)


def test_a_question_about_todays_print_fetches_the_index_quotes_once():
    from discord_bot import ask_router as R
    r = R.classify("what did CPI come in at?")
    assert r.shape == R.ECON_CALENDAR and not any(t == R.T_PRICE for t, _ in r.prefetch)
    r = R.with_reaction_quotes(r)
    args = [a for t, a in r.prefetch if t == R.T_PRICE]
    assert len(args) == 1 and args[0]["market_context"] and args[0]["today_only"]
    assert args[0]["symbols"] == [R.price_symbol(s) for s in R.MARKET_SYMBOLS]
    assert len([1 for t, _ in R.with_reaction_quotes(r).prefetch if t == R.T_PRICE]) == 1
    # another shape is left as it was
    other = R.classify("what do you think of MU into earnings")
    before = list(other.prefetch)
    assert R.with_reaction_quotes(other).prefetch == before


def test_the_reaction_line_is_posted_for_todays_session_only():
    from discord_bot import bot, ask_prompt
    src = inspect.getsource(bot)
    assert "_ask_route = _ask_router.with_reaction_quotes(_ask_route)" in src
    assert '(_pf_args or {}).get("today_only")' in src and '("OPEN", "AFTER-HOURS")' in src
    # the prompt no longer asks the model to name asset moves no tool supplied
    text = inspect.getsource(ask_prompt)
    assert "**Reaction**" not in text and "three arrows" in text


def test_the_reaction_is_fetched_only_once_the_session_has_opened():
    at = lambda h, m: datetime(2026, 12, 10, h, m, tzinfo=ZoneInfo("America/New_York"))
    q = "what did cpi come in at"
    # three minutes after the release the indices still show yesterday
    assert not F.reaction_due(q, "", at(8, 33), POSTS)
    assert F.reaction_due(q, "", at(9, 30), POSTS) and F.reaction_due(q, "", at(16, 7), POSTS)
    assert not F.reaction_due(q, "", at(20, 0), POSTS)
    assert not F.reaction_due("how is nvda", "", at(11, 0), POSTS)


def test_a_statement_with_no_date_gives_no_goal_line_and_keeps_the_block():
    posts = {"cpi": CPI_DEC, "fomc": {"statement": "the Committee's 2 percent goal"}}
    assert F.inflation_goal(posts) == ""
    assert F.print_note("what did cpi come in at", "", AT_833, posts).startswith("PRINT FACTS")
