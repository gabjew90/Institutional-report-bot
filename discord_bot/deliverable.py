"""The asked thing first (2026-12-15, stabilization stage 3, owner approved).

Of 55 answers the room did not take in five weeks, 19 were about the right
subject and did not deliver what was asked: a price, a report date and
three desk notes under "what is Thiel's $122m purchase worth now", one
stock's multiples under "the forward P/E of SPCX vs TSLA". Each had been
fixed by its own route, seven mechanisms in all. The cause is one: lines
were chosen by the shape of the question, and nothing said what would
count as an answer.

The structured reading (discord_bot/ask_request.py) already says it, in
the facts asked, what they are about and a short sentence. Two uses, and
no new call, route or check:

- `keep` drops a line the system would post when its fact was not asked.
  A request for a view keeps the whole rundown.
- `note` tells the model what its first line must deliver. It takes no tool
  away, names no format, and asks for a plain "not available" when the
  thing does not exist.

With no reading, or one that is no request, both do nothing and the turn
runs as it did.
"""
from __future__ import annotations

# The line kinds of stock_body and the slots of stock_outline, and the asked
# facts that call for each. Company fields, the searched clock time and an
# event are posted by what the words ask already.
WANTED_BY: dict[str, frozenset[str]] = {
    "price": frozenset({"price", "price_stat", "levels", "move_cause", "market_move", "stake", "implied_move",
                        "options_contract", "options_flow"}),
    "eps": frozenset({"earnings_result", "move_cause", "news"}),
    "revenue": frozenset({"earnings_result", "move_cause"}),
    "guidance": frozenset({"earnings_result", "move_cause"}),
    "upcoming": frozenset({"earnings_date", "earnings_time", "earnings_expectation", "implied_move"}),
    "options": frozenset({"implied_move", "options_contract", "options_flow", "earnings_expectation"}),
    "desks": frozenset({"analyst_view"}),
    "news": frozenset({"news", "move_cause", "earnings_result", "corporate_event", "deal"}),
    "driver": frozenset({"what_it_does", "earnings_result", "earnings_expectation"}),
}
_ALWAYS = frozenset({"fact", "company"})
# A view is what the rundown is for.
_VIEW = "view"
# Readings that name nothing to deliver.
_NOTHING = frozenset({"none", "member_talk"})


def facts(reading: dict | None) -> list[str]:
    """The facts asked for, or [] when the reading gives none to act on."""
    if not reading or not reading.get("request") or reading.get("domain") == "banter":
        return []
    asked = [a for a in reading.get("asked") or [] if isinstance(a, str)]
    return [] if not asked or asked[0] in _NOTHING else asked


def keep(kind: str, asked: list[str] | None) -> bool:
    """Whether a line of this kind belongs in the answer. Everything does
    when nothing was read, or when a view was asked for."""
    if not asked or _VIEW in asked or kind in _ALWAYS:
        return True
    return bool(WANTED_BY.get(kind, frozenset()) & set(asked))


def note(reading: dict | None) -> str:
    """What the first line must deliver, for the model, or ''."""
    if not facts(reading):
        return ""
    want = str(reading.get("note") or "").strip().rstrip(".")
    about = ", ".join(str(t) for t in (reading.get("tickers") or [])[:4])
    if not want:
        return ""
    return ("[WHAT WAS ASKED, as the system reads it: " + want + (f" (about {about})" if about else "") + ". "
            "Your first line delivers that and nothing else: the fact, the result of the calculation, the verdict "
            "of the comparison with the same measure for each side, the cause the sources support, or your read "
            "when a view was asked for. A line the system posts first counts as delivered. If neither the blocks "
            "above, a tool nor a search has it, say so in the first line and give the closest thing that exists. "
            "After it, only what helps with this question. A name mentioned in passing needs no line.]")
