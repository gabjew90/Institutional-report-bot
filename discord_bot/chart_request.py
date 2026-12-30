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
    r"turn|convert|put|throw|redo|update|add|see|(?:(?:can|could|may)\s+(?:i|we)|like\s+to|let'?s|gotta)\s+(?:pls\s+|please\s+)?have)\b[^.?!\n]{0,60}?\b" + _NOUN + r"\b", re.I)
_FORM_RE = re.compile(r"^\s*(?-i:\$[A-Za-z]{1,5}|[A-Z]{2,5})\b[^.?!\n]{0,40}\bwith\s+candle\w*\s*[.!?]*\s*$|"
                      r"\bwith\s+an?\s+(?:\w+\s+)?" + _NOUN + r"\s*[.!?]*\s*$|\b(?:on|in|into|as|to)\s+(?:an?|the|one|chart|graph)?\s*(?:\w+\s+)?" + _NOUN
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


# "don't give me a chart, just tell me", "no more charts"
_NOT_RE = re.compile(
    r"\b(?<!why )(?:do\s?n'?o?t|do\s+not|never|stop|quit)\s+(?:need|want|have|see|give|gimme|send|sending|make|making|show|draw|"
    r"drawing|do|post|posting|drop|get|with|bother\s+with)\s+(?:(?:me|us|any|more|an?|the|another|your|that|this|these|"
    r"those|damn|stupid|\w+ing)\s+){0,4}" + _NOUN + r"\b"
    r"|\b(?:do\s?n'?o?t|do\s+not|stop)\s+(?:chart|graph|plot)(?:ing)?\b"
    r"|\bno\s+(?:more\s+|need\s+(?:for|to)\s+)?(?:an?\s+|the\s+)?(?:chart|graph|plot)s?\b"
    r"|\b(?:off|broke|top(?:ping|ped|s)?)\s+the\s+charts\b"
    r"|\bwithout\s+(?:an?\s+|the\s+|any\s+)?" + _NOUN + r"\b", re.I)


def wanted(own: str) -> bool:
    """The asker asks for a chart to be drawn."""
    text = re.sub(r"https?://\S+|<[@#:a]\S*?>", " ", own or "").replace("\u2019", "'").strip()
    # the last paragraph or two are the ask; a pasted article is not
    text = text[-500:]
    if not text or re.match(r"^\s*fc\s", text, re.I):
        return False
    text = _NOT_RE.sub(" ", text)                # what is refused is no request, the rest may be one
    hit = (_VERB_RE.search(text) or _ASK_NOUN_RE.search(text) or _FORM_RE.search(text) or _BARE_RE.search(text)
           or _OF_RE.search(text))
    if not hit:
        return False
    return not _READ_RE.search(text) or bool(_CLEAR_RE.search(text) and not re.search(
        r"\b(?:analy[sz]e|rate|explain|interpret|read)\b", text, re.I))


# "how many times has abe said show me the chart": the chart is in the words
# being counted
_COUNT_FIRST_RE = re.compile(r"^\W*(?:(?:ok|okay|now|so|and|hey|yo|bro|omni\w*)\W+)*how\s+(?:many|often|much)\b", re.I)
_THEN_CHART_RE = re.compile(r"(?:[.,!?;]\s*(?:and\s+|then\s+|now\s+)*|\band\s+(?:then\s+)?)(?:chart|graph|plot|show|make|give|draw|put)\b",
                            re.I)


def over_text(own: str) -> bool:
    """A chart is asked for of a count or a record the bot would otherwise
    answer in lines of text with no model call."""
    text = re.sub(r"https?://\S+|<[@#:a]\S*?>", " ", own or "").strip()
    return wanted(own) and not (_COUNT_FIRST_RE.search(text) and not _FORM_RE.search(text)
                                and not _THEN_CHART_RE.search(text))


_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
          r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_FORM = (r"(?:linear|log(?:arithmic)?(?:\s+scale)?|trend\s?line|bars?|pie|scatter|candles\w*|line\s+(?:chart|graph)|"
         r"per\s+capita|percent(?:age)?s?)")
# a range of dates, a bar size or a form
_DETAIL = (
    r"(?:\b" + _MONTH + r"\s*(?:to|thru|through|until|till|-)\s*(?:" + _MONTH + r"|now|today)\b"
    r"|\b(?:from|since)\s+(?:" + _MONTH + r"|20\d\d|last|the\s+start|inception|the\s+beginning)\b"
    r"|\b(?:all\s+of|for|in|the\s+(?:whole|entire|full))\s+(?:the\s+)?(?:(?:whole|full|entire)\s+)?(?:20\d\d|year)\b(?!\s+of\b)"
    r"|\b(?:in|to|until|through|on)\s+(?:" + _MONTH + r"|20\d\d)\b"
    r"|\b(?:last|past)\s+(?:\d+|few|two|three|six|twelve)?\s*(?:days?|weeks?|months?|years?|quarters?)\b"
    r"|\b(?:ytd|year\s+to\s+date|all[\s-]time|by\s+(?:day|week|month|year|hour|member|person|user|channel|ticker)|"
    r"daily|weekly|monthly|yearly)\b)")
_WHAT = r"(?:" + _DETAIL + r"|\b" + _FORM + r"\b)"
_IT = r"(?:it|this|that|these|those|them)(?:\s+(?:one|chart|graph))?"
_FILLER = r"^\W*(?:(?:ok|okay|now|and|but|also|then|please|pls|plz|bro|yo|lol|nice|cool|good|great|hey|omni\w*)\W+)*"
_ASK = r"(?:(?:can|could|will|would)\s+(?:you|u|we)\s+)?(?:please\s+)?"
_NAME = r"(?:the\s+)?(?:s\s?&\s?p(?:\s*500)?|spx|spy|qqq|nasdaq|dow|russell|vix|bitcoin|btc|gold|oil)\b"
_NOBODY = r"(?!(?:it|that|this|me|you|u|him|her|them|us|no|we|i|now|then)\b)"
_CHANGE_RE = re.compile("|".join((
    # "do it from January to December", "make that weekly", "I want it by week"
    _FILLER + r"(?:" + _ASK + r"(?:do|redo|make|show|give|gimme|get|run|turn|switch|change|start|extend|put|keep|pull|use|try)"
              r"(?:\s+(?:me|us))?|(?:i|we)\s+(?:want|need)|can\s+i\s+(?:get|have|see)|(?:let|lem)\s?me\s+see)\s+"
            + _IT + r"\b.{0,60}?" + _WHAT,
    # "start in january", "extend to 2024", "zoom in on October"
    _FILLER + _ASK + r"(?:start|extend|expand|go\s+back|zoom(?:\s+(?:in|out))?|switch|cut)\s+(?=(?:in|at|from|to|on|back|until)\b)"
            r".{0,30}?" + _DETAIL,
    # "do it for BK", "same thing but last year", "now do BK's"
    _FILLER + _ASK + r"do\s+(?:" + _IT + r"|one|the\s+same(?:\s+(?:thing|one))?)\s+(?:again\s+)?"
              r"(?:for\s+(?:the\s+(?:word|last|past|whole|full|same)\b|(?!the\b|me\b|us\b|fun\b)\w)|(?:with|by|from|but|over|without|vs)\b)",
    r"^\W*(?:\w+\W+){0,3}?same\s+(?:(?:thing|one)\s+)?(?:but|for|with|by|in)\b",
    r"\bnow\s+do\s+(?:\w+'s\b|the\s+word\b|" + _NAME + r")",
    r"\b(?:redo|re-?run)\s+(?:" + _IT + r"|with|for|from|by|in)\b",
    r"\b(?:compare|correlate|overlay|normali[sz]e|sort)\s+(?:" + _IT + r"|with|against|by)\b",
    # "add the S&P", "remove the trend line"
    _FILLER + _ASK + r"(?:add|include|overlay)\s+(?:" + _NAME + r"|(?:an?\s+|the\s+)?" + _FORM + r"\b)",
    _FILLER + _ASK + r"(?:remove|exclude|drop|take\s+out)\s+(?:the\s+)?(?:" + _FORM + "|" + _MONTH + r"|bots?|labels?|legend|title)\b",
    # "vs nvda", "against the Nasdaq", "without the bots"
    _FILLER + r"(?:vs\.?|versus)\s+" + _NOBODY + r"(?:the\s+)?[\w$&^.]+(?:\s+\d+)?\W*$",
    _FILLER + r"(?:against|with|for)\s+" + _NAME + r"\W*$",
    _FILLER + r"without\s+(?!a\s+doubt)(?:the\s+)?\w+\W*$",
    # "what about bigger", "what about the word lunch"
    _FILLER + r"(?:what|how)\s+about\s+" + r"(?:the\s+word\s+\w+|" + _NAME + r"|(?:(?:in|since|for)\s+)?(?:20\d\d|" + _MONTH + r"))\W*$",
)), re.I)
_ADD_TICKER_RE = re.compile(r"^\W*(?:\w+\W+){0,3}?(?:[Aa]dd|[Vv]s\.?|[Ww]ith|[Aa]gainst)\s+\$?([A-Z]{1,5})\b")
# "for all of 2026", "last year only", "as a pie": the detail and little else
_PIECE_RE = re.compile(
    _FILLER + r"(?:(?:just|only|instead|for|from|since|as|by|in|over|with|all|the|an?|of)\s+){0,4}(?:" + _DETAIL
    + r"|(?<=as\s)" + _FORM + r"|(?<=as\sa\s)" + _FORM + r"|(?<=in\s)" + _FORM + r"|(?<=with\sa\s)" + _FORM
    + r"|log\s+scale|linear|trend\s?line)"
    + r"(?:\W+(?:(?:and|by)\s+)?(?:only|instead|please|pls|plz|version|" + _DETAIL + "|" + _MONTH + r"|20\d\d)){0,3}\W*$", re.I)


def changes(own: str) -> bool:
    """A reply under a chart that plainly orders a change to it: another
    range, another form, a series more. Only the plain ones, since a yes
    makes the turn draw. Every other reply under a chart is still given the
    chart's data and the tool, and the model decides."""
    text = re.sub(r"\s+", " ", (own or "").replace("\u2019", "'")).strip()
    if not text or len(text) > 300:
        return False
    kept = _NOT_RE.sub(" ", text)
    if kept != text:                             # "don't do the chart by month, do it by week"
        rest = re.split(r"[,.;!?]\s*|\bbut\b|\b(?=(?:do|make|show|give|put)\s+(?:it|that|this|me)\b)", kept, maxsplit=1)[-1].strip()
        return bool(rest) and changes(rest)
    if wanted(text) or _PIECE_RE.search(text):
        return True
    if len(text.split()) > 20:
        return False
    if _CHANGE_RE.search(text):
        return True
    m = _ADD_TICKER_RE.search(text)
    if not m or len(text.split()) > 6:
        return False
    from discord_bot import listed_symbols
    return bool(listed_symbols.is_listed(m.group(1)))


_POINTS_RE = re.compile(r"\b(?:it|this|that|same|again|instead|now|those|these|them)\b", re.I)


def points_back(own: str) -> bool:
    """A chart request that leaves its subject to the conversation ("make
    this same chart but for 2026", "chart it linear")."""
    return bool(_POINTS_RE.search(own or ""))
