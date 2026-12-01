"""Whether a screenshot read as an exit shows that an exit happened.

Audit run 15 (2026-12-01): "what ACCH positions do people have" was answered
"zero unclosed positions, everyone posted exits" while three members still
held 922,500 shares between them. Every stored ACCH "close" was a broker
position screen ("Symbol | P/L Open | +150000") posted to show the gain.
The screenshot prompt told the model that a gain card with no caption is a
close ("the poster doesn't silently post profit screens unless they just
took the win"), and 259 of the 624 closes and trims stored from 10-17 to
11-30 were read from the image alone that way.

The rule here: a close or trim read from a screenshot stands only when the
message says an exit happened (sell or exit words in the caption) or the
screen shows one (a sell fill, "Sell To Close", realized profit, "Sold").
Otherwise it is a mark: the position is still held, at the gain shown. A
mark is stored with action 'mark' and read by no tally, so it never counts
as a win, a loss or an exit. Rows read from text are not touched: their
words are the evidence.
"""
from __future__ import annotations

import re

MARK = "mark"
MARK_NOTE = "read as an exit, but neither the message nor the screen shows one: stored as a mark"

# Words in the poster's own message that say the position was sold. A
# broad list keeps the model's close, which is the old behaviour, so a word
# missing here costs a real close; a word wrongly here keeps a false one.
# "close" alone is not on it ("230% was at the close" is the market's close).
_CAPTION_EXIT_RE = re.compile(
    r"\b("
    r"sold|sell(?:ing|s)?|exit\w*|closed|closing (?:it|out|them|my)|"
    r"(?:i'?m|im|i am|got|get|getting|cashed|stopped|cut|bailed|was) out|"
    r"all (?:\w+ ){0,2}out|^\W*out\b|"
    r"sl hit|stop(?:ped)?(?: loss)? hit|secure(?:d)? (?:the )?bags?|"
    r"clip(?:ped|ping)? (?:this|it|them|some|these)|"
    r"(?:took|take|cut|sold|sell) (?:\d+/\d+|half)|(?:\d+/\d+|half|one|two|some) off\b|"
    r"(?:we'?re|i'?m|im) done\b|only \d+ (?:\w+ ){0,2}left|roll(?:ed|ing)\b|"
    r"out (?:at|of (?:it|this|that|the trade|my position))|"
    r"cut(?:ting)? (?:it|them|my|the|all|some|size|loss|losses)|i cut|de-?risk(?:ed|ing)?|"
    r"bail(?:ed|ing)?(?: out)?|one off|took one off|rid(?:e|ing) the rest|"
    r"took (?:profit|profits|p|the|it|half|some off|some profits?|my|a|gains?|the l)|"
    r"tak(?:e|ing) (?:profit|profits|gains?|the l|the scalp)|toke the l|scalped|"
    r"tp'?d|tpd|t\.p\.|"
    r"bing bong|stopped|stop(?:ped)? out|"
    r"papered|paper ?handed|cashed|secured|locked in|banked|"
    r"trim(?:med|ming)?|shaved|scaled out|runners?|free ride|"
    r"accept(?:ed|ing)? (?:the )?(?:defeat|loss|l)|ate (?:the|a) (?:l|loss)|"
    r"dumped|flipped it|flattened|done with (?:it|this)"
    r")\b",
    re.IGNORECASE | re.MULTILINE,
)

# On-screen text that only an executed exit produces. A bare "Close" or
# "Sell" is not on it: quote screens carry Buy/Sell buttons and a Close
# button to dismiss them.
_SCREEN_EXIT_RE = re.compile(
    r"("
    r"sell to close|buy to close|position effect\W{0,4}close|"
    r"(?<!date )\bsold\b|sold at|"
    # A broker's order history: "Sell MU $730 Call 11/11 | +$720.00".
    r"\bsell [A-Z]{1,6}\W{1,3}\$?[\d,.]+ (?:call|put)\b|"
    r"realized (?:p&l|p/l|pnl|profit|gain|loss|return)|realised|closed? pnl|"
    r"filled order\W{0,6}sell|order (?:filled|executed)\W{0,12}sell|"
    r"\bsell\s+(?:[\d,]+|[A-Z]{1,6}\b)[^|\n]{0,40}\|?\W{0,6}(?:filled|executed)|"
    r"(?:filled|executed)\W{0,12}sell\b|"
    r"\bclosed (?:position|trade|for|on)|position closed|exit price|credit at close"
    r")",
    re.IGNORECASE,
)


_WORD_RE = re.compile(r"[a-z']+")


def caption_says_exit(text: str | None) -> bool:
    """The poster's own words say the position was sold. A question ("YOLO,
    sell, or sell half?") says nothing yet; a short caption that is just
    "out" (emoji around it included) does."""
    if not text:
        return False
    t = text.strip().replace("’", "'").replace("‘", "'")
    if t.endswith("?"):
        return False
    words = _WORD_RE.findall(t.lower())
    if "out" in words and len(words) <= 3:
        return True
    return bool(_CAPTION_EXIT_RE.search(t))


def screen_shows_exit(screen_text: str | None) -> bool:
    return bool(screen_text and _SCREEN_EXIT_RE.search(screen_text))


def screen_part(ocr_text: str | None) -> str:
    """The transcribed screen of a cached OCR block, without the model's
    SUMMARY paragraph (a summary can call a position screen a close)."""
    if not ocr_text:
        return ""
    head = re.split(r"\n\s*SUMMARY:", ocr_text, maxsplit=1)[0]
    return head


def checked_action(action: str | None, *, from_image: bool, caption: str | None,
                   ocr_text: str | None = None) -> str | None:
    """The action to store. Returns 'mark' for a close or trim read from a
    screenshot whose message and screen show no exit; returns the action
    unchanged otherwise, and also when the screen's text is not known yet
    (`ocr_text` None), so a later pass can decide.

    The message being replied to is not evidence: it is usually the post
    that opened the position ("Took some 12/18 282c cons at 3.7")."""
    a = (action or "").strip().lower()
    if a not in ("close", "trim") or not from_image:
        return action
    if caption_says_exit(caption):
        return action
    if ocr_text is None:
        return action
    if screen_shows_exit(screen_part(ocr_text)):
        return action
    return MARK
