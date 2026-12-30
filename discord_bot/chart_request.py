"""Does the asker want a chart, and are they changing one they were shown?

2026-12-30. The only chart wording the bot knew was "chart it/the/this/me",
so "show me chart", "chart MU" and "put that on a graph" were routed as stock
views or room questions, whose tool lists had no price history. On 2026-12-29
one such turn drew S&P 500 closes from the model's memory (July 6,910 against
7,490). Both questions here read the asker's own words, never the message they
reply to or quote.
"""
from __future__ import annotations

import re

_NOUN = (r"(?:charts?|graphs?|plots?|visual(?:i[sz]ation)?s?|candle(?:s|sticks?)?|scatter\s?plots?|"
         r"histograms?|heat\s?maps?|bar\s?graphs?|infographics?)")
_LEAD = (r"(?:^|[.!?,;:\n]\s*|\b(?:please|pls|plz|now|then|and|also|but|you|u|just|ok|okay|yo|bro|to|let'?s|"
         r"omni\w*|can|gonna|instead|maybe|try|or|some(?:one|body))\s+)")
# "chart MU", "graph the racism leaderboard", "can you plot this"
_VERB_RE = re.compile(
    _LEAD + r"(?:chart|graph|plot|visuali[sz]e)\b(?=\s*[.!?]*\s*$|\s+(?!(?:is|are|was|were|looks?|looking|says?|"
    r"shows?|showing|has|had|patterns?|reading|analysis|guy|guys|wise|or|of|on|from|in|for|with|please\s+\w+\s+me|"
    r"moon|crimes?|tech\w*|app|bot|room|channel|twist|holes?|armou?r|will|did|does|time)\b))", re.I)
# "give me a chart", "show me the same graph", "make that a bar chart"
_ASK_NOUN_RE = re.compile(
    r"\b(?:give|gimme|show|make|draw|create|build|generate|produce|render|do|send|post|get|drop|need|want|run|"
    r"turn|convert|put|throw|redo|update|add|see|with|have)\b[^.?!\n]{0,60}?\b" + _NOUN + r"\b", re.I)
_FORM_RE = re.compile(r"\b(?:on|in|into|as|to)\s+(?:an?|the|one|chart|graph)?\s*(?:\w+\s+)?" + _NOUN
                      + r"(?:\s+form(?:at)?)?\s*[.!?]*\s*$", re.I)
# "MU chart", "$NVDA 1 year chart?", "graph of slurs by month"
_BARE_RE = re.compile(r"^\s*(?:\$[A-Za-z]{1,5}|\^?[A-Z]{1,5})(?:\s+(?:vs\.?|and|\d+|one|six|daily|weekly|monthly|day|"
                      r"week|month|year|yr|y|m|d|ytd|YTD|\$?[A-Z]{1,5})){0,4}\s+(?:[Cc]hart|[Gg]raph|[Cc]andles)"
                      r"\s*(?:please|pls|plz)?\s*[.!?]*\s*$")
_OF_RE = re.compile(r"^\s*(?:an?\s+|the\s+)?(?:\w+\s+)?" + _NOUN + r"\s+(?:of|for|comparing|showing)\b"
                    r"|\bwhere(?:'?s|\s+is)\s+(?:the|my|our)\s+(?:chart|graph)\b", re.I)
# an existing chart is being read, not asked for
_READ_RE = re.compile(
    r"\b(?:about|based\s+on|on|at|from|of|in|analy[sz]e|analysis|read|reading|rate|explain|interpret|see|think|like|"
    r"according\s+to|with)\s+(?:this|that|these|those|the|my|his|her|their|your|attached|above)\s+"
    r"(?:\w+[\s-]+){0,3}" + _NOUN + r"\b"
    r"|\b(?:analy[sz]e|read|rate|explain|interpret)\b[^.?!\n]{0,30}\b" + _NOUN + r"\b"
    r"|\b" + _NOUN + r"\s+(?:looks?|looking|says?|is|are|was|shows?|showing|reading|patterns?|analysis)\b"
    r"|\bhow\s+(?:this|that|the|my)\s+(?:\w+\s+)?" + _NOUN + r"\b"
    r"|\bplot\s+(?:in|of|to|twist|hole|armou?r)\b"
    r"|\b(?:charts?\s+moon|heat\s?map\s+(?:guy|app))\b"
    r"|\b(?:how|where)\s+(?:do|can|did|to|would)\s+(?:i|you|u|we|they|one)?\s*(?:chart|graph|plot|draw|see|get)\b"
    r"|\b(?:want|need|going|trying|like)\s+to\s+see\s+(?:how|what|if|where)\b", re.I)
# asked for outright, whatever else the message says about a chart
_CLEAR_RE = re.compile(
    r"\b(?:same|new|another|updated)\s+(?:\w+\s+)?" + _NOUN + r"\b"
    r"|\b(?:give|gimme|show|make|draw|create|generate|render|send|drop)\s+(?:me\s+|us\s+)?(?:an?\s+|the\s+|some\s+)?"
    r"(?:\w+\s+){0,2}" + _NOUN + r"\b"
    r"|\b(?:need|want|get)\s+an?\s+(?:\w+\s+){0,2}" + _NOUN + r"\b", re.I)


def wanted(own: str) -> bool:
    """The asker asks for a chart to be drawn."""
    text = re.sub(r"https?://\S+|<[@#:a]\S*?>", " ", own or "").replace("\u2019", "'").strip()
    # the last paragraph or two are the ask; a pasted article is not
    text = text[-500:]
    if not text or re.match(r"^\s*fc\s", text, re.I):
        return False
    hit = (_VERB_RE.search(text) or _ASK_NOUN_RE.search(text) or _FORM_RE.search(text) or _BARE_RE.search(text)
           or _OF_RE.search(text))
    if not hit:
        return False
    return not _READ_RE.search(text) or bool(_CLEAR_RE.search(text) and not re.search(
        r"\b(?:analy[sz]e|rate|explain|interpret|read)\b", text, re.I))


_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_CHANGE_RE = re.compile(
    # its range
    r"\b" + _MONTH + r"\s*(?:to|thru|through|until|till|-)\s*(?:" + _MONTH + r"|now|today)\b"
    r"|\b(?:from|since)\s+(?:" + _MONTH + r"|20\d\d|last|the\s+start|inception|the\s+beginning)\b"
    r"|\b(?:all\s+of|for|in|the\s+(?:whole|entire|full))\s+(?:the\s+)?(?:20\d\d|year)\b"
    r"|\b(?:last|past)\s+(?:\d+|few|two|three|six|twelve)?\s*(?:days?|weeks?|months?|years?|quarters?)\b"
    r"|\b(?:ytd|year\s+to\s+date|all[\s-]time|by\s+(?:day|week|month|year|hour)|(?:daily|weekly|monthly|yearly))\b"
    # its form
    r"|\b(?:linear|log(?:arithmic)?|trend\s?line|bars?|pie|scatter|candles\w*|line\s+(?:chart|graph)|overlay|"
    r"zoom|sort|normali[sz]e|per\s+capita|percent(?:age)?s?)\b"
    # its data
    r"|\b(?:correlate|compare|add|include|exclude|remove|without|only|instead|versus|vs\.?|redo|re-?run|"
    r"now\s+(?:do|show|with|for|use)|do\s+(?:it|that|this|the\s+same|one)|same\s+(?:thing|one|but)|"
    r"(?:what|how)\s+about)\b", re.I)
_NOT_CHANGE_RE = re.compile(
    r"\b(?:only\s+(?:fair|you|makes?)|remove\s+(?:me|him|her|them|yourself|this\s+bot)|"
    r"without\s+a\s+doubt|in\s+the\s+bars?)\b", re.I)


def changes(own: str) -> bool:
    """A reply under a chart that asks for the chart to be changed: another
    range, another form, a series more. "Wow we're getting less racist in
    here?" is a remark about it."""
    text = (own or "").strip()
    if not text or len(text) > 300:
        return False
    return wanted(text) or bool(_CHANGE_RE.search(text) and not _NOT_CHANGE_RE.search(text))


_POINTS_RE = re.compile(r"\b(?:it|this|that|same|again|instead|now|those|these|them)\b", re.I)


def points_back(own: str) -> bool:
    """A chart request that leaves its subject to the conversation ("make
    this same chart but for 2026", "chart it linear")."""
    return bool(_POINTS_RE.search(own or ""))
