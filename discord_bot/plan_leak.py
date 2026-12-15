"""The model's working notes posted as the answer.

2026-12-15: a member replied to the PPI alert with a gif and the bot posted

    Dial 0 (straight, no unprovoked heat). The user posted a Gordon Ramsay
    gif ("Bully") in response to the hot PPI print rundown.
    Answer plainly and accurately from the PPI print data.
    - Core PPI +0.4% m/m vs +0.2% expected, 4.9% y/y
    ...
    Keep it direct, concise, and dense. No fluff.→ **Core PPI** rose ...

Everything before the arrow is the model's notes to itself: the turn's tone
directive read back, the asker called "the user", and orders it gives
itself. The model wrote them as ordinary answer text, so the SDK's thought
filter did not remove them and no check looked for them. It is one answer
in the 2,446 logged since 05-20. The two marks below are in that answer and
in no other.

`cut` removes the notes and keeps the answer. It rewrites nothing.
"""
from __future__ import annotations

import re

# The turn's tone directive read back ("Dial 0 (straight, ...)").
_DIAL_RE = re.compile(r"(?im)^\W*dial\s*[0-3]\b")
# The asker in the third person. An answer speaks to a member. Only a note
# about the task calls them "the user".
_ASKER_RE = re.compile(
    r"\bthe\s+(?:user|asker)(?:'s)?\s+(?:posted|asked|asks|is\s+asking|wants|wanted|said|sent|replied"
    r"|shared|wrote|typed|message|question|request|gif|link)\b", re.I)
# An order the writer gives itself. Not a mark by itself: it only says how
# far the notes run once a mark is found.
_ORDER_RE = re.compile(
    r"(?im)^\W*(?:answer|respond|reply|write|keep\s+it|keep\s+the|be|stay|lead\s+with|no)\b[^\n]{0,120}"
    r"\b(?:plainly|accurately|direct(?:ly)?|concise(?:ly)?|dense|fluff|straight|brief)\b")
# Where an answer starts: an arrow at the head of a line, or one joined to
# the end of a sentence with nothing between (two parts of one response).
_START_RE = re.compile(r"(?m)^[ \t]*→|(?<=[.!?:])→")
MIN_WORDS = 3


def marked(text: str) -> bool:
    return bool(_DIAL_RE.search(text or "") or _ASKER_RE.search(text or ""))


def _notes(text: str) -> bool:
    return marked(text) or bool(_ORDER_RE.search(text))


def cut(answer: str) -> tuple[str, int]:
    """(the answer without the model's working notes, characters removed).
    An answer with no mark comes back as it is. The notes start on the
    line of the first mark, so lines above it (lines code posted) stay.
    They end at the first arrow with no note after it, or, in an answer
    with no arrows, on the line of the last note. Notes with nothing
    before or after them leave ''."""
    text = answer or ""
    if not marked(text):
        return text, 0
    first = min(m.start() for rx in (_DIAL_RE, _ASKER_RE) for m in rx.finditer(text))
    start = text.rfind("\n", 0, first) + 1
    head = text[:start].strip()
    for m in _START_RE.finditer(text):
        if m.start() > first and not _notes(text[m.start():]):
            kept = "\n\n".join(p for p in (head, text[m.start():].strip()) if p)
            return kept, len(text) - len(kept)
    lines = text[start:].split("\n")
    last = max(i for i, ln in enumerate(lines) if _notes(ln))
    tail = "\n".join(lines[last + 1:]).strip()
    if len(tail.split()) < MIN_WORDS:
        tail = ""
    kept = "\n\n".join(p for p in (head, tail) if p)
    return kept, len(text) - len(kept)
