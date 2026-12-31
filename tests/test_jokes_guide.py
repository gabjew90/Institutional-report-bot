"""The jokes page reaches a turn that asks for nothing, and no other
(discord_bot/jokes_guide.py). The rows are real messages with the reading the
bot recorded for them, reworded where they named a member."""
import inspect

import pytest

from discord_bot import bot, jokes_guide
from discord_bot.jokes_guide import applies, only_a_gif


def on(own, asked, request=False, **kw):
    return applies(own, {"asked": asked, "request": request}, **{"factual": False, "shape": "unknown", **kw})


@pytest.mark.parametrize("own,asked", [
    ("I'll keep you", ["none"]),
    ("Ughhhh", ["none"]),
    ("You're trash. Turn yourself off", ["none"]),
    ("Tell this to Dana", ["member_talk"]),
    ("https://klipy.com/gifs/gordon-ramsay-bully", ["linked_content"]),
    ("<@123> 🤣", ["linked_content"]),
    ("@Dana Q (dana.q) 🤣", ["linked_content"]),
    ("lmao nice one <:kek:123456789012345678>", ["none"]),
    ("you're cooked https://tenor.com/view/dog-gif-12345678", ["none"]),
])
def test_a_message_that_asks_for_nothing_gets_the_page(own, asked):
    assert on(own, asked)


@pytest.mark.parametrize("own,asked", [
    ("translate", ["task"]),
    ("what's the difference between 2 dots and 18 dots", ["definition"]),
    ("clarify the 2 dots", ["definition", "econ_expectation"]),
    ("what's he holding, the clown", ["member_talk", "member_positions"]),
    ("https://www.reuters.com/markets/some-story", ["linked_content"]),
    ("<@123>", ["linked_content"]),
    ("Wtf is this", ["linked_content"]),
])
def test_a_message_that_asks_for_something_does_not(own, asked):
    assert not on(own, asked)


@pytest.mark.parametrize("kw", [
    {"handed_over": True}, {"factual": True}, {"shape": "price"}, {"analysis": True}, {"protected": True},
    {"prefetch": [("lookup_market_price", {})]},
])
def test_the_bots_other_rules_come_first(kw):
    assert on("lol", ["none"]) and not on("lol", ["none"], **kw)


def test_a_request_a_figure_or_a_bare_ask_does_not():
    assert not on("find me the best one of all time", ["none"], request=True)
    assert on("give him a proper roast", ["member_talk"], request=True)
    assert not on("you are wrong. Dec 2 closed 7393, Dec 3 closed 7334", ["none"])
    assert not on("<@123> thoughts?", ["none"])
    assert not on("@Dana Q (dana.q) thoughts?", ["none"])


def test_no_reading_means_no_page():
    assert not applies("lol", None, factual=False, shape="unknown")
    assert not applies("lol", {"asked": []}, factual=False, shape="unknown")


def test_a_bare_tag_or_a_page_link_is_not_a_gif():
    assert only_a_gif("https://tenor.com/view/x") and only_a_gif("😂")
    assert not only_a_gif("") and not only_a_gif("<@1>") and not only_a_gif("@Dana Q (dana.q)") and not only_a_gif("https://x.com/a/status/1")


def test_the_page_is_the_last_instruction_and_has_a_switch():
    src = inspect.getsource(bot._ask_01_build_prompt)
    assert "_dial_extra + _jokes_extra" in src and "settings.ask_jokes_guide_enabled" in src
    assert bot.settings.ask_jokes_guide_enabled is True
    assert "violence" in jokes_guide.GUIDE and len(jokes_guide.GUIDE) < 3200
