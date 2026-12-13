"""A sentence that says which way the market is moving, checked against the
index quotes the turn fetched (2026-12-01, audit run 15 A4).

2026-11-30, 18:22 UTC: a reply to a post about US strikes on Iran asked
"how does this affect fartcoin". The turn fetched the coin's quote and,
on the model's own call, Bitcoin's. The answer said "risk assets are
bleeding across the board" while the S&P 500 was up 0.8% and the
Nasdaq-100 1.4%. No index quote was in the turn, so nothing could have
told the model, or a check, otherwise.

Measured over the 1,035 logged answers since 09-01: 3 stated the market's
present direction with no index quote in the turn, and this one was
false (the other two: up 0.4% read as "grinding in circles", a flat open
read as "the tape is green"). The fix:

1. ask_router.with_market_quotes: a news question about a coin, fund or
   index fetches the S&P 500, Nasdaq-100 and VIX quotes beside its own.
2. `market_line`: code posts those quotes as one line above the answer,
   and the model is told the market's direction is that line's. Quotes in
   the turn alone did not do it: three harness runs on the fartcoin
   question with the quotes fetched (S&P +0.8%, Nasdaq-100 +1.7%) said
   "drag risk assets down", "risk-off flight across global markets".
3. `strip` here: a sentence stating the broad market's direction in the
   present tense is removed when the S&P 500 and the Nasdaq-100 both moved
   the other way by at least MIN_MOVE_PCT in the session the quotes are
   from. A conditional ("if the market stays risk-off") is no claim about
   now and stays. A sector or another market ("chip stocks", "the crypto
   market") is not the broad market and stays.
"""
from __future__ import annotations

import re

MIN_MOVE_PCT = 0.3
# the quotes that say where the broad market is: the indices and their funds
_INDEX = {"^GSPC": "spx", "SPY": "spx", "SPX": "spx", "^NDX": "ndx", "QQQ": "ndx", "NDX": "ndx"}
# a quote from an earlier session is not the market now
_STALE = {"last_trade"}

# the broad market, as the answers name it
_SUBJECT = (r"(?:(?:the\s+)?(?:broad(?:er)?\s+|overall\s+|wider\s+|whole\s+|entire\s+|us\s+|u\.s\.\s+)?"
            r"(?:stock\s+)?markets?|risk\s+assets|equities|stocks|indices|indexes|the\s+tape"
            r"|s&p(?:\s*500)?|spx|spy|nasdaq(?:[\s-]*100)?|ndx|qqq)")
# a word before the subject that names a part of the market or another one
_QUALIFIED_RE = re.compile(
    r"\b(?:crypto|coin|token|bond|credit|oil|energy|chip|semi\w*|tech|software|bank|small[\s-]*cap|"
    r"meme|growth|value|defensive|cyclical|ai|china|chinese|japan\w*|korea\w*|europe\w*|emerging|"
    r"housing|prediction|options?|futures|perps?|private|ipo|those|these|some|many|most|other|\w+'s)\s+$",
    re.I)
_DOWN = (r"(?:bleeding|red|down|dumping|tanking|selling\s+off|sliding|falling|crashing|dropping|slumping|"
         r"sinking|getting\s+(?:hit|hammered|crushed|smoked|wrecked)|under\s+pressure|in\s+the\s+red|"
         r"risk[\s-]*off|puking|lower)")
_UP = (r"(?:green|up|ripping|rallying|surging|pumping|climbing|rising|bid|higher|in\s+the\s+green|"
       r"risk[\s-]*on|melting\s+up|grinding\s+higher)")
# the subject, then a present-tense verb and the direction within a few words
_CLAIM_RE = re.compile(
    rf"\b(?P<subj>{_SUBJECT})\b\s+(?:(?:is|are|'s|'re|keep|keeps|still|now|all|both|just|been|"
    rf"currently|trading|across\s+the\s+board)\s+){{1,3}}(?:(?P<down>{_DOWN})|(?P<up>{_UP}))\b"
    # "a risk-off tape", "a green tape"
    rf"|\b(?:a|the)\s+(?:(?P<down2>risk[\s-]*off|red|bleeding)|(?P<up2>risk[\s-]*on|green|ripping))\s+"
    rf"(?:tape|market|session)\b",
    re.I)
# the mood as a happening: "risk-off flight across global markets"
_MOOD_RE = re.compile(
    r"\b(?:(?P<down>risk[\s-]*off)\s+(?:flight|selling|sell[\s-]*off|selloff|move|mode|tone|wave|shift"
    r"|rotation|session|tape|day|across)"
    r"|(?P<up>risk[\s-]*on)\s+(?:rally|move|mode|tone|wave|shift|rotation|session|tape|day|across))\b",
    re.I)
# the simple present: "risk assets fall", "stocks rally on the print"
_PRESENT_RE = re.compile(
    rf"\b(?P<subj>{_SUBJECT})\s+(?:(?:are|is|now|all|both)\s+)?"
    rf"(?:(?P<down>fall|falls|drop|drops|slide|slides|sink|sinks|tumble|tumbles|slump|slumps|bleed|bleeds"
    rf"|dump|dumps|tank|tanks|sell\s+off|sells\s+off|crater|craters)"
    rf"|(?P<up>rally|rallies|rip|rips|climb|climbs|rise|rises|surge|surges|pump|pumps|jump|jumps))\b",
    re.I)
# something acting on the market: "headlines drag risk assets down",
# "the print lifts stocks"
_ACTS_ON_RE = re.compile(
    rf"\b(?:(?P<down>drag|drags|dragging|knock|knocks|knocking|crush|crushes|crushing|hammer|hammers|hammering"
    # not "hit": a product "hits the market"
    rf"|pressure|pressures|pressuring|weigh(?:s|ing)?\s+on)"
    rf"|(?P<up>lift|lifts|lifting|boost|boosts|boosting|buoy|buoys|buoying)"
    rf"|(?P<either>push|pushes|pushing|send|sends|sending|drive|drives|driving|take|takes|taking))"
    rf"\s+(?:the\s+)?(?P<subj>{_SUBJECT})\b(?:\s+(?:(?P<low>down|lower)|(?P<high>up|higher)))?",
    re.I)
_CONDITIONAL_RE = re.compile(
    r"\b(?:if|unless|when(?:ever)?|until|once|before|after|should|would|could|might|may|will|gonna)\b", re.I)
# "a sharp market rally": the verb is a noun
_NOUN_PHRASE_RE = re.compile(r"\b(?:a|an)\s+(?:[\w-]+\s+){0,3}$", re.I)
# a condition or a habit attached to the claim: "stocks fall when yields spike"
_HABIT_RE = re.compile(r"\s*(?:\w+\s+){0,2}(?:when|whenever|if|unless|every\s+time|on\s+days)\b", re.I)
# a period inside a figure or an abbreviation ("7,404.20", "U.S.") ends no
# sentence: a cut there would leave half a number behind
_SENTENCE_RE = re.compile(r"(?:[^.!?\n]|\.(?=\w))+(?:[.!?]+|$)")
_MARKER_RE = re.compile(r"\s*(?:→|•|-(?=\s)|\*(?=\s))\s*")


# The line code posts above the answer, in the session's own terms. An
# index does not trade before the open or at a weekend: its move then is
# the last session's.
_WHEN = {"OPEN": "today", "AFTER-HOURS": "at today's close"}
_NAMES = (("^GSPC", "S&P 500"), ("^NDX", "Nasdaq-100"))


def market_line(result: dict) -> str:
    """'→ US stocks today: **S&P 500** +0.8%, **Nasdaq-100** +1.7%, **VIX**
    19.26 (-12.3%).' from the index quotes, or '' when they are missing."""
    if not isinstance(result, dict) or result.get("status") != "ok":
        return ""
    by = {str(q.get("symbol") or "").upper(): q for q in result.get("quotes") or []}
    parts = []
    for sym, name in _NAMES:
        q = by.get(sym) or {}
        if q.get("change_pct") is None or q.get("data_freshness") in _STALE:
            return ""
        parts.append(f"**{name}** {float(q['change_pct']):+.1f}%")
    vix = by.get("^VIX") or {}
    if vix.get("price") is not None:
        chg = vix.get("change_pct")
        if vix.get("data_freshness") == "live_outside_session":
            # the VIX is computed overnight: before the open its print is
            # this morning's, not the session the two index moves are from
            parts.append(f"**VIX** {float(vix['price']):.2f} now"
                         + (f" ({float(chg):+.1f}% from its last close)" if chg is not None else ""))
        else:
            parts.append(f"**VIX** {float(vix['price']):.2f}"
                         + (f" ({float(chg):+.1f}%)" if chg is not None else ""))
    when = _WHEN.get(str(result.get("session") or ""), "in the last session")
    return f"→ US stocks {when}: " + ", ".join(parts) + "."


def outline(line: str) -> str:
    """The block the model reads last on a news turn with the market line."""
    return ("[THE MARKET, built by the system from the index quotes. The system posts this line above "
            f"your reply, exactly as written:\n{line}\nDo not write it or restate its figures. The "
            "market's direction is that line's: describe no move of stocks, risk assets or the market "
            "that it does not show. What the news may do next is yours to judge, said as a judgment.]")


def record(moves: dict, result: dict) -> None:
    """Add the index moves a price payload carries to `moves`
    ({"spx": pct, "ndx": pct})."""
    if not isinstance(result, dict) or result.get("status") != "ok":
        return
    for q in result.get("quotes") or []:
        key = _INDEX.get(str(q.get("symbol") or "").upper())
        chg = q.get("change_pct")
        if key and chg is not None and q.get("data_freshness") not in _STALE and key not in moves:
            try:
                moves[key] = float(chg)
            except (TypeError, ValueError):
                pass


def direction(moves: dict) -> int:
    """+1 when both indices are up by MIN_MOVE_PCT or more, -1 when both are
    down by that much, 0 otherwise (one of them missing, flat or split)."""
    spx, ndx = moves.get("spx"), moves.get("ndx")
    if spx is None or ndx is None:
        return 0
    if spx >= MIN_MOVE_PCT and ndx >= MIN_MOVE_PCT:
        return 1
    if spx <= -MIN_MOVE_PCT and ndx <= -MIN_MOVE_PCT:
        return -1
    return 0


def _claims(sentence: str) -> int:
    """The direction a sentence states for the broad market now: -1, +1, or
    0 for none (or a conditional, or a sector)."""
    for rx in (_CLAIM_RE, _PRESENT_RE, _ACTS_ON_RE, _MOOD_RE):
        for m in rx.finditer(sentence):
            if _CONDITIONAL_RE.search(sentence[:m.start()]) or _HABIT_RE.match(sentence[m.end():]):
                continue
            subj = m.groupdict().get("subj")
            if subj and _QUALIFIED_RE.search(sentence[:m.start("subj")]):
                continue
            if rx is _PRESENT_RE and _NOUN_PHRASE_RE.search(sentence[:m.start("subj")]):
                continue
            g = m.groupdict()
            if g.get("down") or g.get("down2") or (g.get("either") and g.get("low")):
                return -1
            if g.get("up") or g.get("up2") or (g.get("either") and g.get("high")):
                return 1
    return 0


def strip(answer: str, moves: dict) -> tuple[str, list[str]]:
    """(the answer without the sentences the index quotes contradict, those
    sentences). Unchanged when the quotes give no clear direction."""
    way = direction(moves)
    if not answer or not way:
        return answer, []
    cut: list[str] = []
    out_lines = []
    for line in answer.split("\n"):
        parts = _SENTENCE_RE.findall(line)
        drop = [s for s in parts if s.strip() and _claims(s) == -way]
        if not drop:
            out_lines.append(line)
            continue
        cut.extend(s.strip() for s in drop)
        new = "".join(s for s in parts if s not in drop).strip()
        if new.strip("→-•* "):
            # an arrow keeps its marker when its first sentence goes
            lead = _MARKER_RE.match(line)
            out_lines.append(new if not lead or new.startswith(lead.group(0).strip())
                             else lead.group(0) + new)
        # a line that was only those sentences goes
    if not cut:
        return answer, []
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()
    return text, cut
