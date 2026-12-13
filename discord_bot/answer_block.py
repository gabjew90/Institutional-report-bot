"""Answers whose body is a list or a calculation, written in code (2026-10-27).

Run 6 of the quality audit (2026-10-26) found the same failure under
five shapes: the model, handed the data, listed three days of a five-day
earnings week, skipped the margin arithmetic, computed returns after an
unlock wrong, and got a forward P/E wrong. Each got its own module and
a check that repaired the answer afterwards (the week slate's fill-in
check added the sessions it skipped). The harness run of 2026-10-27
showed the limit of repair: the model's lines out of order with code's
lines after them, and returns the model computed itself from the series
even with the event-returns path available.

So for a question the router has recognised as one of these shapes, the
body of the answer is rendered here from the prefetch result, and the
model writes only the opening. The model sees the exact lines it will be
posted above (`note`), and `compose` keeps its first paragraph as the
opening when that paragraph is not itself a list and carries no figure
the lines do not, then appends the lines.

Blocks come from prefetches only. A prefetch means the router decided
what the question is; a tool the model called on a catch-all route may
be one part of a broader answer, which a code-built body would erase.
"""
from __future__ import annotations

import re
from datetime import date

NOTE = ("\n\nPOSTED AS WRITTEN: the system posts the lines below as the body of your reply, "
        "exactly as they are. Write only the opening, one or two sentences on what stands out, "
        "in plain English, with no figure the lines do not carry. Do not list, repeat or "
        "recompute them.\n")

# A block whose first line is itself the answer takes no opening: the
# model's sentence can only say it again (2026-11-26 harness: "DeepFried
# leads the league in full-health roster strength at 153.3" above
# "DeepFried has the best roster at full health: ... 153.3").
NOTE_WHOLE = ("\n\nPOSTED AS WRITTEN: the system posts the lines below as the whole reply, exactly as "
              "they are, and nothing you write is added to them. Reply with the single word OK.\n")

# The bot's own no-answer and refusal lines: never an opening.
_NOT_A_LEAD = ("→ No response came back", "→ Thought myself in circles",
               "→ don't have that one", "→ ⚠️ Couldn't verify")


def build(tool: str, result: dict, today: date, morning_reported: bool = False,
          question: str = "", complaint: str = "", context: dict | None = None) -> dict | None:
    """The block for one prefetch result, or None when the tool has no
    code-built body or the result has nothing to render. `complaint` is the
    words of a reply complaining about the last answer. `context` carries
    the route's shape and the other prefetch results a block reads beside
    its own: {shape, snapshot, price, fresh, research}."""
    if not isinstance(result, dict):
        return None
    # an event the search did not find is an answer too (event_search.py)
    if result.get("status") != "ok" and not (tool == "event_search" and result.get("status") == "no_data"):
        return None
    outline = None
    whole = False
    if tool == "lookup_earnings_slate" and result.get("week_outline"):
        from discord_bot import slate_week
        outline = result["week_outline"]
        # One day: the session asked about, and a small-cap day still lists
        # its names (2026-10-27 audit A14). A week keeps every session.
        one_day = "dates" not in result
        asked = slate_week.session_wanted(complaint) or slate_week.session_asked(question)
        lines = slate_week.block_lines(
            outline, today, morning_reported and asked != "before_open",
            only_session=asked if one_day else None, biggest_if_none=one_day)
    elif tool == "margin_math":
        from discord_bot import margin_math
        lines = margin_math.block_lines(result)
    elif tool == "event_returns":
        from discord_bot import event_returns
        lines = event_returns.block_lines(result)
    elif tool == "price_stats":
        from discord_bot import price_stats
        lines = price_stats.block_lines(result, today)
        # a streak or a count leads with the answer, and a disputed day is
        # settled by its closes (2026-12-11)
        whole = price_stats.whole(result)
    elif tool == "event_search":
        # the reported event or deal the question is about (2026-12-12)
        from discord_bot import event_search
        lines = event_search.block_lines(result, today)
        whole = event_search.whole(result)
    elif tool == "lookup_fantasy_league" and result.get("table"):
        # standings, remaining schedules and playoff odds (2026-11-19)
        from discord_bot import league_lines
        lines = league_lines.block_lines(result, question,
                                         asked=(context or {}).get("asked") or None,
                                         about_asker=bool((context or {}).get("about_asker")))
    elif tool == "lookup_fantasy_league" and result.get("topic") == "matchups" and result.get("matchups"):
        # every team's score this week, ranked (2026-12-09)
        from discord_bot import league_lines
        lines = []                          # any other question: the model tells the games
        if league_lines.week_rank_wanted(question):
            lines = league_lines.week_rank_lines(result, question, complaint)
            whole = True                    # its first line is the answer
    elif tool == "lookup_fantasy_league" and result.get("strength"):
        # how good each roster is (2026-11-26)
        from discord_bot import league_lines
        lines = league_lines.strength_lines(result, question)
        whole = True                        # its first line is the answer
    elif tool == "lookup_fantasy_league" and result.get("trade"):
        from discord_bot import league_lines
        lines = league_lines.trade_lines(result, question)
        whole = True
    elif (tool == "lookup_market_price" and (context or {}).get("several_profiles")):
        # what each of several companies does (2026-12-09, audit run 16 A14)
        from discord_bot import price_block
        lines = price_block.profile_lines(result, (context or {}).get("snapshots") or {})
    # A company's report date is no longer here: every turn about one stock
    # gets its lines from discord_bot/stock_body.py (2026-11-13). Several
    # companies in one question get a line each (2026-11-21).
    elif tool == "lookup_earnings_date" and (context or {}).get("several"):
        from discord_bot import earnings_block
        lines = earnings_block.one_line(result)
    elif (tool == "lookup_market_price" and (context or {}).get("shape") == "price"
          and (not (context or {}).get("research") or (context or {}).get("target_question"))):
        from discord_bot import price_block
        try:
            lines = price_block.block_lines(result, (context or {}).get("snapshot"), question=question,
                                            snapshots=(context or {}).get("snapshots"),
                                            notes=(context or {}).get("research_notes"))
        except Exception:
            return None
    else:
        return None
    if not lines:
        return None
    # plain data: the ask log serializes _ask_meta
    return {"tool": tool, "lines": lines, "outline": outline, "today": today.isoformat(),
            **({"whole": True} if whole else {})}


def note(block: dict) -> str:
    """What the model is shown under the prefetch block."""
    return (NOTE_WHOLE if block.get("whole") else NOTE) + "\n\n".join(block["lines"])


def _lead(answer: str) -> str:
    from discord_bot.data_footer import strip_model_sources
    from discord_bot.figure_provenance import _lines
    text = strip_model_sources(answer or "").strip()
    parts = _lines(text)
    lead = parts[0].strip() if parts else ""
    return "" if lead.startswith(_NOT_A_LEAD) else lead


# Words that grade a figure (owner: narrate the data, never grade it). The
# opening has no figure of its own for metric_grades to anchor on, so it is
# dropped whole (2026-11-05 harness: "massive free cash flow that easily
# handles the debt load" above Qualcomm's balance-sheet line).
_GRADING_RE = re.compile(
    r"\b(?:heavy|hefty|massive|huge|solid|strong|weak|healthy|cheap|expensive|rich|stretched|"
    r"lofty|juicy|bloated|crowded|easily|comfortably|impressive)\b", re.I)


def _plain(text: str) -> str:
    return re.sub(r"[\s*→_]+", " ", text or "").strip().lower()


_STOP = frozenset(
    "the a an and or of on in at to for with by from is are was were be it its this that as into "
    "than then so but not no after before over under up down out about will has have had".split())
MIN_NEW_WORDS = 3


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9$%.]+", _plain(text)) if w.strip(".") and w not in _STOP]


def adds_nothing(lead: str, body: str, question: str) -> bool:
    """The opening says only what the lines below it (or the question)
    already say: fewer than MIN_NEW_WORDS content words of its own. A
    word counts as known when the lines carry it or a short form of it
    ("november" and "nov"). Owner's voice contract, 2026-11-12: every
    sentence adds new information ("NVDA reports earnings on November 17,
    2026 after market close" above "NVDA reports in 5 days (Tue Nov 17),
    after market close")."""
    known = set(_words(body + " " + (question or "")))

    def _known(w: str) -> bool:
        w = w.strip(".")
        return w in known or any(len(k) >= 3 and (w.startswith(k) or k.startswith(w)) for k in known
                                 if len(w) >= 3)
    return sum(1 for w in set(_words(lead)) if not _known(w)) < MIN_NEW_WORDS


def _lead_ok(lead: str, blocks: list[dict], body: str, question: str) -> bool:
    """An opening, not a list line, not a repeat of a line, not a grade and
    not a figure of the model's own."""
    from discord_bot import slate_week
    from discord_bot.figure_provenance import unsourced_figures
    # "→ **SPX** at **7,353.73**, -4.4% today." twice (2026-11-05 harness)
    if _plain(lead) and _plain(lead) in _plain(body):
        return False
    if _GRADING_RE.search(lead):
        return False
    if adds_nothing(lead, body, question):
        return False
    for b in blocks:
        if (b.get("outline")
                and slate_week.mentions_any(lead, b["outline"], date.fromisoformat(b["today"])) >= 3):
            return False
    _, missing = unsourced_figures(lead, body + "\n" + (question or ""))
    return not missing


def compose(answer: str, blocks: list[dict], question: str = "") -> tuple[str, bool]:
    """(the posted answer, whether the model's opening was kept)."""
    body = "\n\n".join(ln for b in blocks for ln in b["lines"])
    if not body:
        return answer, False
    lead = "" if any(b.get("whole") for b in blocks) else _lead(answer)
    if lead and not _lead_ok(lead, blocks, body, question):
        lead = ""
    return ((lead + "\n\n") if lead else "") + body, bool(lead)
