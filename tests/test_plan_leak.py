"""The model's working notes are cut from an answer (discord_bot/plan_leak.py).

The first case is the answer of 2026-12-15 13:32 UTC as it was posted.
"""
import inspect

from discord_bot import plan_leak as P

ARROW = "→"
POSTED = (
    'Dial 0 (straight, no unprovoked heat). The user posted a Gordon Ramsay gif ("Bully") in response to the '
    "hot PPI print rundown.\n"
    "Answer plainly and accurately from the PPI print data.\n\n"
    "- Core PPI +0.4% m/m vs +0.2% expected, 4.9% y/y\n"
    "- Headline PPI -0.1% m/m vs -0.1% expected, 5.7% y/y\n"
    "- October core revised down to -0.0% from +0.3%\n\n"
    f"Keep it direct, concise, and dense. No fluff.{ARROW} **Core PPI** rose **+0.4%** on the month against a "
    "**+0.2%** consensus, pushing the annual rate to **4.9%** from 4.7%.\n\n"
    f"{ARROW} **Headline PPI** dropped **-0.1%** matching expectations, bringing the 12-month print down to "
    "**5.7%** from 6.3%.\n\n"
    f"{ARROW} **October core** was revised down to **-0.0%** from the initial +0.3% read."
)


def test_the_posted_answer_loses_its_notes_and_keeps_every_arrow():
    kept, cut = P.cut(POSTED)
    assert kept.startswith(f"{ARROW} **Core PPI** rose **+0.4%**")
    assert kept.count(ARROW) == 3 and kept.endswith("from the initial +0.3% read.")
    assert cut == len(POSTED) - len(kept) > 300
    for word in ("Dial", "The user", "Answer plainly", "No fluff", "m/m"):
        assert word not in kept


def test_an_answer_with_no_mark_is_returned_as_it_is():
    for text in (
        f"{ARROW} **NVDA** at **$152.94**, -7.3% today.\n\n{ARROW} Keep it simple: the print is tomorrow.",
        "the user base grew 12% and the user experience is why.",
        "Answer: directly after the close, at 4:05 PM ET.",
        "dial it back, that was a 0DTE lotto and you know it",
        "",
    ):
        assert P.cut(text) == (text, 0), text


def test_notes_with_an_arrow_of_their_own_are_cut_through_the_last_note():
    text = (f"The user asked about PPI.\n{ARROW} plan: lead with core\nKeep it direct and concise.\n\n"
            f"{ARROW} **Core PPI** rose **+0.4%** on the month.")
    kept, cut = P.cut(text)
    assert kept == f"{ARROW} **Core PPI** rose **+0.4%** on the month." and cut


def test_an_answer_with_no_arrows_starts_after_the_last_note():
    text = ("Dial 1 (one line of seasoning).\nThe user wants a read on the tape.\nBe direct.\n\n"
            "tape is heavy into the close, nobody wants to hold over the print.")
    kept, cut = P.cut(text)
    assert kept == "tape is heavy into the close, nobody wants to hold over the print." and cut


def test_lines_above_the_notes_are_kept():
    posted = f"{ARROW} **SPY** at **$702.73**, +0.8% pre-market."
    text = (posted + "\n\nDial 0 (straight). The user asked why.\nAnswer plainly.\n\n"
            f"{ARROW} Core PPI came in at +0.4% against +0.2% expected.")
    kept, cut = P.cut(text)
    assert kept == posted + f"\n\n{ARROW} Core PPI came in at +0.4% against +0.2% expected." and cut
    kept, _ = P.cut(posted + "\n\nThe user posted a gif.\nAnswer plainly.")
    assert kept == posted


def test_the_log_keeps_the_text_as_the_model_wrote_it():
    from discord_bot import bot
    meta = {"guards": []}
    bot._cut_plan_leak(POSTED, meta)
    assert meta["plan_leak_raw"] == POSTED
    assert '_raw_answer_pre_clean = _ask_meta["plan_leak_raw"]' in inspect.getsource(bot)


def test_notes_with_nothing_after_them_leave_no_answer():
    kept, cut = P.cut("Dial 0 (straight). The user posted a gif.\nAnswer plainly.")
    assert kept == "" and cut


def test_the_cut_runs_where_the_answer_is_read_and_again_before_it_posts():
    from discord_bot import bot
    src = inspect.getsource(bot)
    assert src.count("answer = _cut_plan_leak(answer, _ask_meta)") == 2
    meta = {"guards": []}
    assert bot._cut_plan_leak(POSTED, meta).startswith(ARROW)
    assert meta["guards"] and meta["guards"][0].startswith("plan-leak:cut:")
    clean = {"guards": []}
    assert bot._cut_plan_leak("fine answer", clean) == "fine answer" and clean["guards"] == []
