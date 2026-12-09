"""What a question asks for, as one structured reading (2026-12-08, owner:
"how do we solve all these open items structurally, these continue to
recur", then "Proceed").

Audit run 16 sorted its /ask and fantasy findings by cause. The largest
groups were a question misread by regex rules tested in a fixed order ("PPG"
and a member called BK read as stocks in the football channel, "price
target" read as a price question) and code that posts lines chosen by the
ticker and not by what was asked (a rundown where one fact was wanted). The
router's output is a shape. Nothing in it says which fact the asker wants.

This module is the reading that replaces it, step by step: one structured
model call per question that returns

- whether the asker's words are a request at all,
- the domain (stock, crypto, market, macro, league, room, general, banter),
- the tickers and the room members it is about,
- the facts asked for, from a closed list (`ASKED`).

The channel and the members named in the message go in as inputs, so the
football channel means the league and a member's name is not a symbol.

It is measured before it decides anything. `scripts/ask_request_probe.py`
runs it over the logged questions on the worker beside the router, and the
first use is in shadow: the reading is recorded on the turn's ledger record
and changes no route and no answer. The earlier reader
(`discord_bot/ask_reader.py`) still makes the routing decisions it made
before.
"""
from __future__ import annotations

import asyncio
import json
import logging

log = logging.getLogger(__name__)

READ_TIMEOUT_S = 4.0
# Raised when the instruction or the list of facts changes, so readings
# recorded under different wordings are not compared as one set.
VERSION = 3

DOMAINS = ["stock", "crypto", "market", "macro", "league", "room", "general", "banter"]

# (id, what it covers). The order is the order the model is shown.
ASKED_FACTS: list[tuple[str, str]] = [
    # a named stock, fund or coin
    ("price", "its current price or quote"),
    ("move_cause", "why it moved or what happened to it"),
    ("news", "the latest news on it"),
    ("earnings_date", "when it reports"),
    ("earnings_time", "the clock time of the release or of the call"),
    ("earnings_expectation", "what is expected of the report"),
    ("earnings_result", "how the report went"),
    ("analyst_view", "analysts' ratings or price targets"),
    ("valuation", "P/E, forward P/E, price to sales or another multiple"),
    ("company_figure", "market cap, float, shares, short interest, cash, debt, revenue or another reported figure"),
    ("what_it_does", "what the company, fund or coin is or does"),
    ("implied_move", "the options-implied move or implied volatility"),
    ("options_flow", "option volume, premium traded or open interest"),
    ("options_contract", "the price of a contract, a chain, or which contract to buy"),
    ("price_stat", "its change over a period, a moving average, a high or low, a return"),
    ("levels", "support, resistance or price levels"),
    ("view", "an opinion, the bull and bear case, buy or sell, the outlook"),
    ("stake", "who holds or bought it, a fund's holdings, or what a stake is worth now"),
    ("corporate_event", "a split, spin-off, merger, offering, lock-up or listing: whether and when"),
    ("deal", "a contract, customer, partner or payment: who, how much, on what terms"),
    # the market and the economy
    ("market_move", "what the market is doing or why"),
    ("trading_rules", "hours, sessions, expirations, what can be traded when, how a product or rule works"),
    ("earnings_slate", "which companies report on a day or in a week"),
    ("historical_stat", "seasonality, how often something happens, what happened after past events"),
    ("econ_date", "when an economic release or a central-bank meeting is"),
    ("econ_expectation", "what is expected or priced for it"),
    ("econ_result", "what it printed or decided"),
    ("scenario", "what would happen to markets if something occurs"),
    # the fantasy league
    ("league_standings", "standings, rank, records"),
    ("league_points", "a league team's points: totals, averages, highs"),
    ("league_matchup", "the score or state of a league game this week, or how a league team did"),
    ("league_projection", "projected scores"),
    ("league_playoffs", "playoff odds, clinching, seeding, reaching a place"),
    ("league_schedule", "a league team's remaining opponents"),
    ("league_roster", "who has a player, or who is on a roster"),
    ("league_strength", "how good a roster or team is, which team is best"),
    ("league_trade", "whether a trade is fair or worth making"),
    ("league_lineup", "start or sit, who to play"),
    ("league_moves", "waivers, pickups, drops, trades already made, the draft"),
    ("nfl", "NFL players, teams, injuries or games"),
    ("sports", "another sport, a college game, a sports bet or parlay"),
    # the room
    ("member_record", "a member's or the room's trade results or win rate"),
    ("member_positions", "what a member or the room holds now"),
    ("chat_recap", "a summary of what was said"),
    ("chat_count", "how often a word was said, or how many messages"),
    ("chat_quote", "what someone said"),
    ("room_rank", "a ranking of members"),
    ("member_talk", "a roast, an opinion or a remark about a member"),
    # anything else
    ("linked_content", "what a linked page, post, filing, image or file says"),
    ("definition", "what a term, phrase or acronym means"),
    ("general_fact", "another factual question"),
    ("task", "arithmetic, writing or another task"),
    ("none", "nothing is asked"),
]
ASKED = [k for k, _ in ASKED_FACTS]

INSTRUCTION = (
    "You read one message sent to a bot in a Discord room of options and crypto traders, and say what it "
    "asks for. Context blocks in square brackets may come first: the channel, room members named in the "
    "message, what the replied-to message is about, the message being replied to, earlier messages. The "
    "asker's own words are the last lines. A reply is read with the message it answers: \"what is its "
    "price target\" under an answer about a stock is about that stock. Reply with JSON only.\n\n"
    "request: true when the asker's words ask or tell the bot to do something (a question, \"give me\", "
    "\"explain\", \"summarize\"). false for a statement, a reaction or a joke that asks for nothing.\n\n"
    "domain, exactly one of:\n"
    "- stock: a named company, stock or fund.\n"
    "- crypto: a coin or token.\n"
    "- market: the market as a whole, an index, trading hours and rules, which companies report.\n"
    "- macro: economic releases, the Fed, rates.\n"
    "- league: the room's fantasy football league, or NFL players and games.\n"
    "- room: the room's members: their trades, records, positions, messages or rankings, or talk about them.\n"
    "- general: any other factual or task request (general knowledge, a linked page, arithmetic, writing).\n"
    "- banter: jokes, insults and chat that ask for no fact.\n\n"
    "In the football channel a message is about the league unless it plainly asks about a market. There "
    "\"BK\", \"PPG\", \"CMC\" and \"top 5\" are a manager, points per game, a player and the standings.\n\n"
    "tickers: the US-listed stock or fund symbols, index symbols (SPX, NDX, VIX) or coins (BTC, ETH, SOL) "
    "the request is about, in capitals, in the order named. A company named in words becomes its symbol "
    "(Nvidia is NVDA, \"teslas\" is TSLA). A reply that names none and asks about the same thing takes the "
    "symbols in \"[the replied-to message is about: ...]\". A reply that names another company is about "
    "that company. A room member's name is never a ticker, and neither is an ordinary word or an acronym the "
    "sentence explains. Empty when the request is about none.\n\n"
    "members: the room members the request is about, as written. \"ASKER\" when it is about the asker's own "
    "team, trades, positions or record (\"my\", \"I\", \"we\"). Empty when it is about none.\n\n"
    "asked: one to three of the facts below, the most specific that fit, most important first.\n"
    + "\n".join(f"- {k}: {d}." for k, d in ASKED_FACTS)
    + "\n\nnote: at most 12 words saying what the asker wants.")

SCHEMA = {"type": "OBJECT", "properties": {
    "request": {"type": "BOOLEAN"},
    "domain": {"type": "STRING", "enum": DOMAINS},
    "tickers": {"type": "ARRAY", "items": {"type": "STRING"}},
    "members": {"type": "ARRAY", "items": {"type": "STRING"}},
    "asked": {"type": "ARRAY", "items": {"type": "STRING", "enum": ASKED}},
    "note": {"type": "STRING"}},
    "required": ["request", "domain", "tickers", "members", "asked", "note"]}


def parse(raw: str) -> dict | None:
    """The call's JSON as {request, domain, tickers, members, asked, note},
    or None when it is not the form asked for."""
    try:
        out = json.loads(raw or "")
    except (ValueError, TypeError):
        return None
    if not isinstance(out, dict) or out.get("domain") not in DOMAINS:
        return None
    asked = [a for a in (out.get("asked") or []) if a in ASKED]
    # the same fact twice is one fact, and "none" beside a fact is the fact
    asked = list(dict.fromkeys(asked))
    if len(asked) > 1:
        asked = [a for a in asked if a != "none"]
    tickers = ["".join(c for c in str(t).upper() if c.isalnum() or c == ".") for t in out.get("tickers") or []]
    return {"v": VERSION, "request": bool(out.get("request")), "domain": out["domain"],
            "tickers": [t for t in tickers if t][:6],
            "members": [str(m)[:40] for m in (out.get("members") or []) if str(m).strip()][:6],
            "asked": asked[:3] or ["none"], "note": str(out.get("note") or "")[:120]}


def frame(question: str, channel_name: str = "", *, football_channel: bool = False,
          members: list[str] | tuple[str, ...] = (), about: list[str] | tuple[str, ...] = ()) -> str:
    """The text the model reads: the inputs code knows, then the question.
    `about`: the symbols the replied-to answer was about, from its stored
    record or, failing that, the symbols written in it."""
    head = [f"[channel: #{channel_name}" + (", the football channel" if football_channel else "") + "]"]
    if members:
        head.append("[room members named in the message: " + ", ".join(list(members)[:8]) + "]")
    if about:
        head.append("[the replied-to message is about: " + ", ".join(list(about)[:4]) + "]")
    return "\n".join(head) + "\n" + (question or "").strip()[-2400:]


def config(safety_settings=None):
    from google.genai import types
    return types.GenerateContentConfig(
        system_instruction=INSTRUCTION, safety_settings=safety_settings, temperature=0.0,
        max_output_tokens=300, response_mime_type="application/json", response_schema=SCHEMA,
        thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"))


async def read(question: str, channel_name: str = "", *, football_channel: bool = False,
               members: list[str] | tuple[str, ...] = (), about: list[str] | tuple[str, ...] = (),
               safety_settings=None, client=None, timeout: float = READ_TIMEOUT_S) -> dict | None:
    """One structured reading of the question, or None on any failure or a
    slow reply. `client` is for the probe, which must not write the spend
    ledger from a second process."""
    from config import settings
    if client is None:
        from discord_bot.ask_reader import _get_client
        client = _get_client()
    if client is None or not (question or "").strip():
        return None
    try:
        resp = await asyncio.wait_for(client.aio.models.generate_content(
            model=settings.ask_gemini_model or settings.gemini_model,
            contents=frame(question, channel_name, football_channel=football_channel, members=members,
                           about=about),
            config=config(safety_settings)), timeout)
    except Exception as e:
        log.info(f"/ask request reading: none ({type(e).__name__})")
        return None
    return parse((getattr(resp, "text", None) or "").strip())
