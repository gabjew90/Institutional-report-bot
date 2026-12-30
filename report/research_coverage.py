"""Which research the PUBLISHED pulses used (2026-12-15, owner approved).

The pulse had no record of what it had read. A note was "new" while its
upload time fell after the last pulse, so a note analysed after that
moment was never offered to any edition: 1,185 HIGH and MEDIUM notes from
10-13 to 11-16. The next morning the rest of the drop counted as old.

The editor writes a manifest beside each edition (`<date>.coverage.json`:
per note, the items it was shown and the ones the posted themes cite).
Writing an edition uses nothing. This module applies a manifest only once
the pulse carrying that edition has been posted, and tells the editor
which editions those were (`pilot/coverage/published.json`).

`reconcile` is the one entry point, and it compares two records that
already exist: the posted pulses (`daily_reports`) and the coverage rows.
It runs right after a post and every 15 minutes, so a worker that dies
between the two leaves nothing to repair by hand. It is safe to run any
number of times.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, timedelta

import db

log = logging.getLogger(__name__)

LOOK_BACK_DAYS = 30
RECENT_EDITIONS = 5          # a trading week of posted stories for both writers, to tell a repeat from a development
RELEASED_DAYS = 12
# The indexes desks write levels on. The editor tests an older note's level
# against them (2026-12-29: an edition was built on a week-old S&P level).
CLOSE_SYMBOLS = {"^GSPC": "S&P 500", "^NDX": "Nasdaq-100", "^VIX": "VIX", "^TNX": "10-year Treasury yield"}
CLOSE_SESSIONS = 5
_last_published: str | None = None
_closes_cache: tuple[str, list[str]] | None = None


def _paths() -> tuple[str, str]:
    from scripts.pilot_config import PILOT_BRANCH, PILOT_ROOT
    return PILOT_BRANCH, PILOT_ROOT


def _body(markdown: str) -> str:
    """The research part of a posted pulse: the MAIN EVENT and the BRIEFS,
    or the older single INSIGHTS section."""
    parts = re.split(r"(?m)^(?=## )", markdown or "")
    keep = [p.strip() for p in parts if re.match(r"## (?:\d+\. )?(?:THE MAIN EVENT|BRIEFS|INSIGHTS & ALPHA)", p)]
    return "\n\n".join(keep)


def record_edition(edition: str, manifest: dict) -> int:
    """Rows for one posted edition. Idempotent: the key is note and edition."""
    rows = []
    for nid, n in (manifest.get("notes") or {}).items():
        refs = {"shown": n.get("shown") or [], "cited": n.get("cited") or [], "items": n.get("items"),
                "origin": n.get("origin")}
        rows.append((int(nid), edition, "cited" if refs["cited"] else "shown", json.dumps(refs, separators=(",", ":"))))
    return db.record_research_coverage(rows)


def _released(today: date) -> list[str]:
    """The prints the bot posted lately, one line each with the release day."""
    try:
        from discord_bot.dated_facts import PRINT_NAMES
        from report.print_watch import recent_posts
        out = []
        for key, e in recent_posts((today + timedelta(days=1)).isoformat(), RELEASED_DAYS).items():
            head = " ".join(str(e.get("content") or PRINT_NAMES.get(key, key)).replace("@everyone", "").split())
            facts = "; ".join(str(x).strip(" -→") for x in (e.get("facts") or e.get("lines") or [])[:3])
            out.append(f"{e['day']}: {head}" + (f" ({facts[:260]})" if facts else ""))
        return sorted(out)
    except Exception as e:
        log.warning(f"research coverage: released prints unavailable: {type(e).__name__}: {e}")
        return []


def _closes(today: date) -> list[str]:
    """The last sessions' closes, one line an index. Read once a day: a day
    whose latest close is missing is tried again on the next run."""
    global _closes_cache
    day = today.isoformat()
    if _closes_cache and _closes_cache[0] == day:
        return _closes_cache[1]
    try:
        import world_context
        from report.market_data import fetch_price_history
        latest, out, whole = world_context.previous_trading_day(day), [], True
        for symbol, name in CLOSE_SYMBOLS.items():
            bars = fetch_price_history(symbol, (today - timedelta(days=14)).isoformat(), adjust=False) or []
            bars = [b for b in bars if b["date"] < day][-CLOSE_SESSIONS:]
            whole = whole and bool(bars) and bars[-1]["date"] == latest
            if bars:
                unit = "%" if symbol == "^TNX" else ""
                out.append(f"{name}: " + ", ".join(
                    f"{date.fromisoformat(b['date']):%a %b %d} {b['close']:,.2f}{unit}" for b in bars))
        if whole:
            _closes_cache = (day, out)
        return out
    except Exception as e:
        log.warning(f"research coverage: closes unavailable: {type(e).__name__}: {e}")
        return []


def published_record(reports: list[dict], editions: list[str], today: date) -> dict:
    """What the editor is told: the editions that were posted, and the
    research text of the last pulses, whoever wrote it."""
    recent = []
    for r in reports:                                # newest first
        text = _body(r["report_markdown"])
        if _body_source(r) == "light" or not text:
            continue
        recent.append({"date": r["report_date"], "text": text})
        if len(recent) == RECENT_EDITIONS:
            break
    return {"editions": sorted(editions), "recent": recent, "released": _released(today)}


def _body_source(report: dict) -> str:
    try:
        return str(json.loads(report["report_json"] or "{}").get("body_source") or "").strip()
    except ValueError:
        return ""


def reconcile(today: date | None = None) -> dict:
    """Bring the coverage rows up to the posted pulses, and publish the
    list for the editor when it changed. Never raises."""
    global _last_published
    from github_bridge import client as gh
    out = {"recorded": 0, "missing": [], "published": False}
    try:
        from zoneinfo import ZoneInfo
        from datetime import datetime
        today = today or datetime.now(ZoneInfo("America/New_York")).date()
        branch, root = _paths()
        reports = db.recent_daily_reports((today - timedelta(days=LOOK_BACK_DAYS)).isoformat())
        have = db.covered_editions()
        from scripts.pilot_evidence import START
        posted = sorted({r["report_date"] for r in reports
                         if _body_source(r) == "omnipulse" and r["report_date"] >= START})
        for ed in posted:
            if ed in have:
                continue
            raw = gh.get_file_text(f"{root}/shadow/{ed}.coverage.json", ref=branch)
            if not raw:
                # posted, and its manifest is not there (yet)
                out["missing"].append(ed)
                continue
            out["recorded"] += record_edition(ed, json.loads(raw))
            have.add(ed)
            log.info(f"research coverage: edition {ed} recorded")
        record = published_record(reports, [e for e in posted if e in have], today)
        body = json.dumps({**record, "closes": _closes(today)}, indent=0)
        path = f"{root}/coverage/published.json"
        if _last_published is None:
            _last_published = gh.get_file_text(path, ref=branch) or ""
        if body != _last_published:
            gh.put_file(path, body, f"coverage: {len(posted)} edition(s) posted", ref=branch)
            _last_published = body
            out["published"] = True
    except Exception as e:
        log.warning(f"research coverage: reconcile failed, next run repeats it: {type(e).__name__}: {e}")
        out["error"] = str(e)[:200]
    return out
