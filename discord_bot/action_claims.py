"""The bot cannot schedule anything or message anyone later (2026-10-08 audit).

On 2026-10-07 BK asked "remind me to ping Wock in 2h13m". The bot said the
"stopwatch is running", and when BK came back with "you never sent me a
reminder" it answered "consider wock officially pinged". Nothing was ever
sent. The bot answers when asked and has no reminder, timer or messaging
tool, so a request for one gets the honest answer in code, and an answer
that claims such an action is replaced with it.

A request to be told when something happens ("tell me as soon as avgo
reports", 2026-12-09, audit run 17 A2) is the same missing tool with a
question inside it: when the company reports. That answer is kept, and
code puts one line in front saying no message will come (`notify_first`).
Until then the bot gave the report's rundown and said nothing of the
request.

A reminder asked for by date and not by "in 2 hours" ("remind me next month
about this", 2026-12-29, and "remind us 6 months from now", twice on 06-04)
was missed, and the bot answered "noted. January 29, 2027. we'll check".
`_WHEN` is every way of naming a later time.
"""
from __future__ import annotations

import re

HONEST_LINE = ("→ I can't set reminders, run timers or ping anyone later: I only answer "
               "when someone asks me. Set a reminder on your phone and tag them yourself.")

NOTIFY_LINE = "→ I can't message you when that happens: I only answer when someone asks me."

# The asker is talking about reminders, pings or timers at all.
_TOPIC_RE = re.compile(
    r"\b(?:remind(?:er|ers|ed|ing)?|ping(?:ed|ing)?|timer|alarm|stopwatch|countdown"
    r"|notify|alert\s+(?:me|him|her|them))\b", re.I)
# A later time, in any wording: "next month", "6 months from now", "on Friday",
# "Jan 29", "before the close". "again" is left out ("remind me again what
# you said" asks for the past), so is a bare "next" ("next earnings date"), and
# a time that can also be past counts only when the reminder follows it or the
# message ends there (_THEN: "remind me Friday to sell", never "remind me on Dec
# 10 what did CPI do" or "remind me this year how much SPY is up").
_UNIT = (r"(?:min(?:ute)?|hour|hr|day|week|weekend|month|quarter|year|afternoon|evening|night)s?")
_DAY = (r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?s?"
        r"|(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
        r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+\d{1,2}(?:st|nd|rd|th)?)")
_THEN = r"(?=\s*(?:$|[.!?\n]|(?:to|about|that|if|at\s+\d+)\b))"
_WHEN = (r"(?:tomorrow|tonight|later"
         r"|(?:in\s+)?(?:a|an|one|two|three|six|\d+)\s+\w+\s+from\s+(?:now|today)"
         r"|(?:before|after|at)\s+(?:the\s+)?(?:open|close|bell|earnings|lunch)" + _THEN +
         r"|(?:next|every|each)\s+(?:" + _UNIT + "|" + _DAY + r")(?:" + _THEN + r"|(?=\s+(?:how|what|where|when|who)\b))"
         r"|(?:this\s+(?:" + _UNIT + "|" + _DAY + r")"
         r"|(?:(?:on|by|before|after|come)\s+)?(?:" + _DAY + r"|(?:the\s+)?\d{1,2}(?:st|nd|rd|th|/\d{1,2})))" + _THEN + ")")
# ...and is asking the bot to do it.
# Imperative only, at the start of the message: "why did BK ping me in
# general" asks about a past ping, and "remind me when NVDA reports" asks
# for a date.
_REQUEST_RE = re.compile(
    r"^\s*(?:<@!?\d+>\s*)?(?:(?:hey\s+)?(?:bot|omniwiz)[,:]?\s+)?"
    r"(?:(?:pls|please|yo)\s+)?(?:(?:can|could|will|would)\s+(?:you|u)\s+)?(?:pls\s+|please\s+)?"
    r"(?:remind\s+(?:me|us|him|her|them|<@!?\d+>|@?\w+)\s+(?:to|in|at|about|" + _WHEN + r")"
    r"|set\s+(?:a|an|the|up\s+a)?\s*(?:reminder|timer|alarm)"
    r"|(?:ping|tag|message|dm|notify|alert)\s+(?:me|us|him|her|them|<@!?\d+>|@?\w+)\s+"
    r"(?:in|at|when|after|" + _WHEN + r"))\b", re.I)
# A request to be told later, when an event happens. "tell me when NVDA
# reports" is left out: it asks for the date. "as soon as", "once" and "the
# second" ask for a message at the time, and so do "remind me when" and
# "let me know when" (the date is still the answer under the line).
_LEAD = (r"(?:^|[.!?,;\n])\s*(?:<@!?\d+>\s*)?(?:(?:hey\s+)?(?:bot|omniwiz)[,:]?\s+)?"
         r"(?:(?:pls|please|yo)\s+)?(?:(?:can|could|will|would)\s+(?:you|u)\s+)?(?:pls\s+|please\s+)?")
_WHO = r"(?:me|us|him|her|them|<@!?\d+>|@?\w+)"
_AT_ONCE = r"(?:as\s+soon\s+as|once|the\s+(?:second|minute|moment|instant)|right\s+when|whenever)"
_EVENT_RE = re.compile(
    _LEAD + r"(?:(?:tell|update|text|warn)\s+" + _WHO + r"\s+" + _AT_ONCE
    + r"|remind\s+" + _WHO + r"\s+(?:when|" + _AT_ONCE + r")"
    + r"|let\s+" + _WHO + r"\s+know\s+(?:when|" + _AT_ONCE + r")"
    + r"|give\s+(?:me|us)\s+a\s+(?:heads[\s-]*up|shout)\s+(?:when|" + _AT_ONCE + r"))\b", re.I)
# First-person or bot-voice claims of having done, or being about to do, it.
# Read with a straight apostrophe: the model types both.
_CLAIM_RE = re.compile(
    r"\b(?:i(?:'ve|\s+have)?\s+(?:pinged|sent|set|scheduled|messaged|dm'?d|tagged|notified|reminded)"
    r"|(?:i|we)(?:'ll|\s+will)\s+(?:remind|ping|message|dm|tag|notify|hit\s+you)"
    r"|(?:officially|already)\s+pinged|consider\s+\S+\s+(?:officially\s+)?pinged"
    r"|reminder(?:'s|\s+is)?\s+(?:set|locked|scheduled|on)|(?:timer|stopwatch|clock|countdown)"
    r"(?:'s|\s+is)\s+(?:running|set|ticking|started)|locked\s+in\s+for)\b", re.I)


def _timed(asker_words: str) -> bool:
    """A reminder, timer or ping asked for at a time: nothing else is asked."""
    return bool(_REQUEST_RE.search(asker_words or ""))


def asks_notice(asker_words: str) -> bool:
    """A message asked for when an event happens: a question is inside it."""
    return bool(_EVENT_RE.search(asker_words or ""))


def is_reminder_request(asker_words: str) -> bool:
    return _timed(asker_words) or asks_notice(asker_words)


def guard(answer: str, asker_words: str) -> tuple[str, bool]:
    """(answer, replaced). Replaced when the asker asked for a reminder or
    ping at a time, or the conversation is about one and the answer claims
    to have done it."""
    words = asker_words or ""
    if not (_TOPIC_RE.search(words) or asks_notice(words)):
        return answer, False
    if _timed(words) or _CLAIM_RE.search((answer or "").replace("\u2019", "'")):
        return HONEST_LINE, True
    return answer, False


def notify_first(answer: str, asker_words: str) -> tuple[str, bool]:
    """(answer, added). A request to be told when something happens gets
    NOTIFY_LINE in front of the answer to the question inside it."""
    if not answer or not asks_notice(asker_words) or _timed(asker_words):
        return answer, False
    if HONEST_LINE in answer or NOTIFY_LINE in answer:
        return answer, False
    return NOTIFY_LINE + "\n\n" + answer.lstrip(), True
