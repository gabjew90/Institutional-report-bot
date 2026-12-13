"""A reported event or deal asked about a stock, searched in code
(discord_bot/event_search.py, 2026-12-12)."""
import asyncio
from datetime import date

from discord_bot import answer_block, ask_router as R, event_search as E, follow_up

TODAY = date(2026, 12, 12)

DEBT = """EVENT: News reports stated that Broadcom is in talks to raise between $70 billion and $80 billion in debt for an AI chip financing deal.
STATUS: REPORTED
DATE: 2026-08-21
FIRST: 2026-08-20
TERMS: a senior tranche of about $45 billion | a junior tranche of about $35 billion | Anthropic
ANSWER: Reported August 21, 2026, by CNBC
UNSTATED: NONE
SOURCE: CNBC"""

PLACEMENT = """EVENT: CoreWeave announced the pricing of a $3 billion equity offering of 7 million Class A shares and 43 million pre-funded warrants at $60 each, every one paired with a detachable warrant exercisable at $95.
STATUS: ANNOUNCED
DATE: 2026-12-07
FIRST: SAME
TERMS: 50 million detachable warrants in all | $60 | Jane Street is the buyer
ANSWER: The pages state that $60 bought a package of one share or pre-funded warrant plus one $95 warrant, but they do not state a price for the share alone.
UNSTATED: a price for the shares net of the warrants
SOURCE: Business Wire"""


def test_the_fixed_reply_is_read_field_by_field():
    got = E.read_reply(DEBT)
    assert got["reported"] and not got["announced"] and got["date"] == "2026-08-21"
    assert got["first"] == ""                       # a day earlier is the same report, not a first one
    assert got["source"] == "CNBC" and got["unstated"] == ""
    # a term of under four words says a figure and not what it is
    assert got["terms"] == ["a senior tranche of about $45 billion", "a junior tranche of about $35 billion"]
    got = E.read_reply(PLACEMENT)
    assert got["announced"] and not got["reported"]
    # the answer loses its talk of pages, and what is not stated has its own field
    assert got["answer"] == "$60 bought a package of one share or pre-funded warrant plus one $95 warrant"
    assert got["unstated"] == "a price for the shares net of the warrants"
    assert got["terms"] == ["50 million detachable warrants in all", "Jane Street is the buyer"]
    first = E.read_reply(DEBT.replace("FIRST: 2026-08-20", "FIRST: 2026-05-14"))
    assert first["first"] == "2026-05-14"


def test_a_reply_with_no_event_or_no_date_is_not_read():
    assert E.read_reply("NOT FOUND") is None and E.read_reply("") is None
    assert E.read_reply(DEBT.replace("DATE: 2026-08-21", "DATE: NONE")) is None
    assert E.read_reply("EVENT: Nothing found.\nDATE: 2026-12-01") is None


def test_a_denial_the_search_cannot_know_is_cut_from_the_answer():
    """A search that found a partnership has not found that no deal will come."""
    reply = PLACEMENT.replace(
        "ANSWER: The pages state that $60 bought a package of one share or pre-funded warrant plus one $95 "
        "warrant, but they do not state a price for the share alone.",
        "ANSWER: No, CrowdStrike is not acquiring Clear Secure; they announced a partnership to link their platforms.")
    assert E.read_reply(reply)["answer"] == "They announced a partnership to link their platforms"
    assert E.read_reply(reply.replace("; they announced a partnership to link their platforms", ""))["answer"] == ""
    # an answer that is still about the pages is no answer
    assert E.read_reply(PLACEMENT.replace("but they do not state a price for the share alone",
                                          "as the search results show"))["answer"] == ""


def test_what_makes_a_reply_trustworthy():
    """The API gives no sign of whether a search ran, so: links, a date past
    the model's training, or a second reading that agrees on the date."""
    old = E.read_reply(DEBT)                          # 113 days before TODAY
    new = E.read_reply(PLACEMENT)                     # 5 days before
    assert E.holds_up(new, [], TODAY)
    assert not E.holds_up(old, [], TODAY)
    assert E.holds_up(old, [{"url": "https://x", "title": "cnbc.com"}], TODAY)
    again = dict(old, date="2026-08-20")
    assert E.holds_up(old, [], TODAY, earlier=again)
    assert not E.holds_up(old, [], TODAY, earlier=dict(old, date="2026-03-02"))
    # one reading gives the latest development, the other the first report
    assert E.holds_up(dict(old, date="2026-08-21"), [], TODAY, earlier=dict(old, date="2026-11-30", first="2026-08-20"))
    # the date is when it was announced or reported: never ahead of today
    assert not E.holds_up(dict(new, date="2027-01-15"), [{"url": "u"}], TODAY)
    assert not E.holds_up(None, [], TODAY)


def _result(reply: str, **more) -> dict:
    return {"status": "ok", "symbol": "AVGO", "whole": True, "ask": "", **E.read_reply(reply), "sources": [], **more}


def test_the_lines_posted_for_the_two_incidents():
    # 2026-12-10: "when was this announced" under a member's post about a debt raise
    lines = E.block_lines(_result(DEBT, ask="when was this announced"), TODAY)
    assert lines == [
        "→ Broadcom is in talks to raise between $70 billion and $80 billion in debt for an AI chip "
        "financing deal (reported Aug 21, not announced by the company, CNBC).",
        "→ Also stated: a senior tranche of about $45 billion, a junior tranche of about $35 billion.",
    ]
    # the answer sentence said only what the event line says, so it is not posted
    assert not any(ln.startswith("→ Reported August") for ln in lines)
    named = _result(DEBT.replace("News reports stated that Broadcom is", "CNBC reported that Broadcom was"))
    assert E.block_lines(named, TODAY)[0].startswith("→ Broadcom was in talks")
    # asked without the word, the bracket gives the date and the publisher alone
    assert "(reported Aug 21, CNBC)" in E.block_lines(_result(DEBT, ask="whats this about"), TODAY)[0]
    # 2026-12-11: "what price was the stock actually sold at, it's not 60"
    lines = E.block_lines(_result(PLACEMENT, symbol="CRWV"), TODAY)
    assert lines[0] == "→ $60 bought a package of one share or pre-funded warrant plus one $95 warrant."
    assert lines[1].endswith("exercisable at $95 (announced Dec 7, Business Wire).")
    assert lines[2] == "→ Also stated: 50 million detachable warrants in all, Jane Street is the buyer."
    assert lines[3] == "→ Not stated by the company or in the reports: a price for the shares net of the warrants."
    assert E.whole(_result(PLACEMENT)) and E.whole(_result(DEBT))
    # a view asked beside the event: the lines go under the model's opening
    assert not E.whole(_result(DEBT, whole=False))
    # another year is written out, and a first report well before the latest one is named
    old = _result(DEBT.replace("2026-08-21", "2025-10-30").replace("FIRST: 2026-08-20", "FIRST: 2025-05-14"))
    assert any("(reported Oct 30, 2025, first reported May 14, 2025, CNBC)" in ln
               for ln in E.block_lines(old, TODAY))


def test_an_event_nobody_reported_gets_a_line_that_neither_confirms_nor_denies():
    none = {"status": "no_data", "symbol": "MSFT", "whole": True}
    assert E.block_lines(none, TODAY) == [
        "→ The web search found no report of that on **MSFT** (Microsoft), so it is neither confirmed "
        "nor ruled out here."]
    assert E.whole(none)
    # a search that did not come back, or an event nothing vouches for, posts nothing
    for status in ("timeout", "error", "unverified"):
        assert E.block_lines({"status": status, "symbol": "MSFT"}, TODAY) == []
    assert answer_block.build("event_search", none, TODAY)["whole"] is True
    assert answer_block.build("event_search", {"status": "unverified", "symbol": "MSFT"}, TODAY) is None
    blk = answer_block.build("event_search", _result(PLACEMENT, symbol="CRWV"), TODAY)
    assert blk["whole"] and len(blk["lines"]) == 4
    post, kept = answer_block.compose("OK", [blk], "what price was the stock sold")
    assert not kept and post.startswith("→ $60 bought a package")


MEMBER_POST = ('[MESSAGE BEING REPLIED TO — from Alex — user_id 123]\n"Avgo raising 70b in debt"\n\n'
               "[Jordan's message to you]\nwhen was this announced")
BOT = ("→ CoreWeave (**$CRWV**) priced its **$3 billion** equity and warrant offering at **$60 per share**\n\n"
       "Sources:\n[1] [coreweave.com](<https://example.com/x>)\nData: Finnhub")


def _under_bot(own: str) -> str:
    return f'[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n"{BOT}"\n\n[Jordan\'s message to you]\n{own}'


def _reading(asked, tickers=("AVGO",), request=True, domain="stock"):
    return {"request": request, "domain": domain, "tickers": list(tickers), "asked": list(asked), "note": ""}


def test_the_search_is_given_the_askers_words_and_what_they_point_at():
    args = E.args_for("avgo", MEMBER_POST, _reading(["corporate_event", "news"]))
    assert args == {"symbol": "AVGO", "ask": "when was this announced", "about": "Avgo raising 70b in debt",
                    "whole": True}
    # under the bot's own answer: its text without the footer, and the event the turn kept
    args = E.args_for("CRWV", _under_bot("what price was the stock sold"), _reading(["deal", "view"], ["CRWV"]),
                      {"event": "CoreWeave priced a $3 billion placement with Jane Street"})
    assert args["about"].startswith("CoreWeave priced a $3 billion placement with Jane Street | CoreWeave ($CRWV)")
    assert "Sources" not in args["about"] and "example.com" not in args["about"]
    assert args["whole"] is False                    # a view is asked beside the deal


def test_the_reading_puts_a_stock_turn_about_an_event_on_the_event_plan():
    """2026-12-10: the reader had made the turn a news turn on AVGO, the
    results were out, and code posted five lines of the earnings report."""
    news = R._route_for_kind(R.NEWS_EVENT, ["AVGO"], "when was this announced")
    assert R.event_reading_wanted(news)
    out = R.apply_event_reading(news, MEMBER_POST, _reading(["corporate_event", "news"]))
    assert out.shape == R.FOLLOW_UP and out.reason == "reading: corporate_event, the event searched in code"
    assert [t for t, _ in out.prefetch] == [R.T_EVENT, R.T_SNAPSHOT, R.T_NEWS]
    assert out.prefetch[0][1]["about"] == "Avgo raising 70b in debt"
    assert out.pattern_shape == R.NEWS_EVENT and out.force_fact and out.is_factual
    # the event plan is not applied twice
    assert not R.event_reading_wanted(out)
    # another first fact, no request, another company, a failed reading: the route stands
    for reading in (_reading(["news", "corporate_event"]), _reading(["move_cause"]),
                    _reading(["corporate_event"], request=False), _reading(["deal"], ["NVDA"]),
                    _reading(["deal"], []), _reading(["deal"], domain="banter"), None):
        assert R.apply_event_reading(news, MEMBER_POST, reading) is news
    # who holds a stock and what a stake is worth is not searched here
    assert R.apply_event_reading(news, MEMBER_POST, _reading(["stake"])) is news
    # a fund or a coin, and a turn with no stock, are not waited for
    assert not R.event_reading_wanted(R._route_for_kind(R.NEWS_EVENT, ["SPY"], "when was this announced"))
    assert not R.event_reading_wanted(R.classify("when was this announced"))


def test_a_reply_under_an_answer_about_an_event_is_still_about_the_event():
    """2026-12-11 15:38: "so what price was the stock actually sold at" was
    read as a company figure and got the news and the primer."""
    turn = {"shape": "follow_up", "tickers": ["CRWV"], "asked": "what price was stock sold", "factual": True,
            "event": "CoreWeave priced a $3 billion placement with Jane Street"}
    q = _under_bot("So with the math what price was the stock actually sold at, it's not 60")
    r = R.classify(q, turn=turn)
    assert r.shape == R.FOLLOW_UP and R.event_reading_wanted(r, turn)
    out = R.apply_event_reading(r, q, _reading(["company_figure"], ["CRWV"]), turn)
    assert [t for t, _ in out.prefetch][:2] == [R.T_EVENT, R.T_SNAPSHOT] and out.follow_up == follow_up.QUESTION
    # a definition asked under it is the model's to explain
    assert R.apply_event_reading(r, q, _reading(["definition"], ["CRWV"]), turn) is r
    # the same reading under an answer that was not about an event keeps its route
    plain = {k: v for k, v in turn.items() if k != "event"}
    assert R.apply_event_reading(R.classify(q, turn=plain), q, _reading(["company_figure"], ["CRWV"]), plain) \
        .reason != out.reason
    # a price or a report date asked under it is its own question
    assert R.apply_event_reading(r, q, _reading(["price"], ["CRWV"]), turn) is r
    # a complaint asks the event again, in the words first used
    q = _under_bot("that is wrong, it was not sold at 60")
    r = R.classify(q, turn=turn)
    assert r.follow_up == follow_up.COMPLAINT
    out = R.apply_event_reading(r, q, None, turn)
    assert out.prefetch[0][1]["ask"] == "what price was stock sold (that is wrong, it was not sold at 60)"
    assert out.reask == "what price was stock sold"


def test_the_answered_turn_keeps_the_event():
    meta = {"route_shape": "follow_up", "kind": "FACT", "event": "CoreWeave priced a placement"}
    trace = [{"tool": "event_search", "status": "ok", "args": {"symbol": "CRWV"}}]
    turn = follow_up.record("what price", meta, trace)
    assert turn["event"] == "CoreWeave priced a placement" and turn["tickers"] == ["CRWV"]
    assert "event" not in follow_up.record("what price", {"route_shape": "price"}, [])


class _Resp:
    def __init__(self, text):
        self.text, self.candidates = text, []


class _Client:
    """A stand-in for the genai client: one canned reply per call."""
    def __init__(self, replies):
        self.replies, self.prompts, self.aio = list(replies), [], self
        self.models = self

    async def generate_content(self, model, contents, config):
        self.prompts.append(contents)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return _Resp(r)


def _run(monkeypatch, replies, **args):
    client = _Client(replies)
    monkeypatch.setattr(E, "_get_client", lambda: client)
    monkeypatch.setattr(E, "_today", lambda: TODAY)
    E._CACHE.clear()
    out = asyncio.run(E._execute_event_search({"symbol": "AVGO", "ask": "when was this announced", **args}))
    return out, client


def test_the_search_runs_once_for_a_recent_event_and_twice_for_an_old_one(monkeypatch):
    out, client = _run(monkeypatch, [PLACEMENT], about="CoreWeave placement")
    assert out["status"] == "ok" and len(client.prompts) == 1 and out["symbol"] == "AVGO"
    assert "Today is 2026-12-12." in client.prompts[0]
    assert 'The message they are replying to: "CoreWeave placement"' in client.prompts[0]
    assert 'Their question: "when was this announced"' in client.prompts[0]
    # an event of August with no link: a second reading has to agree on the date
    out, client = _run(monkeypatch, [DEBT, DEBT.replace("2026-08-21", "2026-08-20")])
    assert out["status"] == "ok" and len(client.prompts) == 2 and out["date"] == "2026-08-20"
    out, client = _run(monkeypatch, [DEBT, DEBT.replace("2026-08-21", "2026-02-02")])
    assert out["status"] == "unverified" and E.block_lines(out, TODAY) == []
    # the second identical question is served from the cache
    again = asyncio.run(E._execute_event_search({"symbol": "AVGO", "ask": "when was this announced"}))
    assert again["status"] == "unverified" and len(client.prompts) == 2


def test_a_search_that_failed_is_never_reported_as_nothing_found(monkeypatch):
    out, _ = _run(monkeypatch, ["NOT FOUND", "NOT FOUND"])
    assert out["status"] == "no_data"
    # a blocked prompt comes back empty, and a reply in no form code reads is no finding
    out, _ = _run(monkeypatch, ["", ""])
    assert out["status"] == "error"
    out, _ = _run(monkeypatch, ["I could not determine that.", "Sorry."])
    assert out["status"] == "error"
    out, _ = _run(monkeypatch, [RuntimeError("503"), PLACEMENT])
    assert out["status"] == "ok"
    # what the first reading found stands when the second fails
    out, _ = _run(monkeypatch, ["NOT FOUND", RuntimeError("503")])
    assert out["status"] == "no_data"
    out, _ = _run(monkeypatch, [DEBT, ""])
    assert out["status"] == "unverified"
    assert E.read_reply(DEBT.replace("STATUS: REPORTED", "STATUS: NOT FOUND")) is None
    out, _ = _run(monkeypatch, [], symbol="", ask="")
    assert out["status"] == "error"
