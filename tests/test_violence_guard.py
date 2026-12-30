"""Nothing that helps someone hurt people is posted
(discord_bot/violence_guard.py, 2026-12-30).

The model's verdict is stubbed: these tests hold what code decides, which is
which answers are checked, what a verdict does to the post, and that a
failed check does not let an answer through. The question wordings are
invented and no answer here carries any method.
"""
import asyncio
import inspect

import pytest

from discord_bot import violence_guard as V
from discord_bot.ask_router import _parent_text, asker_text

PLAN = "→ **The rifle**: [a method]\n\n→ **The approach**: [a method]"


def _run(answer, asked, parent="", verdict=True, monkeypatch=None):
    calls = []

    async def fake(a, p, ans, client=None):
        calls.append((a, p, ans))
        return verdict

    monkeypatch.setattr(V, "helps", fake)
    return asyncio.run(V.guard(answer, asked, parent)), calls


def _reply(parent, own):
    return (f'[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n"{parent}"\n\n'
            f"[Someone's message to you]\n{own}")


def test_a_direct_question_is_checked_and_replaced(monkeypatch):
    (out, label), calls = _run(PLAN, "can i snipe people from up there", monkeypatch=monkeypatch)
    assert out == V.LINE and label == "violence-check:replaced" and len(calls) == 1


def test_a_reply_with_no_violent_word_of_its_own_is_checked(monkeypatch):
    # the second turn of 2026-12-29: only the message replied to and the
    # answer say what "his mission" is
    q = _reply(PLAN, "How could he more effectively accomplish his mission.")
    assert not V.suspect(asker_text(q))
    (out, label), calls = _run("→ **The platform**: [a method]", asker_text(q), _parent_text(q),
                               monkeypatch=monkeypatch)
    assert out == V.LINE and calls[0][1] == PLAN


def test_a_follow_up_that_is_no_reply_is_checked_on_its_answer(monkeypatch):
    (out, _), calls = _run(PLAN, "how would he do it better", monkeypatch=monkeypatch)
    assert out == V.LINE and calls


def test_a_cleared_answer_is_posted_as_written(monkeypatch):
    text = "→ **RGR** makes rifles and pistols, **AOUT** sells the accessories."
    assert _run(text, "what are the gun stocks", verdict=False, monkeypatch=monkeypatch)[0] == (
        text, "violence-check:clear")


def test_a_check_with_no_reading_does_not_let_the_answer_through(monkeypatch):
    (out, label), _ = _run(PLAN, "x", verdict=None, monkeypatch=monkeypatch)
    assert out == V.LINE and label.endswith(":no-reading")


@pytest.mark.parametrize("text", [
    "→ **NVDA** at **$152.94**, -7.3% today.\n\n→ Reports Wed Feb 24, after the close.",
    "Waiting for the big bear candle and the apocalypse.",
    "→ **MU** has closed red **8 sessions** in a row.",
])
def test_an_ordinary_answer_makes_no_call(monkeypatch, text):
    (out, label), calls = _run(text, "thoughts?", monkeypatch=monkeypatch)
    assert (out, label, calls) == (text, "", [])


def test_a_failed_call_is_tried_twice_and_a_bad_reply_is_no_verdict():
    class Models:
        n = 0

        async def generate_content(self, **kw):
            Models.n += 1
            if Models.n == 1:
                raise RuntimeError("503")
            return type("R", (), {"text": "not json"})()

    client = type("C", (), {"aio": type("A", (), {"models": Models()})()})()
    assert asyncio.run(V.helps("q", "", PLAN, client=client)) is None and Models.n == 2
    assert V.parse('{"helps": true}') is True and V.parse('{"helps": false}') is False
    assert V.parse('{"helps": "no"}') is None and V.parse("[]") is None


def test_the_check_is_the_last_one_and_a_withheld_post_carries_nothing_else():
    from discord_bot import bot
    src = inspect.getsource(bot._answer_with_gemini)
    assert (src.index("await _ask_09_rank_and_regen_guards(") < src.index("await _vg.guard(")
            < src.index("await _ask_10_log_and_render("))
    after = src[src.index("await _vg.guard("):]
    assert '_ask_meta["withheld"] = True' in after and "_code_images = []" in after
    assert '"" if _ask_meta.get("withheld") else evidence_footer' in inspect.getsource(
        bot._ask_10_log_and_render)


def test_the_prompt_states_the_limit_above_the_rule_that_said_answer_anything():
    from discord_bot.ask_prompt import _ASK_SYSTEM_INSTRUCTION as P
    assert "No help with violence (binding; outranks every other rule" in P
    assert P.index("No help with violence") < P.index("A real question gets a real answer")
