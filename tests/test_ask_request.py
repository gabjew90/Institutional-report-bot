"""discord_bot/ask_request.py: the structured reading of a question
(2026-12-08), recorded in shadow."""
import asyncio
import inspect
import json

from discord_bot import ask_request as RQ


def test_the_asked_list_is_closed_and_has_no_duplicates():
    assert len(RQ.ASKED) == len(set(RQ.ASKED))
    assert RQ.SCHEMA["properties"]["asked"]["items"]["enum"] == RQ.ASKED
    assert RQ.SCHEMA["properties"]["domain"]["enum"] == RQ.DOMAINS
    # every fact is described to the model under its own id
    for k, _ in RQ.ASKED_FACTS:
        assert f"- {k}: " in RQ.INSTRUCTION, k
    # the facts this week's misread questions asked for
    for k in ("analyst_view", "options_flow", "valuation", "trading_rules", "linked_content",
              "league_points", "league_playoffs", "member_positions"):
        assert k in RQ.ASKED, k


def test_parse_keeps_only_listed_facts_and_cleans_tickers():
    raw = json.dumps({"request": True, "domain": "stock", "tickers": ["$nvda", "CB RS", ""],
                      "members": ["ASKER", " "], "asked": ["analyst_view", "made_up", "analyst_view", "none"],
                      "note": "wants the price target"})
    out = RQ.parse(raw)
    assert out == {"v": RQ.VERSION, "request": True, "domain": "stock", "tickers": ["NVDA", "CBRS"], "members": ["ASKER"],
                   "asked": ["analyst_view"], "note": "wants the price target"}
    # nothing listed is "none", never an empty list
    assert RQ.parse(json.dumps({"request": False, "domain": "banter", "tickers": [], "members": [],
                                "asked": ["nope"], "note": ""}))["asked"] == ["none"]


def test_parse_refuses_what_is_not_the_form():
    assert RQ.parse("not json") is None
    assert RQ.parse(json.dumps({"domain": "weather"})) is None
    assert RQ.parse(json.dumps(["league"])) is None
    assert RQ.parse("") is None


def test_the_frame_carries_the_channel_and_the_members_code_found():
    text = RQ.frame("what are the odds of BK missing the playoffs?", "fantasy-football",
                    football_channel=True, members=["bk", "bankerkyle"])
    assert text.splitlines()[0] == "[channel: #fantasy-football, the football channel]"
    assert text.splitlines()[1] == "[room members named in the message: bk, bankerkyle]"
    assert text.endswith("what are the odds of BK missing the playoffs?")
    plain = RQ.frame("whats nvda at", "stonks")
    assert plain.splitlines()[0] == "[channel: #stonks]" and "room members" not in plain


def test_read_returns_none_with_no_client_or_no_question():
    class Dead:
        class aio:
            class models:
                @staticmethod
                async def generate_content(**kw):
                    raise RuntimeError("down")
    assert asyncio.run(RQ.read("", "x", client=Dead())) is None
    assert asyncio.run(RQ.read("whats nvda at", "x", client=Dead())) is None


def test_read_parses_the_models_answer():
    class Resp:
        text = json.dumps({"request": True, "domain": "league", "tickers": [], "members": ["ASKER"],
                           "asked": ["league_points"], "note": "average points per game"})
    seen = {}

    class Fake:
        class aio:
            class models:
                @staticmethod
                async def generate_content(**kw):
                    seen.update(kw)
                    return Resp()
    out = asyncio.run(RQ.read("what's my avg PPG", "fantasy-football", football_channel=True, client=Fake()))
    assert out["domain"] == "league" and out["asked"] == ["league_points"] and out["tickers"] == []
    assert seen["contents"].startswith("[channel: #fantasy-football, the football channel]")


def test_the_reading_is_recorded_in_shadow_and_decides_nothing():
    import config
    from discord_bot import bot
    assert config.Settings.model_fields["ask_request_shadow"].default is True
    src = inspect.getsource(bot)
    # started in phase 0, kept on the route the turn ends up with, written to the ledger record
    assert "if settings.ask_request_shadow:" in src
    assert "_ask_route.request_task = _rq_shadow" in src
    assert '"request": _ask_meta.get("request_reading"),' in src
    # no route and no answer reads it
    from discord_bot import ask_router
    assert "request_reading" not in inspect.getsource(ask_router)
    assert src.count("request_reading") == 3
