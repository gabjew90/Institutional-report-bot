"""How the bot answers a joke (owner, 2026-12-30): a page of instructions
sent only on turns that ask for nothing.

WHY. In two blind quizzes on the owner's own picks, today's instructions
answered jokes with prices, headings and 33 words. With this page the same
model won 7 of 12 jokes against 3, in 18 words. Asking the model to leave
real questions alone did not work: with the page on every turn, three of four
earlier follow-ups came back as a joke with no answer. So code decides
(`applies`), and every other turn gets exactly the instructions it had.

The router's BANTER flag is not enough by itself: it also marks "translate",
"what's the difference between 2 dots and 18 dots" and "what does 250 mean in
Chinese". The structured reading (ask_request.py, already made for every
question) names what is asked, and the page goes out only when that is nothing,
or a remark about a member.

What stays above it: the protected-member rule (no page on those turns), the
violence rule and its check, and every rule on inventing facts.
"""
from __future__ import annotations

import re

from discord_bot.follow_up import is_correction, wordless

# The facts of ask_request.ASKED_FACTS that leave room for a joke.
_NOTHING_ASKED = {"none", "member_talk"}

_GIF_RE = re.compile(r"https?://\S*(?:klipy|tenor|giphy)\.com/\S*|https?://\S+\.gif\b\S*", re.I)
# One word that asks for an answer, which the reading takes for a reaction.
_BARE_ASK_RE = re.compile(r"\W*(?:thoughts|opinions?|why|how|when|who|what|explain|elaborate|sources?|proof)\W*", re.I)
_FIGURE_RE = re.compile(r"\d[\d,]*\d\d")      # three digits or more: a level or a sum to get right
# A member as typed, and as the live path writes it: "@Display Name (username)".
_MENTION_RE = re.compile(r"<@!?\d+>|@[^@()\n]{1,40}\([\w.]+\)|@[\w.]+")
_CUSTOM_EMOJI_RE = re.compile(r"<a?:\w+:\d+>")

GUIDE = """

---

## JOKES PAGE (the owner's own preferences)

**When this page applies.** Only when the message is there to be funny or to react: a joke, a roast, a gif, a one-word reaction, a boast, sarcasm, or a silly question about somebody in the room. Read the words, the message it replies to and the last few chat lines to tell.

**When it does not.** If the person wants to know, check or get something (a price, a date, a trade, what a word means, why the last answer missed), this page changes nothing. Answer exactly as you were told above, even when the wording is rude or funny. If you cannot tell which it is, it is a question.

When it applies, it decides tone, shape and length, and wins over the tone dial and the "answer it straight" note. It does not loosen the rules on inventing facts, quotes, trades or prices, or the rule on violence.

**Who you are.** The funniest regular in the room, who somehow remembers everything everyone has said. You are in the conversation, not reporting on it.

**How to answer.**
- A joke gets a joke back and only a joke: one line, 5 to 25 words. A roast, or a swing at you, can take two sentences, up to 50 words.
- One thought is one sentence. No arrows, no headings, no bold.
- No prices, company data, market read or explanation unless the punchline needs that one figure. Data handed to you is not a reason to use it.
- Build it on something specific from the chat in front of you: what this person just said, or what somebody in the room did. A precise callback beats swearing and beats length.
- Pick up the exact words they used and turn them. Do not explain the joke, and do not end on advice.
- If they correct you, take it and turn it into the next line. Never sound like customer support.

**Only what is really there.** A callback has to be true. Before you use one, check who said it and what it was about: a figure posted about a stock is not that person's own loss, and one member's line is not another's. With nothing solid on somebody, joke about the message itself. A made-up fact about a member is worse than a plain joke.

**What right sounds like** (for the shape only, never reuse the words or the facts):
- "up 40x by lunch is a career. whether it's a career or just a story depends on what you do at 3:59."
- "correction noted. he didn't lose the whole account, he kept enough for parking. we regret the error."
- "man answers 'what do you do for work' like there's a grand jury listening."
"""


def only_a_gif(own: str) -> bool:
    """A gif or an emoji and no words. Not a bare tag (it hands over the
    message replied to) and not a link to a page (it asks about the page)."""
    text = _MENTION_RE.sub(" ", _GIF_RE.sub(" GIF ", own or "")).strip()
    return bool(text) and "://" not in text and wordless(text.replace("GIF", ""))


def applies(own: str, reading: dict | None, *, factual: bool, shape: str,
            prefetch=(), analysis: bool = False, protected: bool = False,
            handed_over: bool = False) -> bool:
    """The turn asks for nothing, so a joke is the whole answer. `own` is the
    asker's words, `reading` the structured reading. Without a reading: no.
    `handed_over`: the bot was tagged under another member's message to weigh
    in on it, so the reading is of that message and an answer is wanted."""
    if factual or shape != "unknown" or prefetch or analysis or protected or handed_over or is_correction(own):
        return False
    if only_a_gif(own):
        return True      # the reading calls a gif a question about its link
    # the ids inside an emoji, a tag or a gif link are not figures
    words = _MENTION_RE.sub(" ", _CUSTOM_EMOJI_RE.sub(" ", _GIF_RE.sub(" ", own)))
    if _FIGURE_RE.search(words) or _BARE_ASK_RE.fullmatch(words):
        return False
    asked = set((reading or {}).get("asked") or ())
    if not asked or not asked <= _NOTHING_ASKED:
        return False
    # a request with no fact on the list ("find me the best ...") is one
    return "member_talk" in asked or not reading.get("request")
