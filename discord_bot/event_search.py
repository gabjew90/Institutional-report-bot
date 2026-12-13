"""A reported event or deal asked about a stock, searched in code (2026-12-12).

Four answers of 2026-12-10 and 12-11 lost the thing asked. A member posted
that a company was raising $70 billion in debt, and "when was this
announced" under it was answered with the company's earnings results: the
results were out, so code posted them, and the news search had searched the
stock and not the claim. Asked again, the bot denied the raise while CNBC
had reported it. The next day "what price was the stock sold" about an
equity and warrant placement was answered three times with "lower than the
headline price" and no terms.

One cause under all of them. The turn was a stock turn, so it carried the
stock's data, and the model does not search when a payload is in the turn
(the finding behind news_tool.py and asked_fact.py). The search code ran
was for the stock's week, never for the event the question was about.

So when the structured reading (ask_request.py) says the first thing asked
is a corporate event or a deal, code runs one grounded search for that
event: the asker's words, the message they replied to, the company. The
reply has a fixed form, code reads it, and the lines are posted as written
with the date and the publisher. An event the search does not find gets a
line saying so, which neither confirms nor denies it. The stock's rundown
is not posted on such a turn (ask_router.apply_event_reading).

What makes a searched event trustworthy. The API gives no sign of whether
a search ran: in the probe of 2026-12-12 eight replies in eight came back
with no grounding metadata and no tool tokens, two of them carrying the
terms of a placement priced five days earlier. So a reply is kept on one of
three grounds: links, when the API returned them. A date inside the last
RECENT_DAYS, which is past anything the model was trained on (the rule of
news_tool.dated_lines). Or a second, separate reading that gives the same
date to within AGREE_DAYS: for an older event (a 2022 dividend cut, a
report first made in August) the two readings agreed in the probe, and a
claim nobody reported came back NOT FOUND or with no date.

Not here: who holds a stock and what a stake is worth now (the `stake`
fact: holdings data and arithmetic, registered as unbuilt), and the value
of a warrant, which is an estimate no page states.

Prefetch only. Spend is recorded as `ask_event`.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)

TOOL = "event_search"
# The facts of the reading (ask_request.ASKED_FACTS) this search answers.
EVENT_FACTS = ("corporate_event", "deal")
# Asked beside the event, these are the model's to judge: the lines are
# posted under its opening and are not the whole reply.
JUDGMENT_FACTS = frozenset({"view", "scenario", "market_move", "move_cause", "analyst_view", "levels",
                            "price_stat", "historical_stat"})
# Under an answer about an event, a reply that asks one of these is still
# about the event ("so what price was the stock actually sold at").
FOLLOW_FACTS = frozenset({*EVENT_FACTS, "company_figure", "news", "valuation", "general_fact", "task"})

TIMEOUT_S = 7.5               # under the router's 8 s prefetch deadline
ATTEMPTS = 2
RECENT_DAYS = 90
AGREE_DAYS = 3
CACHE_TTL_S = 10 * 60
MISS_TTL_S = 2 * 60
ASK_MAX, ABOUT_MAX, FIELD_MAX = 300, 500, 320
EVENT_MAX = 460               # a placement's terms run long, and a cut loses one of them
MAX_TERMS = 3
MIN_TERM_WORDS = 4            # "90 million dollars" says a figure and not what it is
_CACHE: dict[str, tuple[float, dict]] = {}
_client = None
_NY = ZoneInfo("America/New_York")

PROMPT = (
    "Today is {today}. A trader in a chat room asks about one specific event involving {who}.{about}\n"
    "Their question: \"{ask}\"\n"
    "Search the web for that event, its latest development included. Use the company's own release "
    "or filing when there is one, else a news report. Reply with exactly these eight lines and "
    "nothing else:\n"
    "EVENT: one sentence on what was announced or reported, as of its latest development, with the "
    "main figures as the page states them\n"
    "STATUS: ANNOUNCED when the company, a filing or the other party states it. REPORTED when news "
    "reports say it and the company has not confirmed it\n"
    "DATE: the date of that announcement or latest report, YYYY-MM-DD\n"
    "FIRST: the date the event was first reported, YYYY-MM-DD, or SAME\n"
    "TERMS: up to three more facts the page states that bear on the question (a price, an amount, "
    "a date, a counterparty), each a short phrase that says what the figure is, separated by "
    "\" | \", or NONE\n"
    "ANSWER: the answer to the question as far as the pages give one, in at most 16 words. A "
    "fragment is fine (for example: Ended November 9, 2026). It is shown above the EVENT line, so "
    "do not repeat that line. Say \"reported\" and never \"announced\" for something only news "
    "reports say. Give no figure and no date the pages do not state, and calculate nothing. Never "
    "say that something did not happen or will not happen because no page mentions it: say what "
    "is stated\n"
    "UNSTATED: what the question asks that no page states, as a short noun phrase (for example: a "
    "price for the shares net of the warrants), or NONE\n"
    "SOURCE: the publisher of the page\n"
    "Plain text, no markdown. If you find no page about this event, reply exactly: NOT FOUND."
)

_FIELD_RE = re.compile(
    r"\s*[-*•]*\s*\**(EVENT|STATUS|DATE|FIRST|TERMS|ANSWER|UNSTATED|SOURCE)\**\s*[:\-]\s*(.*?)\s*$",
    re.I)
# "The pages state that ..." in front of an answer: the reader has no pages
_PAGES_LEAD_RE = re.compile(
    r"^(?:according\s+to\s+the\s+(?:available\s+)?(?:pages?|sources?|reports?),?\s+|"
    r"the\s+(?:available\s+)?(?:pages?|sources?)\s+(?:state|say|indicate|show)s?\s+that\s+)", re.I)
# "..., but the pages do not state X": what is not stated has its own field
_PAGES_TAIL_RE = re.compile(
    r"[,;]?\s+(?:but|and|though|although|while)\s+(?:the\s+(?:available\s+)?(?:pages?|sources?)|they)\s+"
    r"do(?:es)?\s+not\s+(?:state|say|specify|give|provide|mention)\b.*$", re.I)
# the bot's own footer under an answer it is replied to
_FOOTER_RE = re.compile(r"\n\s*(?:Sources:|Data:|Evidence:|_Hi, I'm AI-powered).*$", re.S)
_LINK_RE = re.compile(r"\[([^\]\n]{1,80})\]\(<?https?://[^)\s]*>?\)|<?https?://\S+>?")


def _today() -> date:
    return datetime.now(timezone.utc).astimezone(_NY).date()


def _one_line(text: str, limit: int) -> str:
    """Text as one line for the prompt or a posted line: no markdown marks,
    no links, clipped at a word."""
    t = _LINK_RE.sub(lambda m: m.group(1) or "", text or "")
    t = re.sub(r"[*`_→]+", "", t)
    t = re.sub(r"\s+", " ", t).strip().strip('"')
    if len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0].rstrip(",.;:") + "…"
    return t


def args_for(symbol: str, question: str, reading: dict | None, turn: dict | None = None) -> dict:
    """The prefetch args for a question about an event on `symbol`: the
    asker's own words, what they point at (the message replied to, or the
    event the replied-to answer was about), and whether the lines are the
    whole reply."""
    from discord_bot import ask_router as R
    ask = _one_line(R.asker_text(question), ASK_MAX)
    parent = _FOOTER_RE.sub("", R._parent_text(question) or "")
    about = _one_line(parent, ABOUT_MAX)
    known = _one_line(str((turn or {}).get("event") or ""), FIELD_MAX)
    if known and known.lower() not in about.lower():
        about = (known + " | " + about).strip(" |") if about else known
    asked = [a for a in ((reading or {}).get("asked") or []) if isinstance(a, str)]
    return {"symbol": symbol.upper(), "ask": ask, "about": about,
            "whole": not (set(asked) & JUDGMENT_FACTS)}


def read_reply(text: str) -> dict | None:
    """The seven-line reply as {event, announced, reported, date, first,
    terms, answer, source}, or None when it is NOT FOUND or lacks the event
    or its date."""
    if not text or re.fullmatch(r"\W*NOT FOUND\W*", text.strip(), re.I):
        return None
    fields: dict[str, str] = {}
    for ln in text.splitlines():
        m = _FIELD_RE.match(ln)
        if m:
            fields.setdefault(m.group(1).upper(), m.group(2).strip())
    event = _one_line(fields.get("EVENT", ""), EVENT_MAX)
    dm = re.search(r"20\d\d-\d\d-\d\d", fields.get("DATE", ""))
    if len(event.split()) < 4 or not dm or "NOT FOUND" in event.upper():
        return None
    try:
        day = date.fromisoformat(dm.group(0))
    except ValueError:
        return None
    status = fields.get("STATUS", "").upper()
    if "NOT FOUND" in status:
        return None
    first = ""
    fm = re.search(r"20\d\d-\d\d-\d\d", fields.get("FIRST", ""))
    if fm:
        try:
            if date.fromisoformat(fm.group(0)) < day - timedelta(days=AGREE_DAYS):
                first = fm.group(0)
        except ValueError:
            pass
    terms = [] if re.fullmatch(r"\W*NONE\W*", fields.get("TERMS", "") or "NONE", re.I) else [
        t for t in (_one_line(p, 160) for p in fields.get("TERMS", "").split("|"))
        if len(t.split()) >= MIN_TERM_WORDS]
    answer = _own_words(_one_line(fields.get("ANSWER", ""), FIELD_MAX))
    unstated = _one_line(fields.get("UNSTATED", ""), 160).rstrip(".")
    if re.fullmatch(r"\W*(?:NONE|N/?A)\W*", unstated or "NONE", re.I) or len(unstated.split()) < 2:
        unstated = ""
    source = re.sub(r"[\[\]*`]", "", fields.get("SOURCE", "")).strip(" .")
    return {"event": event, "announced": "ANNOUNC" in status and "REPORTED" not in status,
            "reported": "REPORTED" in status, "date": day.isoformat(), "first": first,
            "terms": terms[:MAX_TERMS], "answer": answer, "unstated": unstated,
            "source": source if 2 <= len(source) <= 60 else ""}


def _own_words(answer: str) -> str:
    """The answer without its talk of pages: "The pages state that X, but
    they do not state Y" is X. '' when nothing of an answer is left."""
    a = _PAGES_TAIL_RE.sub("", _PAGES_LEAD_RE.sub("", answer or "")).strip(" ,").rstrip(" .")
    if re.fullmatch(r"\W*(?:NONE|N/?A)\W*", a or "NONE", re.I) or len(a.split()) < 3:
        return ""
    if re.search(r"\b(?:pages?|web\s+search|search\s+results?)\b", a, re.I):
        return ""               # still about the pages: the event line stands alone
    # "No, X is not acquiring Y; they announced a partnership": a search
    # that found a partnership has not found that no acquisition will come.
    # What is stated is kept, the denial in front of it is not.
    m = _DENIAL_LEAD_RE.match(a)
    if m:
        a = a[m.end():].strip(" ,;")
        if len(a.split()) < 4:
            return ""
    return a[0].upper() + a[1:]


_DENIAL_LEAD_RE = re.compile(r"^no\b[^;.]*?(?:;|\.\s|,\s+(?:but|instead|rather)\b|$)", re.I)


def _day(got: dict | None) -> date | None:
    try:
        return date.fromisoformat((got or {})["date"])
    except (KeyError, ValueError):
        return None


def holds_up(got: dict | None, sources: list, today: date | None = None,
             earlier: dict | None = None) -> bool:
    """A read reply is kept when the search returned links, when its date
    is inside the last RECENT_DAYS, or when an earlier, separate reading
    (`earlier`) put the event within AGREE_DAYS of the same date. Never a
    date in the future: the date is when it was announced or reported."""
    day = _day(got)
    if day is None:
        return False
    today = today or _today()
    if day > today + timedelta(days=1):
        return False
    if sources or day >= today - timedelta(days=RECENT_DAYS):
        return True
    # the first report's date counts too: one reading may give the latest
    # development and the other the first report
    days = [d for d in (day, _first(got)) if d]
    other = [d for d in (_day(earlier), _first(earlier)) if d]
    return any(abs((a - b).days) <= AGREE_DAYS for a in days for b in other)


def _first(got: dict | None) -> date | None:
    try:
        return date.fromisoformat((got or {}).get("first") or "")
    except ValueError:
        return None


def _get_client():
    global _client
    if _client is None:
        from config import settings
        from ai_analysis.usage_ledger import make_client
        key = settings.google_ask_api_key or settings.google_api_key
        if not key:
            return None
        _client = make_client("ask_event", api_key=key)
    return _client


async def _execute_event_search(args: dict) -> dict:
    """Run the grounded search for the event one question is about."""
    from google.genai import types
    from config import settings
    from discord_bot import listed_symbols as _listed
    from discord_bot.news_tool import _sources
    sym = (args.get("symbol") or "").strip().upper().lstrip("$")
    ask = _one_line(args.get("ask") or "", ASK_MAX)
    about = _one_line(args.get("about") or "", ABOUT_MAX + FIELD_MAX)
    base = {"symbol": sym, "whole": bool(args.get("whole", True)), "ask": ask}
    if not sym or not (ask or about):
        return {"status": "error", **base, "error": "No symbol or no question provided."}
    key = f"{sym}|{ask.lower()}|{about.lower()}"
    hit = _CACHE.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
        return {**hit[1], **base}
    client = _get_client()
    if client is None:
        return {"status": "error", **base, "error": "No Gemini key configured."}
    name = _listed.name(sym)
    who = f"{name} ({sym}, US-listed)" if name else f"the US-listed company {sym}"
    prompt = PROMPT.format(
        today=_today().isoformat(), who=who, ask=ask or "what is this about",
        about=f"\nThe message they are replying to: \"{about}\"" if about else "")
    # The question is a member's own words, in the room's register: without
    # this a blocked prompt comes back empty, which is no search at all.
    safety = [types.SafetySetting(category=c, threshold=types.HarmBlockThreshold.BLOCK_NONE)
              for c in (types.HarmCategory.HARM_CATEGORY_HARASSMENT,
                        types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
                        types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
                        types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT)]
    t0 = time.monotonic()
    out: dict = {"status": "error", "error": "The search failed."}
    earlier = None
    for _attempt in range(ATTEMPTS):
        # the second reading is a separate one: another thinking level
        config = types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.0, max_output_tokens=500, safety_settings=safety,
            thinking_config=types.ThinkingConfig(thinking_level="LOW" if _attempt else "MINIMAL"),
        )
        left = TIMEOUT_S - (time.monotonic() - t0)
        if left < 1.5:
            break
        try:
            resp = await asyncio.wait_for(client.aio.models.generate_content(
                model=settings.ask_gemini_model or settings.gemini_model,
                contents=prompt, config=config), left)
        except asyncio.TimeoutError:
            # what the first reading found stands when the second does not come back
            if out["status"] not in ("no_data", "unverified"):
                out = {"status": "timeout", "error": "The search did not finish in time."}
            break
        except Exception as e:
            log.warning(f"event search {sym}: {e}")
            if out["status"] not in ("no_data", "unverified"):
                out = {"status": "error", "error": "The search failed."}
            continue
        text = (getattr(resp, "text", None) or "").strip()
        cand = (getattr(resp, "candidates", None) or [None])[0]
        if not text:
            # a blocked or empty reply is a failed search, never "not found"
            log.info(f"event search {sym}: empty reply")
            if out["status"] not in ("no_data", "unverified"):
                out = {"status": "error", "error": "The search returned nothing."}
            continue
        sources = _sources(getattr(cand, "grounding_metadata", None))
        got = read_reply(text)
        if holds_up(got, sources, earlier=earlier):
            out = {"status": "ok", **got, "sources": sources}
            break
        if got:
            # read, and nothing vouches for it yet: an event neither recent
            # nor linked. Not posted, and not called missing either.
            earlier = earlier or got
            out = {"status": "unverified", "error": "The event found could not be checked."}
        elif earlier is None and re.search(r"\bNOT FOUND\b", text, re.I):
            out = {"status": "no_data", "error": "No page about this event was found."}
        elif out["status"] not in ("no_data", "unverified"):
            # a reply in no form code can read is no finding either way
            out = {"status": "error", "error": "The search reply could not be read."}
    if out["status"] in ("ok", "no_data", "unverified"):
        now = time.monotonic()
        for k, (ts, _) in list(_CACHE.items()):
            if now - ts >= CACHE_TTL_S:
                _CACHE.pop(k, None)
        stamp = now if out["status"] == "ok" else now - (CACHE_TTL_S - MISS_TTL_S)
        _CACHE[key] = (stamp, out)
    return {**out, **base}


def _site(result: dict) -> str:
    """Who to credit: the publisher the search named when a returned link
    is from it, else the first link's site, else the name as given."""
    from discord_bot.asked_fact import _site as _fact_site
    return _fact_site(result)


def _sentence(text: str) -> str:
    return text.rstrip(" .") + "."


def not_found(symbol: str) -> str:
    from discord_bot import listed_symbols as L
    name = L.name(symbol) or ""
    first = re.split(r"[\s,]+", name.strip())[0] if name else ""
    who = f"**{symbol}**" + (f" ({first})" if len(first) >= 3 else "")
    return (f"→ The web search found no report of that on {who}, so it is neither confirmed "
            "nor ruled out here.")


def block_lines(result: dict, today: date | None = None) -> list[str]:
    """The posted lines for an event question: the answer first, then the
    event with its date, who states it and the publisher, then the terms.
    A search that found nothing posts one line saying so. A search that did
    not come back posts nothing, and the model answers as before."""
    if not isinstance(result, dict):
        return []
    sym = str(result.get("symbol") or "").upper()
    if result.get("status") == "no_data":
        return [not_found(sym)] if sym else []
    if result.get("status") != "ok" or not result.get("event"):
        return []
    try:
        d = date.fromisoformat(str(result.get("date"))[:10])
    except ValueError:
        return []
    today = today or _today()
    when = f"{d:%b} {d.day}" + (f", {d.year}" if d.year != today.year else "")
    site = _site(result)
    if result.get("announced"):
        by = "announced " + when
    elif result.get("reported"):
        # "when was this announced" about something only the press reports:
        # that it was not announced is the answer
        by = "reported " + when + (", not announced by the company"
                                   if _ANNOUNCE_RE.search(str(result.get("ask") or "")) else "")
    else:
        by = when
    try:
        f = date.fromisoformat(result.get("first") or "")
        by += f", first reported {f:%b} {f.day}" + (f", {f.year}" if f.year != today.year else "")
    except ValueError:
        pass
    lines = []
    answer = result.get("answer") or ""
    # The event line carries the date, who states it and the publisher, so
    # it answers "when" and "did they" by itself. The answer sentence is
    # posted above it only when it says something that line does not: in
    # the first harness run it was the event line over again.
    if answer and _new_words(answer, result["event"] + " " + by) < MIN_NEW_WORDS:
        answer = ""
    if answer:
        lines.append("→ " + _sentence(answer))
    event = _REPORTED_LEAD_RE.sub("", result["event"]) if result.get("reported") else result["event"]
    src = str(result.get("source") or "").strip()
    if result.get("reported") and src and event.lower().startswith(src.lower() + " reported that "):
        event = event[len(src) + len(" reported that "):]       # the bracket names the publisher
    event = event[0].upper() + event[1:]
    lines.append(f"→ {_sentence(event)[:-1]} ({by}" + (f", {site}" if site else "") + ").")
    said = (result["event"] + " " + answer).lower()
    terms = [t.rstrip(" .") for t in result.get("terms") or [] if not _already_said(t, said)]
    if terms:
        lines.append("→ Also stated: " + ", ".join(terms) + ".")
    if result.get("unstated"):
        lines.append(f"→ Not stated by the company or in the reports: {result['unstated']}.")
    return lines


MIN_NEW_WORDS = 3
_ANNOUNCE_RE = re.compile(r"\bannounc|\bconfirm|\bofficial", re.I)
# "It was reported that X (reported Aug 21, ...)": the bracket says it
_REPORTED_LEAD_RE = re.compile(
    r"^(?:it\s+(?:was|is|has\s+been)\s+reported\s+that|(?:news\s+|press\s+|media\s+)?reports?\s+"
    r"(?:stated|state|said|say|indicated?|suggest(?:ed)?)\s+that)\s+(?=\S)", re.I)


def _new_words(text: str, known_text: str) -> int:
    """How many content words of `text` the other text does not carry, a
    short form counting as the word ("august" and "aug")."""
    from discord_bot.answer_block import _words
    known = set(_words(known_text))

    def _known(w: str) -> bool:
        w = w.strip(".")
        return w in known or (len(w) >= 3 and any(
            len(k) >= 3 and (w.startswith(k) or k.startswith(w)) for k in known))
    return sum(1 for w in set(_words(text)) if not _known(w) and not re.fullmatch(r"(?:19|20)\d\d", w))


def _already_said(term: str, said: str) -> bool:
    """A term whose every figure and name the lines above already carry."""
    keys = re.findall(r"\d[\d,.]*|[A-Z][a-z]{3,}", term) or re.findall(r"[a-z]{4,}", term.lower())
    return bool(keys) and all(k.lower().rstrip(".,") in said for k in keys)


def whole(result: dict) -> bool:
    """The lines are the whole reply: the answer leads them, what is not
    stated closes them, or nothing was found. Not when the question also
    asks for a view."""
    if not isinstance(result, dict) or not result.get("whole", True):
        return False
    return result.get("status") == "no_data" or bool(result.get("answer") or result.get("unstated"))


def stored(result: dict | None) -> str:
    """What the answered turn keeps of the event, for a reply under it."""
    if isinstance(result, dict) and result.get("status") == "ok":
        return str(result.get("event") or "")[:FIELD_MAX]
    return ""
