"""The evidence footer on a rank answer (owner, 2026-09-26: "whenever
people ask their ranks it should come with the evidence").

`lookup_user_profile` returns each rank with the record behind it
(db.lookup_user_ranks: `racism_evidence`, `trader_evidence`). The model is
free to phrase the answer, but the record is rendered here in code and
appended after it, so a rank never ships without its counts regardless
of what the model chose to mention. The lines are built from the tool
payloads the answer was written from, never from the answer text.

The block needs a rank or a count to be the record of (owner, 2026-12-31).
The model also looks a member up to write a joke about them, and until
that date the lookup alone brought the block: of the eight posts that
carried one, three were jokes with the member's slur tally and two of
their messages under the punchline. `wanted` is the test.
"""
from __future__ import annotations

import re

_RACISM_WORDS = re.compile(r"\b(racis\w*|slur\w*|racial|race|n-word)\b", re.I)
_TRADER_WORDS = re.compile(r"\b(trader?s?|trading|trade[sd]?|win\w*|loss\w*|ledger)\b", re.I)

# A lookup by member name runs for any reason, so its record waits for the
# words. The answer gives someone a place: "#2", "ranked", "number four",
# "3rd place", "dead last". "In the first place" and "rule number one" do not.
_WORD_N = r"(?:one|two|three|four|five|six|seven|eight|nine|ten)"
_NTH = r"(?:second|third|fourth|fifth|\d{1,2}(?:nd|rd|th|st))"
_RANK_RE = re.compile(
    r"#\s?\d{1,3}\b(?!\s+(?:reason|rule|way|cause|thing|source))|\b(?:un)?rank(?:s|ed|ings?)?\b|\bleader\s?board\b|\btop\s+spot\b|\bdead\s+last\b"
    rf"|(?<!enemy )(?<!rule )\b(?:number|no\.)\s+(?:\d{{1,2}}|{_WORD_N})\b(?!\s+rule)"
    rf"|\btop\s+(?:\d{{1,2}}|{_WORD_N})\b(?=\s*(?:[.,;!?]|$|in\b|on\b|racist|trader))"
    rf"|\b{_NTH}\s+(?:place|spot)\b|(?<!the )\bfirst\s+(?:place|spot)\b"
    r"|(?:'re|'s|\bis|\bsits?|\bsitting|\bin)\s+(?:second|third|fourth|fifth)(?=\s*(?:[.,;!]|$)|\s+(?:on|behind)\b)",
    re.I)
# The answer counts what the record counts: "12 racial slurs", "one win",
# "9W/6L", "3 expired", "a 75% win rate", "averaging +83%".
_COUNT_RE = re.compile(
    rf"\b(?:\d[\d,]*|zero|no(?!\s+(?:win|loss|slur)\b)|{_WORD_N})\s+(?:(?:racial|recorded|documented|logged|confirmed|winning|losing|closed"
    r"|straight|opened\s+and)\s+)?(?:race-edged|slurs?|n-words?|n-bombs?|wins?|loss(?:es)?|expired|ghosted)\b"
    r"|\b\d+\s?W\s?[/-]\s?\d+\s?L\b"
    r"|\d%?\s+win\s?rate|\bwin\s?rate[^.\n]{0,20}\d|\b(?:averag\w*|avg)[^.\n]{0,20}\d%", re.I)
# The asker wants a member's rank or record, whatever the answer made of it.
_ASKED_RE = re.compile(
    r"\b(?:my|his|her|their|your|[\w@]+'s)\s+(?:\w+\s+)?rank(?:ings?|s)?\b|\bwhat\s+rank\b|\brank\s+(?:me|him|her)\b"
    r"|\bwhere\s+(?:do|does|am|is|did)\s+\S+\s+(?:rank|stand|fall)\b|\b(?:am\s+i|is\s+\S+)\s+ranked\b"
    r"|\bleader\s?board\b|\b(?:how|more)\s+racist\b|\b(?:am\s+i|is\s+(?:he|she|@\S+))\s+(?:\w+\s+){0,3}(?:racist|trader)\b"
    r"|\bhow\s+good\s+of\s+a\s+trader\b|\bhow\s+many\s+(?:racial\s+)?slurs\b|\bam\s+i\s+in\s+slurs\b"
    r"|\bwin\s?rate\b|\bw\s?/\s?l\b|\b(?:average|avg)\s+(?:%\s+)?(?:win|gain|loss|profit)"
    r"|\b(?:my|his|her|their|[\w@]+'s)\s+(?:trad(?:e|ing)\s+)?record\b(?!\s+(?:high|low|close|earnings|revenue))",
    re.I)
_PLACE_OF_RE = re.compile(r"\b\d{1,3}(?:st|nd|rd|th)?\s*(?:/|(?:out\s+)?of)\s*(\d{1,3})\b", re.I)
# A tag reaches here as "@Name (username)": one token for the patterns above.
_MENTION_RE = re.compile(r"@[^@()\n]{1,40}\([\w.]+\)")
# "500k" and "5.6x" measure something else.
_NUMBER_RE = re.compile(r"(?<![$\w.,])(\d[\d,]*(?:\.\d+)?)(?![\d.,]*[a-z])(\s?%)?", re.I)

MAX_LINES = 12
_QUOTE_CAP = 90


def _name(u: dict) -> str:
    return u.get("display_name") or u.get("username") or "?"


def _racism_line(u: dict, rank, total) -> str:
    ev = u.get("racism_evidence") or {}
    n = ev.get("messages")
    edged = ev.get("race_edged", 0)
    days = ev.get("window_days", 30)
    if rank:
        head = f"racism #{rank}/{total}"
    else:
        head = "racism unranked"
    body = f"{edged} race-edged message{'s' if edged != 1 else ''}"
    if n:
        body += f" of {n:,} in {days}d"
        if ev.get("per_100") is not None and edged:
            body += f" ({ev['per_100']} per 100)"
    else:
        body += f" in {days}d"
    slurs = ev.get("racial_slurs") or 0
    if slurs:
        body += f", {slurs} racial slur{'s' if slurs != 1 else ''}"
    tail = ""
    if "prior_rank" in ev and (ev.get("prior_coverage") or 0) >= 0.95:
        pr = ev.get("prior_rank")
        tail = (f" · {days}d before: #{pr}/{ev.get('prior_rank_total')}"
                if pr else f" · {days}d before: unranked")
    cov = ev.get("coverage")
    if cov is not None and cov < 0.95:
        tail += f" · tagging {round(cov * 100)}% done"
    return f"{head}: {body}{tail}"


def _trader_line(u: dict, rank, total) -> str:
    ev = u.get("trader_evidence") or {}
    head = f"trader #{rank}/{total}" if rank else "trader unranked"
    body = (f"{ev.get('wins', 0)}W/{ev.get('losses', 0)}L documented in "
            f"{ev.get('window_days', 21)}d, {ev.get('receipt_points', 0)} win pts")
    if ev.get("ghosted"):
        body += f", {ev['ghosted']} opened and expired with no exit posted"
    if ev.get("avg_gain_pct_on_closes") is not None:
        body += f", avg {ev['avg_gain_pct_on_closes']:+d}% a completed trade"
        of, n = ev.get("avg_covers_trades"), (ev.get("wins") or 0) + (ev.get("losses") or 0)
        body += f" (over {of} of {n})" if of is not None and of < n else ""
    return f"{head}: {body}"


def _quotes(u: dict, n: int = 2) -> list[str]:
    out = []
    for ex in ((u.get("racism_evidence") or {}).get("examples") or [])[:n]:
        text = ex.get("text") or ""
        if len(text) > _QUOTE_CAP:
            text = text[:_QUOTE_CAP].rstrip() + "…"
        out.append(f'  "{text}" ({ex.get("date", "")[5:]})')
    return out


def _states_a_figure(text: str, payloads: list[dict]) -> bool:
    """One of the record's own numbers with no noun beside it ("still 349"),
    or a place out of the record's own total ("14th of 61", "14/61").
    Three digits or a decimal, since any joke can hold a 3, and a percentage
    only against the record's percentages: a stock's 147% is not 147 messages."""
    counts, rates = set(), set()
    for p in payloads:
        for u in p.get("users") or []:
            race, trades = u.get("racism_evidence") or {}, u.get("trader_evidence") or {}
            counts |= {race.get(k) for k in ("race_edged", "racial_slurs", "messages", "prior_race_edged")}
            rates |= {race.get("per_100"), trades.get("avg_gain_pct_on_closes")}
    totals = {str(u[k]) for p in payloads for u in p.get("users") or []
              for k in ("trader_rank_total", "racism_rank_total") if u.get(k)}
    if any(m.group(1) in totals for m in _PLACE_OF_RE.finditer(text)):
        return True
    counts = {float(v) for v in counts if v is not None and v >= 100}
    rates = {float(abs(v)) for v in rates if v is not None and (abs(v) >= 100 or v != int(v))}
    for m in _NUMBER_RE.finditer(text):
        n = float(m.group(1).replace(",", ""))
        if n in rates or (n in counts and not m.group(2)):
            return True
    return False


def wanted(answer: str, payloads: list[dict] | None, asked: str = "") -> bool:
    """Whether the record belongs under the answer. A ranking runs only when
    the conversation asked for one (`room_rank.gate`), so its record always
    does. One member's lookup is often material for a joke: it does when the
    answer states a rank or a count, or the asker's own words wanted one."""
    if not payloads:
        return False
    if any(p.get("mode") in ("top_n", "rank_position") for p in payloads):
        return True
    text = (answer or "").replace("*", "").replace("\u2019", "'")
    return bool(_RANK_RE.search(text) or _COUNT_RE.search(text) or _states_a_figure(text, payloads)
                or _ASKED_RE.search(_MENTION_RE.sub("@member", asked or "")))


def footer(answer: str, payloads: list[dict] | None, asked: str = "") -> str:
    """Render the evidence block for every ranked user the answer's tool
    calls returned. Empty string when there is nothing to show, or no rank
    or count to show it for (`wanted`)."""
    if not payloads or not wanted(answer, payloads, asked):
        return ""
    wants_racism = bool(_RACISM_WORDS.search(answer or ""))
    wants_trader = bool(_TRADER_WORDS.search(answer or ""))
    if not wants_racism and not wants_trader:
        wants_racism = wants_trader = True
    lines: list[str] = []
    seen: set = set()
    for p in payloads:
        mode = p.get("mode")
        for u in p.get("users") or []:
            if mode == "single_user":
                key = ("single", u.get("user_id"))
                if key in seen:
                    continue
                seen.add(key)
                bits = []
                if wants_trader and u.get("trader_evidence") is not None:
                    bits.append(_trader_line(u, u.get("trader_rank"),
                                             u.get("trader_rank_total")))
                if wants_racism and u.get("racism_evidence") is not None:
                    bits.append(_racism_line(u, u.get("racism_rank"),
                                             u.get("racism_rank_total")))
                if bits:
                    lines.append(f"{_name(u)} · " + " · ".join(bits))
                    if wants_racism:
                        lines.extend(_quotes(u))
            else:
                metric = u.get("metric") or p.get("metric")
                key = (metric, u.get("user_id"))
                if key in seen:
                    continue
                seen.add(key)
                if metric == "racism":
                    lines.append(f"{_name(u)} · " + _racism_line(
                        u, u.get("rank"), u.get("rank_total")))
                    if mode == "rank_position":
                        lines.extend(_quotes(u))
                elif metric == "trader":
                    lines.append(f"{_name(u)} · " + _trader_line(
                        u, u.get("rank"), u.get("rank_total")))
    if not lines:
        return ""
    if len(lines) > MAX_LINES:
        lines = lines[:MAX_LINES]
    return "\n\nEvidence:\n" + "\n".join(lines)
