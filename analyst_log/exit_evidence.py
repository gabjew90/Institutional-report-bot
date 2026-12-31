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

2026-12-31 (owner, after an audit of the ledger): two screenshots of one
held position were two wins because the caption said "runner", and an open
position's unrealized return was a win because "realized" matches inside
"unrealized". So:

  - "runner" names the part still held. It is never a sale by itself.
    "One runner left" says the rest was sold: a partial sale (a trim).
  - a caption that only reports a partial sale makes the exit a trim, so
    it cannot complete the trade.
  - the stored percentage is tied to the field it stands under
    (`percent_field`). The day's change of a quote, a simulated return, an
    unrealized return and a share count are not a result, so the row keeps
    its action and loses the figure.
  - a "Realized PnL" line on a screen that also shows an unrealized one is
    a running total of an open position, not an exit.
"""
from __future__ import annotations

import re

MARK = "mark"
MARK_NOTE = "read as an exit, but neither the message nor the screen shows one: stored as a mark"
PART_NOTE = "the message reports a partial sale: stored as a trim"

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
    # a fraction sold and "only 2 left" are in _PART_RE, which is read too
    r"(?:took|take|cut|sold|sell) half|(?:half|one|two|some) off\b|"
    r"(?:we'?re|i'?m|im) done\b|roll(?:ed|ing)\b|"
    r"out (?:at|of (?:it|this|that|the trade|my position))|"
    r"cut(?:ting)? (?:it|them|my|the|all|some|size|loss|losses)|i cut|de-?risk(?:ed|ing)?|"
    r"bail(?:ed|ing)?(?: out)?|one off|took one off|rid(?:e|ing) the rest|"
    r"took (?:profit|profits|p|the|it|half|some off|some profits?|my|a|gains?|the l)|"
    r"tak(?:e|ing) (?:profit|profits|gains?|the l|the scalp)|toke the l|scalped|"
    r"tp'?d|tpd|t\.p\.|"
    r"bing bong|stopped|stop(?:ped)? out|"
    r"papered|paper ?handed|cashed|secured|locked in|banked|"
    r"trim(?:med|ming)?|shaved|scaled out|free ride|"
    r"accept(?:ed|ing)? (?:the )?(?:defeat|loss|l)|ate (?:the|a) (?:l|loss)|"
    r"dumped|flipped it|flattened|done with (?:it|this)"
    r")\b",
    re.IGNORECASE | re.MULTILINE,
)

# A partial sale in the poster's words, a remainder of runners included. A
# fraction is not an expiry: "sold 12/18 282c" sold the whole position.
_FRACTION = r"(?:1/[2-9]|2/[3-9]|3/[4-9]|4/[5-9])(?![\d/]| *\$?[\d.]+ ?[cp]\b)"
_PART_RE = re.compile(
    r"\b(?:"
    rf"(?:took|take|cut(?:ting)?|sold|sell(?:ing)?) (?:{_FRACTION}|half|some|size|one off|some off|a few)|"
    rf"closed (?:{_FRACTION}|half|some of)|"
    rf"(?:{_FRACTION}|half|one|two|some) off\b|"
    r"only \d+ (?!(?:days?|weeks?|hours?|hrs?|min\w*|trading|sessions?)\b)(?:\w+ ){0,2}left|"
    r"trim(?:med|ming)?|shaved|scaled out|de-?risk(?:ed|ing)?|rid(?:e|ing) the rest|"
    r"sold (?:most|part)|"
    r"leav(?:e|ing) (?:\w+ ){0,3}runners?|runners? left|left (?:\w+ ){0,2}runners?"
    r")\b", re.IGNORECASE)
# ... unless the same words also say that the whole position is gone.
_WHOLE_RE = re.compile(
    r"\b(?:all (?:\w+ ){0,2}out|closed (?:it|out|all|them|the rest|everything)|closed all\w*|"
    r"(?:i'?m|im|i am|got|getting|stopped|was) out|sold (?:the rest|all|everything|it all|out)|"
    r"exited|not leaving (?:\w+ ){0,2}runners?|runners? out|last of)\b", re.IGNORECASE)
# A sale wished for, planned or denied ("I'd like to sell these for 20",
# "not selling yet"): cut before the exit words are read.
_NO_SALE_YET_RE = re.compile(
    # regret: "should've sold", "wish I trimmed"
    r"(?<!never )\b(?:(?:wish(?:ed)?|should|could|would)(?:'ve| have|a)? (?:(?:i|we)(?:'d| had)? )?"
    r"|(?:like|love|want|hope|hoping|plan|planning|trying|gonna|going|tempted|about|waiting|refuse) (?:to )?"
    r"|(?:will|might|may|won'?t|can'?t|don'?t|didn'?t|did not|do not|never|not) )"
    r"(?:just |even |be )?(?:sell(?:ing)?|sold|clos(?:e|ing|ed)|trim(?:med|ming)?|exit(?:ed|ing)?|cut(?:ting)?"
    r"|roll(?:ed|ing)?|tak(?:e|ing) profits?)\b", re.IGNORECASE)
_SELL_OR_HOLD_RE = re.compile(r"\b(?:sell|hold)\W+or\W+(?:sell|hold)\b", re.IGNORECASE)

# On-screen text that only an executed exit produces. A bare "Close" or
# "Sell" is not on it: quote screens carry Buy/Sell buttons and a Close
# button to dismiss them.
_SCREEN_EXIT_RE = re.compile(
    r"("
    r"sell to close|buy to close|position effect\W{0,4}close|"
    r"(?<!date )\bsold\b|sold at|"
    # A broker's order history: "Sell MU $730 Call 11/11 | +$720.00".
    r"\bsell [A-Z]{1,6}\W{1,3}\$?[\d,.]+ (?:call|put)\b|"
    r"closed? pnl|"
    r"filled order\W{0,6}sell|order (?:filled|executed)\W{0,12}sell|"
    r"\bsell\s+(?:[\d,]+|[A-Z]{1,6}\b)[^|\n]{0,40}\|?\W{0,6}(?:filled|executed)|"
    r"(?:filled|executed)\W{0,12}sell\b|"
    r"\bclosed (?:position|trade|for|on)|position closed|exit price|credit at close"
    r")",
    re.IGNORECASE,
)


_UNREALIZED_RE = re.compile(r"\bun-?reali[sz]ed\b", re.IGNORECASE)
_REALIZED_RE = re.compile(r"\breali[sz]ed\b", re.IGNORECASE)
_WORD_RE = re.compile(r"[a-z']+")


def _plain(text: str | None) -> str:
    return (text or "").strip().replace("’", "'").replace("‘", "'")


def caption_says_part(text: str | None) -> bool:
    """The poster's own words report a sale of part of the position and
    nothing says the rest went too."""
    t = _plain(text)
    if not t or t.endswith("?"):
        return False
    t = _NO_SALE_YET_RE.sub(" ", t)
    return bool(_PART_RE.search(t)) and not _WHOLE_RE.search(t)


def caption_says_exit(text: str | None) -> bool:
    """The poster's own words say the position was sold, in whole or in
    part. A question ("YOLO, sell, or sell half?", "sell or hold") says
    nothing yet. A short caption that is just "out" (emoji around it
    included) does."""
    t = _plain(text)
    if not t or t.endswith("?") or _SELL_OR_HOLD_RE.search(t):
        return False
    words = _WORD_RE.findall(t.lower())
    if "out" in words and len(words) <= 3:
        return True
    t = _NO_SALE_YET_RE.sub(" ", t)
    return bool(_CAPTION_EXIT_RE.search(t) or _PART_RE.search(t) or _WHOLE_RE.search(t))


def screen_shows_exit(screen_text: str | None) -> bool:
    if not screen_text:
        return False
    if _SCREEN_EXIT_RE.search(screen_text):
        return True
    # Broker exit cards say "Realized profit". A screen with an unrealized
    # line is a position still open, and its realized line a running total.
    return bool(_REALIZED_RE.search(screen_text)) and not _UNREALIZED_RE.search(screen_text)


def screen_part(ocr_text: str | None) -> str:
    """The transcribed screen of a cached OCR block, without the model's
    SUMMARY paragraph (a summary can call a position screen a close)."""
    if not ocr_text:
        return ""
    head = re.split(r"\n\s*SUMMARY:", ocr_text, maxsplit=1)[0]
    return head


# ---- which field a percentage stands under --------------------------------

QUOTE, SIMULATED, UNREALIZED, REALIZED, POSITION, QUANTITY = (
    "quote", "simulated", "unrealized", "realized", "position", "quantity")
# The fields whose percentage is not the result of a sale.
NOT_A_RESULT = frozenset({QUOTE, SIMULATED, UNREALIZED, QUANTITY})
# The fields whose percentage is not about the poster's position at all.
NOT_THE_POSITION = frozenset({QUOTE, SIMULATED, QUANTITY})
_PCT_RE = re.compile(r"(?<![\d.,])\d[\d,]*(?:\.\d+)?(?=\s*%)")
_TODAY_AFTER_RE = re.compile(r"^\s*%[\s)]*today\b(?!')", re.IGNORECASE)
_FIELD_RE = re.compile(
    r"(?P<simulated>\bsimulated returns?\b)"
    # "Unrealized PnL(ROE)" is one label
    r"|(?P<unrealized>\bun-?reali[sz]ed\b(?:[^\n(]{0,12}\(\s*ro[ei]\b)?)"
    r"|(?P<realized>\breali[sz]ed\b(?:[^\n(]{0,12}\(\s*ro[ei]\b)?)"
    r"|(?P<quote>\btoday'?s (?:return|gain|profit|loss|p&l|p/l|pnl)\b|\bto breakeven\b)"
    r"|(?P<position>\btotal return\b|\bopen p&l\b|\bp/l open\b|\broi\b|\broe\b)", re.IGNORECASE)
_LABEL_REACH = 90
# When a figure stands under several fields, the one that says most about
# the position wins ("Today's return" and "Total return" carry the same
# figure on the day a trade was opened).
_FIELD_ORDER = (REALIZED, UNREALIZED, POSITION, None, SIMULATED, QUOTE)


def percent_field(ocr_text: str | None, gain) -> str | None:
    """The field the stored percentage stands under on the screen, or None
    when the screen does not label it (or does not show it)."""
    try:
        g = abs(float(gain))
    except (TypeError, ValueError):
        return None
    screen = _plain(screen_part(ocr_text))
    found = set()
    last_end = 0
    for m in _PCT_RE.finditer(screen):
        # a label names the first percentage after it and no later one
        start, last_end = max(last_end, m.start() - _LABEL_REACH), m.end()
        if abs(float(m.group().replace(",", "")) - g) > 0.006:
            continue
        if _TODAY_AFTER_RE.match(screen[m.end():]):
            found.add(QUOTE)
            continue
        label = None
        for f in _FIELD_RE.finditer(screen, start, m.start()):
            label = f.lastgroup
        found.add(label)
    if found:
        return next(k for k in _FIELD_ORDER if k in found)
    # "ALAB | 24 | +79 | $362.68": a share count, stored as a percentage
    if g >= 1 and g == int(g) and re.search(rf"(?m)^\s*[+\-−]{int(g)}\s*$", screen):
        return QUANTITY
    return None


_TOTAL_RETURN_RE = re.compile(
    r"\btotal return\b([^%]{0,40}?)\(?\s*([+\-−]?)(\d[\d,]*(?:\.\d+)?)\s*%", re.IGNORECASE)


def total_return(ocr_text: str | None) -> float | None:
    """The position's own return when the screen states exactly one, with
    its sign. Some screens carry the sign on the dollar amount alone."""
    hits = _TOTAL_RETURN_RE.findall(_plain(screen_part(ocr_text)))
    if len(hits) != 1:
        return None
    dollars, sign, num = hits[0]
    if not sign:
        m = re.search(r"[+\-−]", dollars)
        if not m:
            return None
        sign = m.group()
    return float(num.replace(",", "")) * (-1 if sign in ("-", "−") else 1)


# ---- what is stored --------------------------------------------------------

GAIN_NOTES = {
    QUOTE: "the day's change of a quote, not this position's result",
    SIMULATED: "a simulated return, not this position's result",
    UNREALIZED: "the return of a position still open, not a realized one",
    QUANTITY: "a share count, not a percentage",
}


def checked(action: str | None, *, from_image: bool, caption: str | None,
            ocr_text: str | None = None, gain=None) -> tuple[str | None, float | None, dict]:
    """(action, gain, notes) to store for a row read from a screenshot.

    A close or trim whose message and screen show no exit is a mark. One
    whose caption reports only a partial sale is a trim. A percentage under
    a field that is not a result is removed from an exit, and from any row
    when it is not about the position at all. The day's return is replaced
    by the position's total return when the screen shows that too. An open position's unrealized
    return stays on a mark, where it is read as the last gain shown.

    With the screen's text not known yet (`ocr_text` None) an exit the
    caption does not mention is left as read, and so is the figure, so a
    later pass can decide. The message being replied to is not evidence: it
    is usually the post that opened the position."""
    if not from_image:
        return action, gain, {}
    a = (action or "").strip().lower()
    notes: dict = {}
    out = action
    if a in ("close", "trim"):
        if caption_says_exit(caption):
            if a == "close" and caption_says_part(caption):
                out = "trim"
                notes = {"action_read": action, "exit_check": PART_NOTE}
        elif ocr_text is not None and not screen_shows_exit(screen_part(ocr_text)):
            out = MARK
            notes = {"action_read": action, "exit_check": MARK_NOTE}
    if gain is not None and ocr_text is not None:
        field = percent_field(ocr_text, gain)
        drop = NOT_A_RESULT if (out or "").lower() in ("close", "trim") else NOT_THE_POSITION
        if field in drop:
            notes.update(gain_read=gain, gain_check=GAIN_NOTES[field])
            # "Today's return" read from a screen that has the total beside it
            gain = total_return(ocr_text) if field == QUOTE else None
    return out, gain, notes


def checked_action(action: str | None, *, from_image: bool, caption: str | None,
                   ocr_text: str | None = None) -> str | None:
    """`checked` for the action alone."""
    return checked(action, from_image=from_image, caption=caption, ocr_text=ocr_text)[0]
