"""What the Omnipulse editor may read today, and what became of every HIGH
note (2026-12-15, stabilization stages 1 and 2, owner approved).

Until this date an edition was written from the notes a second Claude pass
had turned into claim cards: at most 25 per arrival day, newest date first
and then highest id. Ids follow Dropbox's listing, which is alphabetical
by folder. Over 2,650 HIGH notes from 10-27 to 12-15 the readers opened
24%: 15% of Goldman's, 6% of BofA's, 4% of Citi's, over 40% of ZeroHedge's
and The Market Ear's. The rest counted as "no new research" the next day.

Every HIGH note is already analysed once by the normal lane, with verbatim
quotes. This module turns those into evidence items of the same shape as a
claim card, so a note no reader opened can still be cited and verified.

**An item** is one quoted claim. Its key is a hash of the normalised quote,
so the same passage from a second upload is the same item.

**What is recorded is the item, not the note.** An item is spent once it
was cited, or was shown in SHOWN_LIMIT published editions without being
used. A note is never closed: items that did not fit, or that nobody was
shown, stay in the pool. "Shown" only says it was in the pack. It does not
say the editor weighed it, which is why one showing is not enough.

**Eligible for the Pulse is not the same as true.** The shelf lives below
say how long an item may be offered as new Pulse content. They say nothing
about whether a thesis still holds, and /ask reads every analysis whatever
its age.

**No ranking.** Order is: notes nobody was shown before others, then the
newer note, then a hash of the note's own evidence. Nothing looks at the
bank, the file name or the id. Every note admitted gets the same first
share, and what space is left goes round by round.

**MEDIUM notes supplement (MEDIUM_FILL, 2026-12-15).** Triage says how much
work a note deserves and who is served first. It does not say what matters:
the editor does. HIGH notes are selected as if nothing else existed, then
the same selection runs over MEDIUM notes for the room that is left, up to
MEDIUM_MAX_CHARS. Nothing in the pack says which label a note had. Every
other rule is shared: quotes, shelf lives, showings, duplicates, coverage.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import sys
from datetime import date, timedelta

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from ai_analysis.anchor_check import MIN_ANCHOR_CHARS, normalize  # noqa: E402
from scripts.pilot_config import CARDS_SUBDIR, MEDIUM_FILL, SHADOW_SUBDIR, SOURCE_TEXT_SUBDIR  # noqa: E402

ANALYSES_SUBDIR = "analyses"
PUBLISHED = "coverage/published.json"      # written by the worker (report/research_coverage.py)
WAITING = "lane/waiting.json"
LANE_NOTES = "lane/notes"                  # the text of every note handed to the lane

# Recording began with the 12-08 arrivals. Everything older is the archive:
# never offered, never counted as unread.
START = "2026-12-08"
SHOWN_LIMIT = 2
# Trading days an item may be offered as new Pulse content.
LASTING_DAYS = 10        # targets, forecasts, views: from the day the note arrived
PERISHABLE_DAYS = 3      # prints, levels and desk colour: from the note's own date
FIRST_LOOK_DAYS = 2      # ... but every note is offered once soon after it arrives
DESK_TYPES = {"morning_briefing", "sales_trading", "vol_commentary"}

FIRST_SHARE = 6          # items each admitted note gets before any gets more
BRIEF_CHARS = 320
# 2026-12-02's edition was written from 540,000 characters (2,380 cards,
# rebuilt exactly) and 11-11's from more (2,570 cards).
MAX_PACK_CHARS = 560_000
# What MEDIUM notes may add. A ceiling on a supplement: with no limit, one
# upload's MEDIUM notes filled the pack for one morning and were used up by
# the next. Half of them hold nothing an edition needs.
MEDIUM_MAX_CHARS = 200_000
# A day with no new arrival runs only on a real backlog, never on scraps.
MIN_BACKLOG_NOTES = 10
MIN_BACKLOG_ITEMS = 60


# ------------------------------------------------------------------ items

def item_key(anchor: str) -> str:
    return hashlib.sha1(normalize(anchor).encode("utf-8")).hexdigest()[:14]


def _figures(text: str) -> set[str]:
    return {f.rstrip(".,").replace(",", "") for f in re.findall(r"\d[\d.,]*", text or "")}


def _instruments(text: str, entities: list[dict]) -> list[str]:
    """The listed names a claim is about, from the note's own entity list."""
    low = f" {text.lower()} "
    out = []
    for e in entities or []:
        t, name = (e.get("ticker") or "").strip().upper(), (e.get("name") or "").strip().lower()
        if not t or (e.get("asset_class") or "") not in ("stock", "etf", "crypto"):
            continue
        if re.search(rf"(?<![A-Za-z]){re.escape(t)}(?![A-Za-z])", text) or (len(name) > 3 and f" {name}" in low):
            out.append(t)
    return out[:3]


def items_from_analysis(a: dict, source_text: str) -> list[dict]:
    """The lane's analysis as claim cards. Only what carries a verbatim
    quote is used, the quote must be in the document, and a figure must be
    in its own quote: the analysis's wording is never evidence by itself."""
    hay = normalize(source_text).lower()
    bank, title = a.get("source") or "unknown", a.get("title") or a.get("file_name") or ""
    out = []

    def add(anchor, claim, figure="", **card):
        anchor = (anchor or "").strip()
        if len(normalize(anchor)) < MIN_ANCHOR_CHARS or normalize(anchor).lower() not in hay:
            return
        if figure and not _figures(figure) <= _figures(anchor):
            return
        out.append({"document": title, "claim": " ".join(claim.split()), "anchor": anchor, "macro_key": "",
                    "timeframe": "", "topic": "", **card})

    for s in a.get("theme_stances") or []:
        add(s.get("evidence"), s.get("key_argument") or "", bank=bank, topic=s.get("theme") or "", status="view",
            instruments=[t for t in s.get("primary_instruments") or [] if t][:3],
            direction={"supportive": "bullish", "skeptical": "bearish"}.get(s.get("stance"), "neutral"),
            conviction=s.get("conviction") or "medium")
    for d in a.get("key_data_points") or []:
        figure, metric = str(d.get("figure") or ""), d.get("metric") or ""
        if not figure or not metric:
            continue
        context = (d.get("context") or "").strip().rstrip(".")
        add(d.get("anchor"), f"{metric}: {figure}" + (f" ({context})" if context else ""), figure,
            bank=d.get("source_bank") or bank, status=d.get("figure_status") or "released",
            instruments=_instruments(f"{metric} {context}", a.get("entities_mentioned")),
            direction="neutral", conviction="medium")
    return out


def load_note(root: str, meta_path: str) -> dict:
    """One HIGH note with its evidence: the reader's cards when it has
    them, else its analysis."""
    with open(meta_path, encoding="utf-8") as fh:
        m = json.load(fh)
    arrived = os.path.basename(os.path.dirname(meta_path))
    nid = int(m["pdf_file_id"])
    note = {"id": nid, "arrived": arrived, "note_date": m.get("note_date") or arrived, "bank": m.get("source") or "?",
            "title": m.get("title") or m.get("file_name") or str(nid), "type": "", "tier": "", "brief": "",
            "items": []}
    analysis = _json(os.path.join(root, ANALYSES_SUBDIR, arrived, f"{nid}.json")) or {}
    a = analysis.get("analysis") or {}
    note["type"] = a.get("report_type") or ""
    # the title the document carries, not its file name: 150 files of the
    # 12-15 upload held another report than the one they were named for
    note["title"] = a.get("title") or note["title"]
    doc = _json(os.path.join(root, CARDS_SUBDIR, arrived, f"{nid}.json"))
    if doc and doc.get("cards"):
        note.update(tier=doc.get("reader_tier") or "reader", brief=doc.get("brief") or "")
        return _tagged(note, [c for c in doc["cards"] if isinstance(c, dict) and c.get("anchor")])
    if a:
        paths = glob.glob(os.path.join(root, SOURCE_TEXT_SUBDIR, arrived, f"{nid}__*.txt"))
        return _from_analysis(note, a, _read(paths[0]) if paths else "")
    return _tagged(note, [])


def load_medium(root: str, day: str, known: set[int]) -> list[dict]:
    """MEDIUM notes the lane analysed, as `load_note` gives them. They have
    no meta file or claim cards: the analysis says what they are."""
    oldest = max(START, (date.fromisoformat(day) - timedelta(days=LASTING_DAYS * 2)).isoformat())
    out = []
    for folder in sorted(glob.glob(os.path.join(root, ANALYSES_SUBDIR, "20*"))):
        arrived = os.path.basename(folder)
        for p in glob.glob(os.path.join(folder, "*.json")) if oldest <= arrived <= day else []:
            a = (_json(p) or {}).get("analysis") or {}
            stem = os.path.basename(p).split(".")[0]
            if a.get("priority") != "medium" or not stem.isdigit() or int(stem) in known:
                continue
            sent = _json(os.path.join(root, LANE_NOTES, arrived, f"{stem}.json")) or {}
            out.append(_from_analysis({"id": int(stem), "arrived": arrived, "note_date": sent.get("note_date") or arrived,
                                       "bank": a.get("source") or "?", "title": a.get("title") or stem,
                                       "type": a.get("report_type") or ""}, a, sent.get("text") or ""))
    return out


def _from_analysis(note: dict, a: dict, text: str) -> dict:
    """`note` with the evidence its analysis carries."""
    brief = " ".join((a.get("key_insights") or [])[:3])
    note.update(tier="analysis", brief=brief if len(brief) <= BRIEF_CHARS
                else brief[:BRIEF_CHARS].rsplit(" ", 1)[0] + " …")
    return _tagged(note, items_from_analysis(a, text))


def _tagged(note: dict, items: list[dict]) -> dict:
    note["items"] = [{**c, "_key": item_key(c["anchor"]), "_n": n, "_file": f"{note['id']}.json",
                      "_reader_tier": note["tier"]} for n, c in enumerate(items)]
    return note


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _json(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def load_notes(root: str, day: str) -> list[dict]:
    """Every HIGH note that arrived since recording began and is recent
    enough for any of its evidence to be offered."""
    oldest = max(START, (date.fromisoformat(day) - timedelta(days=LASTING_DAYS * 2)).isoformat())
    out = []
    for folder in sorted(glob.glob(os.path.join(root, SOURCE_TEXT_SUBDIR, "20*"))):
        if oldest <= os.path.basename(folder) <= day:
            out += [load_note(root, p) for p in glob.glob(os.path.join(folder, "*.meta.json"))]
    return out


# ---------------------------------------------------------------- history

def history(root: str) -> tuple[dict[str, int], set[str], dict]:
    """(times each item was shown, items cited, the worker's record), from
    the editions the worker says were PUBLISHED. An edition that was
    written and never posted used nothing."""
    pub = _json(os.path.join(root, PUBLISHED)) or {}
    shown: dict[str, int] = {}
    cited: set[str] = set()
    for ed in pub.get("editions") or []:
        cov = _json(os.path.join(root, SHADOW_SUBDIR, f"{ed}.coverage.json")) or {}
        for n in (cov.get("notes") or {}).values():
            for k in n.get("shown") or []:
                shown[k] = shown.get(k, 0) + 1
            cited.update(n.get("cited") or [])
    return shown, cited, pub


def _trading_days(a: str, b: str) -> int:
    """Trading days after `a` up to `b`."""
    from world_context import is_trading_day
    d, end, n = date.fromisoformat(a), date.fromisoformat(b), 0
    while d < end:
        d += timedelta(days=1)
        n += is_trading_day(d.isoformat())
    return n


def offered(item: dict, note: dict, day: str, shown: dict[str, int], cited: set[str], first_look: bool) -> bool:
    """May this item still be new Pulse content?"""
    if item["_key"] in cited or shown.get(item["_key"], 0) >= SHOWN_LIMIT:
        return False
    perishable = item.get("status") in ("released", "level") or (
        item.get("status") == "view" and note["type"] in DESK_TYPES)
    if perishable:
        return first_look or _trading_days(note["note_date"], day) <= PERISHABLE_DAYS
    return _trading_days(note["arrived"], day) <= LASTING_DAYS


# --------------------------------------------------------------- the pack

_CONVICTION = {"high": 0, "medium": 1, "low": 2}
_STATUS = {"view": 0, "target": 0, "forecast": 1, "released": 2, "level": 2}


def _line_chars(item: dict) -> int:
    return len(str(item.get("claim"))) + len(str(item.get("bank"))) + 75


def select(notes: list[dict], day: str, shown: dict[str, int], cited: set[str],
           budget: int = MAX_PACK_CHARS, taken: set[str] | None = None) -> tuple[list[dict], dict[int, list[str]]]:
    """(the items to show, note id -> keys still on offer). Items are
    tagged with nothing that depends on an id or a name. `taken`: passages
    another selection already offers."""
    pool = []
    for n in notes:
        fresh = not any(i["_key"] in cited or shown.get(i["_key"]) for i in n["items"])
        first_look = fresh and _trading_days(n["arrived"], day) <= FIRST_LOOK_DAYS
        live = [i for i in n["items"] if offered(i, n, day, shown, cited, first_look)]
        live.sort(key=lambda i: (shown.get(i["_key"], 0), _CONVICTION.get(i.get("conviction"), 1),
                                 _STATUS.get(i.get("status"), 2), i["_n"]))
        if live:
            digest = hashlib.sha1("".join(sorted(i["_key"] for i in n["items"])).encode()).hexdigest()
            pool.append({"note": n, "live": live, "fresh": fresh, "digest": digest})
    # unseen notes first, then the newer one, then a hash of the evidence
    pool.sort(key=lambda p: (not p["fresh"], -date.fromisoformat(p["note"]["note_date"]).toordinal(), p["digest"]))

    owned: set[str] = set(taken or ())   # a passage two uploads carry is shown once
    for p in pool:
        p["live"] = [i for i in p["live"] if i["_key"] not in owned and not owned.add(i["_key"])]
    pool = [p for p in pool if p["live"]]
    on_offer = {p["note"]["id"]: [i["_key"] for i in p["live"]] for p in pool}

    used, admitted, out = 0, [], []
    for p in pool:
        first = p["live"][:FIRST_SHARE]
        cost = len(p["note"]["brief"]) + len(p["note"]["title"]) + 90 + sum(map(_line_chars, first))
        if used + cost > budget:
            continue
        used += cost
        admitted.append(p)
        out += first
    depth = FIRST_SHARE
    while any(len(p["live"]) > depth for p in admitted):
        for p in admitted:
            if len(p["live"]) > depth and used + _line_chars(p["live"][depth]) <= budget:
                used += _line_chars(p["live"][depth])
                out.append(p["live"][depth])
        depth += 1
    return out, on_offer


def _size(items: list[dict], by_id: dict[int, dict]) -> int:
    """What `select` counted these items and their notes' briefs as."""
    ids = {int(i["_file"].split(".")[0]) for i in items}
    return sum(len(by_id[i]["brief"]) + len(by_id[i]["title"]) + 90 for i in ids) + sum(map(_line_chars, items))


def accounting(notes: list[dict], packed: set[int], on_offer: dict[int, list[str]],
               waiting: list[dict], failed: set[int], cited: set[str], shown: dict[str, int]) -> dict:
    """One state for every HIGH note. They must add up: a note in no state
    is a note that was lost."""
    wait = {int(w["id"]) for w in waiting}
    from scripts.omnipulse_body import NOTE_STATES
    states: dict[str, list[int]] = {k: [] for k in NOTE_STATES}
    for n in notes:
        nid, keys = n["id"], [i["_key"] for i in n["items"]]
        if nid in packed:
            s = "packed"
        elif nid in on_offer:
            s = "deferred"
        elif not keys:
            s = "awaiting" if nid in wait else "failed" if nid in failed else "no_evidence"
        elif all(k in cited or shown.get(k, 0) >= SHOWN_LIMIT for k in keys):
            s = "spent"
        else:
            s = "expired"
        states[s].append(nid)
    # handed to the lane and not triaged yet: may turn out HIGH
    unknown = sorted(wait - {n["id"] for n in notes})
    return {"high_notes": len(notes), **{k: len(v) for k, v in states.items()},
            "not_yet_triaged": len(unknown), "ids": {k: sorted(v) for k, v in states.items() if k != "packed"}}


def failed_ids(root: str) -> set[int]:
    out = set()
    for sub in ("analysis-failures", "read-failures"):
        for p in glob.glob(os.path.join(root, sub, "*", "*.json")):
            stem = os.path.basename(p).split(".")[0]
            if stem.isdigit():
                out.add(int(stem))
    return out


def rolling_pack(root: str, day: str) -> dict:
    """Everything the editor step needs for one day, or why it should not
    run: {"quiet": reason} on a day with nothing worth an edition."""
    from scripts.pilot_editor_pack import build_pack
    notes = load_notes(root, day)
    shown, cited, pub = history(root)
    medium = load_medium(root, day, {n["id"] for n in notes}) if MEDIUM_FILL else []
    waiting = (_json(os.path.join(root, WAITING)) or {}).get("waiting") or []
    context = context_block(pub)
    budget = MAX_PACK_CHARS - len(context)
    by_id = {n["id"]: n for n in notes + medium}
    md, meta, items, on_offer = "", {}, [], {}
    supplement = MEDIUM_MAX_CHARS if medium else 0
    for _ in range(8):
        items, on_offer = select(notes, day, shown, cited, budget)
        extra = []
        if supplement > 0:
            room = min(supplement, budget - _size(items, by_id))
            extra, more = select(medium, day, shown, cited, room, {k for ks in on_offer.values() for k in ks})
            items, on_offer = items + extra, {**on_offer, **more}
        ids = {int(i["_file"].split(".")[0]) for i in items}
        briefs = {f"{i}.json": {"bank": by_id[i]["bank"], "title": by_id[i]["title"], "tier": by_id[i]["tier"],
                                "brief": by_id[i]["brief"], "date": by_id[i]["note_date"]} for i in ids}
        md, meta = build_pack(items, briefs)
        if len(context) + len(md) <= MAX_PACK_CHARS:
            break
        # the ledger's own headings and cross-lists are not in the estimate.
        # MEDIUM gives way first: it never costs a HIGH note its place.
        over = len(context) + len(md) - MAX_PACK_CHARS
        if extra:
            supplement = int(_size(extra, by_id) - 1.1 * over)
            continue
        budget = int(budget * 0.97 * (MAX_PACK_CHARS - len(context)) / len(md))
    packed = {int(i["_file"].split(".")[0]) for i in items}
    book = accounting(notes, packed, on_offer, waiting, failed_ids(root), cited, shown)
    if MEDIUM_FILL:
        m = accounting(medium, packed, on_offer, [], set(), cited, shown)
        book["medium"] = {"notes": m["high_notes"], **{k: m[k] for k in ("packed", "deferred", "spent", "expired",
                                                                         "no_evidence")}}
    arrived_since = [n for n in by_id.values() if n["id"] in packed and not any(
        shown.get(i["_key"]) or i["_key"] in cited for i in n["items"])
        and _trading_days(n["arrived"], day) <= 1]
    unseen = sum(1 for i in items if not shown.get(i["_key"]))
    quiet = ""
    if not items:
        quiet = "no note has evidence left to offer"
    elif not arrived_since and (len(packed) < MIN_BACKLOG_NOTES or unseen < MIN_BACKLOG_ITEMS):
        quiet = f"nothing new arrived and the backlog is thin ({len(packed)} notes, {unseen} unseen items)"
    meta["note_items"] = {str(i): len(by_id[i]["items"]) for i in packed}
    meta["max_doc_id"] = max(packed) if packed else None
    meta["from_backlog"] = not arrived_since
    return {"quiet": quiet, "md": context + md, "meta": meta, "accounting": book, "notes": notes}


def context_block(pub: dict) -> str:
    """What the reader has already been told, for the editor to tell a
    repeat from a development. The text of the last editions as posted."""
    lines = []
    if pub.get("released"):
        lines += ["## ALREADY RELEASED (a forecast for one of these is history: never present it as open)", ""]
        lines += [f"- {x}" for x in pub["released"]] + [""]
    if pub.get("closes"):
        lines += ["## LATEST CLOSES (to test an older level against: never cite or print them)", ""]
        lines += [f"- {x}" for x in pub["closes"]] + [""]
    for r in pub.get("recent") or []:
        lines += [f"## ALREADY PUBLISHED on {r['date']} (not evidence: never cite it)", "", r["text"].strip(), ""]
    return "\n".join(lines) + ("\n" if lines else "")


def coverage(pack: dict, marked_md: str, max_briefs: int) -> dict[str, dict]:
    """What an edition used, per note: the items it was shown and the ones
    its POSTED themes cite. Written beside the edition, and applied by the
    worker only once the edition has been posted."""
    from scripts.omnipulse_body import _sections, _themes

    def cards_in(text: str) -> set[str]:
        return set(re.findall(r"\bc\d+\b", " ".join(re.findall(r"\[[^\]]*\]", text))))
    cites: set[str] = set()
    for name, body in _sections(marked_md).items():
        if re.fullmatch(r"(2\. )?THE MAIN EVENT", name):
            cites |= cards_in(body)
        elif re.fullmatch(r"(3\. )?BRIEFS", name):
            # themes past the cap are written and never posted
            for t in _themes(body)[:max_briefs]:
                cites |= cards_in(t)
    out: dict[str, dict] = {}
    for cid, c in (pack.get("cards") or {}).items():
        nid = str(c.get("file") or "").split(".")[0]
        if not c.get("key") or not nid.isdigit():
            continue
        rec = out.setdefault(nid, {"origin": c.get("tier"), "items": (pack.get("note_items") or {}).get(nid),
                                   "shown": [], "cited": []})
        rec["shown"].append(c["key"])
        if cid in cites:
            rec["cited"].append(c["key"])
    return out
