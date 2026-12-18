"""The rate the BoE, the ECB and the BoJ decided, read from each bank's own release.

On 2026-12-17 the pulse listed the BoE (7:00 AM ET) and ECB (8:15 AM ET)
decisions as released with only the forecasts: the calendar comes from
ForexFactory's weekly feed, which carries no actual values, and nothing
else filled them. That day the ECB raised its rates by 25 basis points.

Neither bank's rate series can fill the row on the morning of the
decision. The ECB's key-rate series records a new rate from the day it
takes effect, about a week later, and the BoE's database ends at the day
before. So the decided rate is read from the release:

- BoE: its news feed titles the decision ("Bank Rate maintained at 4% -
  December 2026 Monetary Policy Summary and Minutes"). The title alone
  gives the rate.
- ECB: the press feed titles it only "Monetary policy decisions". The
  release states the three rates in one sentence ("the interest rates on
  the deposit facility, the main refinancing operations and the marginal
  lending facility will be increased to 2.75%, 2.90% and 3.15%
  respectively"), which is read for the main refinancing rate, the rate
  ForexFactory's row ("Main Refinancing Rate") is about.

- BoJ (2026-12-18): its "what's new" feed lists the statement, titled
  "Statement on Monetary Policy" when the guideline is unchanged and
  "Change in the Guideline for Money Market Operations" when it changes,
  as a PDF. Its first point gives the guideline: "The Bank will encourage
  the uncollateralized overnight call rate to remain at around 1.5
  percent." The "(Reference)" copy of the same title is skipped. The
  December 2026 decision (a hike to 1.5%) had no figure on that morning's
  calendar row.

A release is used only when it was published on the row's own day (UTC:
the BoE and the ECB announce between 12:00 and 13:15 UTC, the BoJ about
03:00 UTC, which is the UTC day of ForexFactory's row). Anything that does not
read cleanly leaves the row as it was: an honest gap beats a wrong rate.
"""
from __future__ import annotations

import html
import logging
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

log = logging.getLogger(__name__)

BOE_FEED_URL = "https://www.bankofengland.co.uk/rss/news"
ECB_FEED_URL = "https://www.ecb.europa.eu/rss/press.html"
BOJ_FEED_URL = "https://www.boj.or.jp/en/rss/whatsnew.xml"
_BOJ_TITLES = {"statement on monetary policy",
               "change in the guideline for money market operations"}
# A single rate. The old "around 0 to 0.1 percent" range does not match.
_BOJ_RATE_RE = re.compile(
    r"encourage the uncollateralized overnight call rate to (?:remain|be) at around "
    r"(-?\d+(?:\.\d+)?) percent", re.I)
_TIMEOUT_S = 5
_FEED_TTL_S = 600

_FEEDS: dict = {}     # url -> (fetched_at monotonic, [(title, pub_utc_date, link)])
_DECIDED: dict = {}   # (bank, date_iso) -> rate, kept for the life of the process

_BOE_TITLE_RE = re.compile(
    r"^\s*Bank\s+rate\s+(maintained|held|kept|unchanged|increased|raised|reduced|cut|lowered)"
    r"\s+(?:at|to)\s+(\d+(?:\.\d+)?)\s*%", re.I)

_ECB_NAMES = {
    "deposit facility": "dfr",
    "main refinancing operations": "mro",
    "marginal lending facility": "mlf",
}
# FF row names (after news_data's renames) and the bank each one is.
_ROW_BANK = {
    "boe interest rate decision": "boe",
    "official bank rate": "boe",
    "ecb interest rate decision": "ecb",
    "main refinancing rate": "ecb",
    "boj interest rate decision": "boj",
    "boj policy rate": "boj",
}


def _get(url: str) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": "MarketPulseBot/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:
            return resp.read()
    except Exception as e:
        log.warning(f"central bank release fetch failed ({url}): {e}")
        return None


def _pub_date(raw: str | None) -> str | None:
    try:
        return parsedate_to_datetime(raw or "").astimezone(timezone.utc).date().isoformat()
    except (TypeError, ValueError):
        return None


def _feed(url: str) -> list[tuple[str, str | None, str]]:
    cached = _FEEDS.get(url)
    if cached and time.monotonic() - cached[0] < _FEED_TTL_S:
        return cached[1]
    raw = _get(url)
    if raw is None:
        return cached[1] if cached else []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        log.warning(f"central bank feed unreadable ({url}): {e}")
        return cached[1] if cached else []
    items = [((it.findtext("title") or "").strip(), _pub_date(it.findtext("pubDate")),
              (it.findtext("link") or "").strip()) for it in root.iter("item")]
    _FEEDS[url] = (time.monotonic(), items)
    return items


def boe_rate_from_title(title: str) -> float | None:
    m = _BOE_TITLE_RE.match(title or "")
    return float(m.group(2)) if m else None


def ecb_mro_from_release(page: str) -> float | None:
    """The main refinancing rate the release states, or None.

    Reads the sentence that names all three facilities and then gives
    three percentages after "will" (be increased to, be cut to, remain
    unchanged at). The facilities are matched to the figures in the order
    the sentence names them, since that order has changed over the years.
    """
    text = html.unescape(re.sub(r"<[^>]+>", " ", page or ""))
    text = re.sub(r"\s+", " ", text)
    for sentence in re.split(r"(?<=[a-z%)])\.\s+(?=[A-Z])", text):
        low = sentence.lower()
        if " will " not in low:
            continue
        where = {k: low.find(name) for name, k in _ECB_NAMES.items()}
        if min(where.values()) < 0:
            continue
        after = low[low.index(" will "):]
        figures = [float(x) for x in re.findall(r"(-?\d+(?:\.\d+)?)\s*%", after)[:3]]
        if len(figures) != 3 or max(where.values()) > low.index(" will "):
            continue
        order = sorted(where, key=where.get)
        rates = dict(zip(order, figures))
        # deposit < main refinancing < marginal lending, or it was misread
        if not rates["dfr"] < rates["mro"] < rates["mlf"]:
            continue
        return rates["mro"]
    return None


def boj_rate_from_statement(text: str) -> float | None:
    """The overnight call rate the BoJ's statement sets, or None."""
    m = _BOJ_RATE_RE.search(re.sub(r"\s+", " ", text or ""))
    return float(m.group(1)) if m else None


def _pdf_text(raw: bytes) -> str | None:
    try:
        import pymupdf
        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            # the guideline is in the first point, on the first page
            return doc[0].get_text() if len(doc) else ""
    except Exception as e:
        log.warning(f"BoJ statement PDF unreadable: {e}")
        return None


def decided_rate(bank: str, date_iso: str) -> float | None:
    """The rate `bank` ('boe', 'ecb' or 'boj') announced on `date_iso` (UTC), or None."""
    key = (bank, date_iso)
    if key in _DECIDED:
        return _DECIDED[key]
    rate = None
    if bank == "boe":
        for title, pub, _ in _feed(BOE_FEED_URL):
            if pub == date_iso and (r := boe_rate_from_title(title)) is not None:
                rate = r
                break
    elif bank == "ecb":
        for title, pub, link in _feed(ECB_FEED_URL):
            if pub == date_iso and title.lower().strip() == "monetary policy decisions" and link:
                page = _get(link)
                if page is not None:
                    rate = ecb_mro_from_release(page.decode("utf-8", "replace"))
                if rate is not None:
                    break
                log.warning(f"ECB decision release of {date_iso} found, rate not read: {link}")
    elif bank == "boj":
        # ForexFactory can date a "tentative" BoJ row on the day before the
        # UTC day of the announcement: a statement from the next day counts
        # too (meetings are six weeks apart).
        days = {date_iso, (date.fromisoformat(date_iso) + timedelta(days=1)).isoformat()}
        for title, pub, link in _feed(BOJ_FEED_URL):
            low = title.lower().strip()
            if pub not in days or not link or not low.startswith(tuple(_BOJ_TITLES)):
                continue
            raw = _get(link)
            text = _pdf_text(raw) if raw is not None else None
            if text is not None:
                rate = boj_rate_from_statement(text)
            if rate is not None:
                break
            log.warning(f"BoJ statement of {date_iso} found, rate not read: {link}")
    if rate is not None:
        _DECIDED[key] = rate
    return rate


def enrich_rows_with_cb_actuals(rows: list[dict], now: datetime | None = None) -> list[dict]:
    """Fill `actual` on past BoE, ECB and BoJ decision rows that have none
    (mutates + returns). Marks the row with `actual_source`."""
    now_iso = (now or datetime.utcnow()).strftime("%Y-%m-%dT%H:%M:%S")
    for row in rows:
        if row.get("actual") is not None:
            continue
        bank = _ROW_BANK.get((row.get("event") or "").strip().lower())
        t = row.get("time") or ""
        if not bank or not t or t > now_iso:
            continue
        try:
            rate = decided_rate(bank, t[:10])
        except Exception as e:  # a reader bug must not cost the calendar
            log.warning(f"central bank decision reader failed ({bank}, {t[:10]}): {e}")
            continue
        if rate is None:
            continue
        row["actual"] = rate
        row["unit"] = row.get("unit") or "%"
        row["actual_source"] = f"{bank}:release"
    return rows
