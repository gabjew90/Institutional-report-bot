"""Data layer for the daily calendar graphic — fetch, filter, rank,
truncate. Pure data: no drawing, no Discord. The renderer consumes the
CalendarDay this module builds.

Spec: docs/superpowers/specs/2026-08-15-daily-calendar-graphic-design.md
"""

import re
import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import db
from report import news_data
from world_context import FED_CHAIR

log = logging.getLogger(__name__)

_ET = ZoneInfo("America/New_York")
TOP_N = 15  # owner call 2026-08-20: 15 per session (was 20, then 10)

# Market cap (in $M) above which a name ALWAYS renders, even without a
# confirmed session and even when its implied move will not price.
#
# WHY (2026-09-01): the sheet renders at 00:00 UTC, the earliest and
# least-complete moment of Finnhub's day — it fills the `hour` field
# progressively, and Yahoo's chains are thin right at 8 PM ET. The
# confirmed-session and priced-move exclusions are correct for the
# junk tail, but applied at that hour they also dropped MongoDB,
# GitLab and others from the AMC column while the room was asking the
# bot who reports tonight (three separate times, 2026-09-01). Those
# names were confirmed and priceable hours later.
#
# A reader needs to know a major reports tonight even when the sheet
# cannot price it. Below the floor the exclusions stand as the owner
# set them.
MIN_CAP_ALWAYS_SHOW = 5_000  # $5B


@dataclass
class EconRow:
    time_et: str        # "8:30"
    event: str
    impact: str         # "high" | "medium" | "low"
    important: bool = False  # rendered bold (owner call 2026-09-02)


# Tier-1 names the pulse itself keys on (CLAUDE.md WHAT TO WATCH
# filter), so the sheet and the pulse agree on what "important" means.
_ECON_IMPORTANT_RE = re.compile(
    r"\b(?:CPI|PCE|PPI|GDP|ISM|FOMC|Fed(?:eral)?\s+Funds|Non-?farm|Nonfarm|NFP|Payrolls"
    r"|Unemployment\s+Rate|Retail\s+Sales|Powell|Warsh|Jobless\s+Claims|Unemployment\s+Claims"
    r"|Core\s+(?:CPI|PCE)|Average\s+Hourly\s+Earnings|Consumer\s+Confidence|Michigan)\b",
    re.IGNORECASE,
)
_ECON_UNIMPORTANT_RE = re.compile(
    r"\b(?:FOMC\s+Member|Fed\s+Governor|Speaks|Revised|Prelim|Final\s+(?:Services|Manufacturing)"
    r"|Natural\s+Gas|Crude\s+Oil|Challenger|Trade\s+Balance|Factory\s+Orders)\b",
    re.IGNORECASE,
)


# A Fed official speaking ("FOMC Member Waller Speaks", "Fed Vice Chair
# Jefferson Speaks", "Fed Governor Cook Testifies"): a person's title
# before the verb, so a scheduled release is never caught. Only the
# chair's appearances reach the sheet (owner call 2026-09-30): the week
# after a meeting the feed lists 6-8 member speeches a day, and the 10/1
# sheet was half Fed speakers with ISM buried among them. Stricter than
# the pulse, whose FED_SPEAKER_KEYWORDS also pass the predecessor.
_FED_SPEECH_RE = re.compile(
    r"\b(?:FOMC\s+Member|Fed(?:eral\s+Reserve)?\s+(?:Vice\s+Chair|Governor|President|Chair|Member))\b"
    r".*\b(?:Speaks|Testifies|Remarks|Speech)\b", re.IGNORECASE)
# The chair: by the configured name, or by the feed's own "Fed Chair"
# title, so a chair change that has not reached world_context.py yet
# does not drop the chair's speech.
_CHAIR_RE = re.compile(
    rf"\b{re.escape(FED_CHAIR)}\b|\bFed(?:eral\s+Reserve)?\s+Chair(?:man)?\b(?!\s+for\b)", re.IGNORECASE)
_VICE_CHAIR_RE = re.compile(r"\bVice\s+Chair", re.IGNORECASE)


def is_chair_event(event: str) -> bool:
    ev = event or ""
    if _VICE_CHAIR_RE.search(ev) and not re.search(rf"\b{re.escape(FED_CHAIR)}\b", ev, re.IGNORECASE):
        return False
    return bool(_CHAIR_RE.search(ev))


def is_non_chair_fed_speech(event: str) -> bool:
    return bool(_FED_SPEECH_RE.search(event or "")) and not is_chair_event(event)


def econ_is_important(event: str, impact: str) -> bool:
    """Bold on the sheet: a Tier-1 series by name, or anything the feed
    rates high impact. Fed member speeches, revisions and second prints
    stay regular even when their name contains a Tier-1 word ("FOMC
    Member Waller Speaks" is not the FOMC decision)."""
    ev = (event or "").strip()
    if _ECON_UNIMPORTANT_RE.search(ev) and not is_chair_event(ev):
        return False
    if (impact or "").lower() == "high":
        return True
    return bool(_ECON_IMPORTANT_RE.search(ev))


def time_12h(t: str) -> str:
    """'14:00' -> '2:00 PM', '8:30' -> '8:30 AM'. Anything else as is."""
    try:
        h, m = (int(x) for x in t.split(":"))
    except (ValueError, AttributeError):
        return t
    if not (0 <= h < 24 and 0 <= m < 60):
        return t
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


@dataclass
class EarnRow:
    symbol: str
    name: str
    cap_musd: float
    implied_move: float | None = None  # ATM straddle ±% into the print
    logo: bytes = b""             # render-ready PNG, b"" = none. Bytes,
    #                          not a URL: the renderer must never touch
    #                          the network.
    session_confirmed: bool = False  # False = Finnhub hour was blank/dmh —
    #                          drawn under "Time Not Confirmed" and left
    #                          out of the X caption (2026-12-30). Verified
    #                          2026-08-20: ~40-60% of rows are blank
    #                          even in final historical data, so the
    #                          flag is load-bearing, not cosmetic.
    important: bool = False  # rendered bold (owner call 2026-09-02)


# A company row is bold when it matters to this room's readers: the
# pulse's own major-ticker list, a mega-cap, or a name a bank actually
# wrote earnings content about in the last week (the desk coverage the
# owner asked about on 2026-09-02: explicit previews are ~1 per day
# across ~55 PDFs, so when one exists it should be visible).
EARN_IMPORTANT_CAP_MUSD = 50_000  # $50B
EARN_COVERAGE_DAYS = 7


def earn_is_important(symbol: str, cap_musd: float, covered: set | None) -> bool:
    sym = (symbol or "").upper()
    if sym in news_data._MAJOR_TICKERS:
        return True
    if (cap_musd or 0) >= EARN_IMPORTANT_CAP_MUSD:
        return True
    return bool(covered) and sym in covered


# --- industry events (conference sessions from the corpus) -------------
# Spec docs/superpowers/specs/2026-09-09-conference-sessions-from-corpus.md,
# owner approved 2026-09-10. Admission universe: NASDAQ-100 constituents,
# refreshed BY HAND after the annual December reconstitution. The index also
# changes during the year (ten joined in 2026), so a stale list costs a new
# entrant its row and lets a departed name keep one. As of 2026-12-21 this is
# a published list after the reconstitution, checked against an earlier list
# plus Nasdaq's announced changes: both give the same 101 symbols.
NDX_AS_OF = "2026-12-21"
NDX_TICKERS = frozenset("""
AAPL ABNB ADBE ADI ADP ADSK AEP ALAB AMAT AMD AMGN AMZN ANT APP ARM
ASML AVGO AXON BKNG BKR CCEP CDNS CEG CMCSA COST CPRT CRWD CSCO CSX CTAS
DASH DDOG EXC FANG FAST FER FTNT GEHC GILD GM GOOG GOOGL HLT HON HONA
IDXX INTC INTU ISRG KDP KLAC KMB LIN LITE LRCX MAR MDLN MDLZ MELI META
MNST MPWR MRNA MRVL MSFT MSTR MU NBIS NFLX NVDA NXPI ORLY PANW PAYX PCAR
PDD PEP PLTR PYPL QCOM REGN RKLB ROP ROST SBUX SHOP SNDK SNPS SPCX STX
TER TMUS TRI TSLA TTWO TXN VRTX WDAY WDC WMT XEL
""".split())
MAX_CONF_ROWS = 4   # a fifth conference on one day is an admission-list bug


@dataclass
class ConfRow:
    conference: str
    time_et: str | None            # "15:30" start of the first admitted slot; None = day-level
    tickers: list[str]             # admitted names, market-cap descending
    important: bool = False        # any admitted name on the major-ticker list
    slots: int = 0                 # admitted slots behind this row (for QC)
    # the sessions whose line names something that can carry news: the word
    # that says so, the first start among them and the companies in them
    catalyst: str = ""
    catalyst_time_et: str | None = None
    catalyst_tickers: list[str] = field(default_factory=list)


# Attendance is not a catalyst. The note's own line about the session, or the
# conference's name, has to name something that can carry news.
CATALYST_RE = re.compile(
    r"\bkeynotes?\b|\b(?:investor|analyst|capital markets|AI|battery|autonomy)\s+day\b|\bproduct (?:launch|event|unveil)"
    r"|\broadmap\b|\bguidance\b|\bstrateg(?:y|ic) update\b|\bPDUFA\b|\bAdComm\b", re.IGNORECASE)


def _hhmm_minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def build_conference_rows(sessions: list[dict], date_iso: str,
                          caps: dict | None = None) -> list[ConfRow]:
    """One row per conference per day from verified sessions: the
    admitted (NDX) tickers across every slot, ordered by market cap
    (owner call 2026-09-10), and the ET start of the earliest admitted
    slot. A conference with no admitted name produces no row. `caps` is
    {symbol: {"cap": musd}}; missing caps sort last, alphabetically."""
    from ai_analysis.conference_sessions import local_to_et_hhmm, tickers_for_conference
    by_conf: dict[str, dict] = {}
    for s in sessions or []:
        # Re-applied at read time (2026-09-14): sessions stored before
        # the extraction fix still carry tickers from a neighbouring
        # event on the same line (MSFT at a retail conference).
        own = tickers_for_conference([str(t).upper() for t in (s.get("tickers") or [])],
                                     s.get("anchor") or "", s.get("conference") or "")
        admitted = [t for t in own if t in NDX_TICKERS]
        if not admitted:
            continue
        key = " ".join(str(s.get("conference") or "").split()).lower()
        if not key:
            continue
        g = by_conf.setdefault(key, {"name": " ".join(str(s.get("conference")).split()),
                                     "tickers": [], "starts": [], "slots": 0,
                                     "word": "", "c_tickers": [], "c_starts": []})
        for t in admitted:
            t = str(t).upper()
            if t not in g["tickers"]:
                g["tickers"].append(t)
        et = local_to_et_hhmm(s.get("time_local") or "", s.get("tz") or "", date_iso)
        if et:
            g["starts"].append(et)
        g["slots"] += 1
        m = CATALYST_RE.search(f"{g['name']} {s.get('anchor') or ''}")
        if m:
            g["word"] = g["word"] or m.group(0).lower().removesuffix("s")
            named = [t for t in admitted if re.search(rf"\b{re.escape(t)}\b", s.get("anchor") or "")]
            g["c_tickers"] += [t for t in named or admitted if t not in g["c_tickers"]]
            if et:
                g["c_starts"].append(et)
    caps = caps or {}

    def _cap(sym: str) -> float:
        try:
            return float((caps.get(sym) or {}).get("cap") or 0)
        except Exception:
            return 0.0

    rows = []
    for g in by_conf.values():
        tickers = sorted(g["tickers"], key=lambda t: (-_cap(t), t))
        start = min(g["starts"], key=_hhmm_minutes) if g["starts"] else None
        rows.append(ConfRow(
            conference=g["name"], time_et=start, tickers=tickers,
            important=any(t in news_data._MAJOR_TICKERS for t in tickers),
            slots=g["slots"], catalyst=g["word"],
            catalyst_time_et=min(g["c_starts"], key=_hhmm_minutes) if g["c_starts"] else None,
            catalyst_tickers=sorted(g["c_tickers"], key=lambda t: (-_cap(t), t))))
    rows.sort(key=lambda r: (r.time_et is None,
                             _hhmm_minutes(r.time_et) if r.time_et else 0,
                             -len(r.tickers), r.conference.lower()))
    if len(rows) > MAX_CONF_ROWS:
        log.warning(f"calendar: {len(rows)} conferences on {date_iso}; "
                    f"showing {MAX_CONF_ROWS} (admission list too wide?)")
        rows = sorted(rows, key=lambda r: not r.catalyst)
    return rows[:MAX_CONF_ROWS]


@dataclass
class CalendarDay:
    date_iso: str
    weekday_label: str            # "THURSDAY 8/20"
    is_holiday: str | bool        # holiday name or False
    econ: list[EconRow] = field(default_factory=list)
    # stocks open, bond market closed (world_context.BOND_ONLY_CLOSURES)
    bond_closed: str = ""
    econ_available: bool = True   # False = FF feed down (vs quiet day)
    # True = the FF feed does not reach this date yet (Friday's sheet for
    # Monday): rows are FRED's scheduled majors only, and the sheet says so
    econ_partial: bool = False
    # why the econ rows are FRED majors only: "next_week" (past the FF
    # feed's week) or "feed_down" (FF unreachable for a date it covers).
    # "schedule_only": neither feed answered and the rows are the agencies'
    # own schedule, which lists the releases named in econ_schedule_names
    econ_partial_reason: str = ""
    econ_schedule_names: list[str] = field(default_factory=list)
    bmo: list[EarnRow] = field(default_factory=list)
    amc: list[EarnRow] = field(default_factory=list)
    earnings_available: bool = True
    dropped_bmo: int = 0
    dropped_amc: int = 0
    conferences: list[ConfRow] = field(default_factory=list)
    # Finnhub rows dropped because Nasdaq's calendar did not list the
    # symbol for this date (2026-09-14). Kept for QC, never rendered.
    date_unconfirmed: list[str] = field(default_factory=list)
    # Names Nasdaq lists for this date that Finnhub does not, added
    # above the cap floor (2026-09-16). Kept for QC.
    nasdaq_only_added: list[str] = field(default_factory=list)
    # Rows whose session came from Nasdaq (Finnhub blank or different).
    session_from_nasdaq: list[str] = field(default_factory=list)
    # Large names kept although Nasdaq lists them on no nearby date, and
    # the ones dropped because it lists them on another (symbol -> that
    # date). Kept for QC: the 2026-11-17 audit could not tell which rule
    # had let QXO onto the sheet.
    finnhub_only_kept: list[str] = field(default_factory=list)
    listed_elsewhere: dict = field(default_factory=dict)
    # Nasdaq-only names not added because Yahoo lists other report dates
    nasdaq_only_refused: dict = field(default_factory=dict)
    # Large Finnhub-only names dropped for the same reason (2026-12-30)
    finnhub_only_refused: dict = field(default_factory=dict)
    # False when Nasdaq did not answer, so Finnhub alone supplied the dates
    nasdaq_checked: bool = True


def _weekday_label(date_iso: str) -> str:
    d = datetime.strptime(date_iso, "%Y-%m-%d")
    return f"{d.strftime('%A').upper()} {d.month}/{d.day}"


def _to_et_hhmm(utc_iso: str) -> str:
    """'2026-08-20T12:30:00' (UTC) -> '8:30' ET, DST-correct."""
    dt = datetime.fromisoformat(utc_iso.replace("Z", ""))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    loc = dt.astimezone(_ET)
    return f"{loc.hour}:{loc.minute:02d}"


def _resolve_caps(symbols: list[str]) -> dict:
    """Cache-first market caps: hit symbol_market_cap, fetch only the
    misses from Finnhub (paced), upsert what came back.

    A failed lookup is stored as cap 0 so it is still cached, but
    get_market_caps expires failures by calendar day while successes
    keep the 7-day TTL. That split matters here specifically: this
    function feeds the earnings RANKING, so a cap of 0 does not read as
    "unknown", it reads as "smallest company on the sheet". Under the
    old shared 7-day TTL one transient Finnhub failure sorted a mega-cap
    below micro-caps and dropped it from the calendar for a week."""
    cached = db.get_market_caps(symbols)
    missing = [s for s in symbols if s not in cached]
    if missing:
        log.info(
            f"calendar: fetching {len(missing)} uncached caps "
            f"({len(cached)} cache hits)"
        )
        fetched = news_data.fetch_symbol_profiles(missing)
        db.upsert_market_caps(
            [(s, v["cap"], v["name"]) for s, v in fetched.items()]
        )
        cached.update(fetched)
    return cached


# Logo edge length in FINAL (post-downsample) pixels. The renderer
# supersamples 2x, so it scales this up itself. Stored at render size so
# the render path never resizes.
LOGO_PX = 22


def _downscale_logo(raw: bytes) -> bytes:
    """Square PNG of LOGO_PX*2 (supersample size), or b'' if unusable.

    Returns b'' rather than raising on anything malformed. A broken logo
    must degrade to no logo, never to a broken sheet -- the calendar
    posts unattended at 04:00 and nobody is watching it render.
    """
    import io
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw))
        im.load()
        side = LOGO_PX * 2
        # Flatten onto white: many Finnhub logos are transparent PNGs
        # drawn in near-black, invisible against a dark sheet. A white
        # tile reads as a favicon and matches how these appear
        # everywhere else.
        im = im.convert("RGBA")
        canvas = Image.new("RGBA", im.size, (255, 255, 255, 255))
        canvas.alpha_composite(im)
        canvas = canvas.convert("RGB")
        canvas.thumbnail((side, side), Image.LANCZOS)
        square = Image.new("RGB", (side, side), (255, 255, 255))
        square.paste(canvas, ((side - canvas.width) // 2,
                              (side - canvas.height) // 2))
        # Round the corners. A hard white square punches four bright
        # right angles into a dark sheet and reads as a rendering
        # artifact; a rounded tile reads as a favicon. Saved with alpha
        # so the corners take the sheet's own background rather than a
        # colour this module would have to know.
        from PIL import ImageDraw as _ID
        mask = Image.new("L", (side, side), 0)
        _ID.Draw(mask).rounded_rectangle(
            (0, 0, side - 1, side - 1), radius=max(2, side // 5), fill=255)
        square = square.convert("RGBA")
        square.putalpha(mask)
        buf = io.BytesIO()
        square.save(buf, "PNG")
        return buf.getvalue()
    except Exception as e:
        log.info(f"calendar: logo unusable, skipping ({e})")
        return b""


# Finnhub's profile logo is stale for a few names: PENG still carries
# Smart Global Holdings' SGH mark (2026-10-05 audit). These use the
# company's own site icon instead, fetched each render (only when the
# name is on the sheet) and never written to the logo cache, so removing
# an entry restores the Finnhub logo at once.
# Finnhub has no logo for HONA, spun out of Honeywell (2026-10-28 audit C2).
LOGO_DOMAIN_OVERRIDES = {"PENG": "penguinsolutions.com", "HONA": "honeywell.com"}
_FAVICON_URL = "https://www.google.com/s2/favicons?domain={domain}&sz=128"


def _resolve_logos(symbols: list[str], profiles: dict) -> dict:
    """symbol -> render-ready PNG bytes (b'' = no logo).

    Cache-first. `profiles` carries the logo URLs already returned by
    the cap fetch, so a symbol whose cap came from cache has no URL here
    and is simply skipped -- its logo is either already cached or will
    be picked up the next time its profile refreshes. Nothing about
    logos is worth an extra Finnhub call.

    Never raises: the calendar renders without logos rather than not at
    all.
    """
    if not symbols:
        return {}
    overridden = {s: LOGO_DOMAIN_OVERRIDES[s] for s in symbols if s in LOGO_DOMAIN_OVERRIDES}
    try:
        cached = db.get_symbol_logos([s for s in symbols if s not in overridden])
    except Exception as e:
        log.warning(f"calendar: logo cache read failed ({e})")
        return {}
    for sym, domain in overridden.items():
        raw = _http_bytes(_FAVICON_URL.format(domain=domain))
        cached[sym] = _downscale_logo(raw) if raw else b""

    # A name whose cap came from cache made no profile call this run,
    # so we know nothing about its logo. That used to mean "skip", and a
    # warm-cap name with no logo row stayed logo-less for as long as its
    # cap stayed cached: AVGO rendered bare on the 2026-09-02 sheet for
    # exactly this reason. Fetch profiles for JUST the shown names that
    # are missing both a cached logo and a fresh profile: bounded by the
    # sheet (at most 2 x TOP_N) and in practice a handful per night.
    unknown = [s for s in symbols
               if s not in cached and "logo" not in (profiles.get(s) or {})]
    if unknown:
        try:
            profiles = dict(profiles)
            profiles.update(news_data.fetch_symbol_profiles(unknown))
            log.info(f"calendar: fetched {len(unknown)} profile(s) for "
                     f"logo backfill: {', '.join(unknown)}")
        except Exception as e:
            log.warning(f"calendar: logo profile backfill failed ({e})")

    fetched: list[tuple] = []
    for sym in symbols:
        if sym in cached:
            continue
        entry = profiles.get(sym) or {}
        if "logo" not in entry:
            # This symbol's cap came from cache, so no profile call was
            # made this run and we learned nothing about its logo.
            # Absence of the KEY is the signal, not an empty value: an
            # empty value means Finnhub answered and has no logo, which
            # IS cacheable. Conflating the two would cache "no logo" for
            # every symbol with a warm cap.
            continue
        url = (entry.get("logo") or "").strip()
        if not url:
            fetched.append((sym, b""))
            cached[sym] = b""
            continue
        raw = _http_bytes(url)
        png = _downscale_logo(raw) if raw else b""
        fetched.append((sym, png))
        cached[sym] = png

    if fetched:
        try:
            db.upsert_symbol_logos(fetched)
        except Exception as e:
            log.warning(f"calendar: logo cache write failed ({e})")
        got = sum(1 for _, b in fetched if b)
        log.info(f"calendar: logos fetched {got}/{len(fetched)} "
                 f"({len(symbols) - len(fetched)} from cache)")
    return cached


def _http_bytes(url: str, timeout: int = 8) -> bytes:
    import urllib.request
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "omnibeta-calendar/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            # Cap the read: a logo is a few KB, and an unbounded read of
            # an unexpected URL is how a render job eats memory.
            return r.read(512 * 1024)
    except Exception as e:
        log.info(f"calendar: logo download failed for {url[:60]} ({e})")
        return b""


# Per-session fetch budget for the implied-move selection: how far past
# TOP_N the backfill may walk. Bounded because every attempt is a paced
# Yahoo chain fetch, and the deep tail of a cap-ranked pool is
# micro-caps that will fail the liquidity guards anyway — an unbounded
# walk spends minutes proving what the ranking already implied.
MOVE_FETCH_BUDGET_EXTRA = 10
_MOVE_PACE_S = 0.6


def _implied_move_fetch(sym: str, date_iso: str,
                        session: str = "amc") -> float | None:
    """One name's implied move. Module-level indirection so tests can
    patch it; the import stays lazy so a broken implied_move module
    degrades to None instead of breaking calendar_data at import."""
    from report.implied_move import implied_move_pct
    return implied_move_pct(sym, date_iso, session=session)


def _has_options(sym: str) -> bool:
    """Seam for tests. Only consulted for a cap-floor name whose
    straddle would not price; a name with no chain at all is dropped."""
    from report.implied_move import has_options_chain
    return has_options_chain(sym)


def _select_priced(ranked: list[str], date_iso: str,
                   always_keep: set | None = None,
                   session: str = "amc",
                   ) -> list[tuple[str, float]]:
    """First TOP_N names from the cap-ranked pool whose ATM straddle
    prices honestly, in rank order: [(symbol, move_pct), ...].

    A name whose chain cannot be priced (zero-bid leg, spread wider
    than the mid, no ATM put, no options at all) is SKIPPED and the
    next-ranked name takes its slot — owner call 2026-08-27, replacing
    the earlier render-a-dash behaviour. Attempts are capped at
    TOP_N + MOVE_FETCH_BUDGET_EXTRA per session.

    One bad symbol never aborts the walk, and every skip is logged by
    name — a row silently vanishing from the sheet must be explicable
    from the log.
    """
    import time as _time
    kept: list[tuple[str, float]] = []
    skipped: list[str] = []
    budget = TOP_N + MOVE_FETCH_BUDGET_EXTRA
    for i, sym in enumerate(ranked[:budget]):
        if len(kept) >= TOP_N:
            break
        if i > 0 and _MOVE_PACE_S:
            _time.sleep(_MOVE_PACE_S)
        try:
            mv = _implied_move_fetch(sym, date_iso, session)
        except Exception as e:
            log.info(f"calendar: implied move {sym} raised ({e}) — "
                     f"treated as unpriceable")
            mv = None
        if mv is None:
            # Above the cap floor the name renders anyway, with a dash
            # for the move — "this major reports tonight, unpriced" is
            # information; silently omitting it is not. But only if it
            # HAS listed options: the 2026-09-03 sheet carried PDI, a
            # $7.4B closed-end fund with no chain at all, on the floor
            # rule alone. No options, no row, whatever the cap.
            # `is not False`: a fetch failure (Yahoo down) is unknown, and
            # unknown keeps the dash; only a known empty chain drops.
            if sym in (always_keep or set()) and _has_options(sym) is not False:
                kept.append((sym, None))
                continue
            skipped.append(sym)
            continue
        kept.append((sym, mv))
    if skipped:
        log.info(
            f"calendar: dropped {len(skipped)} unpriceable name(s): "
            f"{', '.join(skipped)}")
    leftover = len(ranked) - min(len(ranked), TOP_N + MOVE_FETCH_BUDGET_EXTRA)
    if len(kept) < TOP_N and leftover > 0:
        log.info(
            f"calendar: fetch budget exhausted with {len(kept)}/{TOP_N} "
            f"kept — {leftover} ranked name(s) never attempted")
    return kept


def lineup_signature(day: CalendarDay) -> str:
    """Stable hash of what the sheet SHOWS: names, sessions, moves,
    econ rows, holiday state. The 7:30 AM refresh edits the posted
    sheet only when this changes (2026-09-01)."""
    import hashlib
    parts = [day.date_iso, str(day.is_holiday),
             str(day.earnings_available), str(day.econ_available),
             str(getattr(day, "econ_partial", False))]
    for lbl, rows in (("bmo", day.bmo), ("amc", day.amc)):
        for r in rows:
            parts.append(f"{lbl}:{r.symbol}:{r.implied_move}:{int(r.session_confirmed)}")
    for e in day.econ:
        parts.append(f"econ:{e.time_et}:{e.event}:{e.impact}")
    # Conference rows join the signature (spec 2026-09-09 §5.4): the
    # morning note that carries the day's agenda lands AFTER the 3 PM
    # sheet, and the refresh must see the lineup change.
    for c in day.conferences:
        parts.append(f"conf:{c.conference}:{c.time_et}:{','.join(c.tickers)}")
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]


def lineup_json(day: CalendarDay) -> str:
    """Everything the posted sheet carried, as JSON without the logo
    bytes: rows, sessions, implied moves, econ events, the feed flags
    and the QC lists. Stored with the post (calendar_posts.lineup_json,
    2026-10-02) so the quality audit can check the moves and sources of
    the sheet that actually went out, not a rebuild hours later."""
    import json
    from dataclasses import asdict

    data = asdict(day)
    for band in ("bmo", "amc"):
        for row in data.get(band) or []:
            row.pop("logo", None)
    return json.dumps(data, default=str)


def _econ_minutes(time_et: str) -> int | None:
    """"8:15" -> 495. None when the string is not a clock time."""
    try:
        h, m = time_et.split(":")
        return int(h) * 60 + int(m)
    except (AttributeError, ValueError):
        return None


# A feed can carry the same print twice a minute apart. Observed
# 2026-09-08 for the 09-09 sheet: "ADP Weekly Employment Change" at
# both 8:15 and 8:16, rendered as two rows on the posted calendar.
# Earnings have had a dedupe since the sheet shipped; econ never did.
_ECON_DUP_WINDOW_MIN = 5


def _dedupe_econ(rows: list[EconRow]) -> list[EconRow]:
    """Collapse the same event listed twice within a few minutes.

    Keyed on the event name, and deliberately NOT on the time: an exact
    (name, time) key leaves the 8:15/8:16 pair untouched, which is the
    shape that actually reaches the sheet. The window keeps a name that
    genuinely recurs later in the day (a second auction, a second
    speaker) as its own row. First occurrence wins; a duplicate that
    carries the higher impact upgrades the row it merges into, so a
    collapse never quietly downgrades a print.
    """
    out: list[EconRow] = []
    for r in rows:
        name = (r.event or "").strip().lower()
        mins = _econ_minutes(r.time_et)
        for kept in out:
            if (kept.event or "").strip().lower() != name:
                continue
            kmins = _econ_minutes(kept.time_et)
            if mins is None or kmins is None:
                if kept.time_et == r.time_et:
                    break
                continue
            if abs(mins - kmins) <= _ECON_DUP_WINDOW_MIN:
                if r.important and not kept.important:
                    kept.important = True
                    kept.impact = r.impact
                break
        else:
            out.append(r)
    return out


def cached_caps(symbols: list[str]) -> dict:
    """Market caps from the cache only, never the network: for /ask's
    slate, where a per-symbol profile fetch cost minutes (2026-10-18)."""
    return db.get_market_caps(symbols)


# A Finnhub row Nasdaq does not list is kept, flagged, when the company is
# this large: $1B+ of quarterly revenue expected, or a cached cap of $50B+.
_KEEP_REVENUE_EST = 1_000_000_000


def _too_big_to_drop(row: dict, caps: dict) -> bool:
    """`caps` is the cached cap lookup for the rows Nasdaq lacks. Finnhub's
    revenue estimate is in the company's home currency, so it decides only
    for a name with no cached cap (SpaceX, a new listing with no profile):
    with it, a mid-size yen or won reporter cleared $1B (code review
    2026-10-26)."""
    sym = (row.get("symbol") or "").strip()
    try:
        cap = float((caps.get(sym) or {}).get("cap") or 0)
    except (TypeError, ValueError):
        cap = 0.0
    if cap > 0:
        return cap >= EARN_IMPORTANT_CAP_MUSD
    try:
        return float(row.get("revenueEstimate") or 0) >= _KEEP_REVENUE_EST
    except (TypeError, ValueError):
        return False


def _nasdaq_rows_for(date_iso: str) -> dict | None:
    try:
        return news_data.fetch_nasdaq_earnings_rows(date_iso)
    except Exception as e:
        log.warning(f"calendar: Nasdaq date check unavailable ({e})")
        return None


# How far either side of a date Nasdaq's calendar is read for a large name
# it does not list on that date.
NEARBY_DAYS = 14
_NEARBY_TTL_PAST_S = 6 * 3600
_NEARBY_TTL_AHEAD_S = 600
# An unreadable or empty date is asked again soon: the fetch returns None
# for both, and a failed read must not stand for hours.
_NEARBY_TTL_NONE_S = 120
# The whole lookup gives up after this long. The dates still being read
# finish on their own and fill the cache for the next call.
_NEARBY_BUDGET_S = 8.0
# (the fetcher, date) -> (read at, rows). Keyed by the fetcher as well so a
# test's stand-in never reads rows another stand-in returned.
_nearby_cache: dict = {}
# One lookup at a time: a week's slate reconciles five dates at once, and
# their windows are nearly the same 20 dates.
_nearby_lock = threading.Lock()


def _nasdaq_rows_cached(date_iso: str) -> dict | None:
    import time
    fetch = news_data.fetch_nasdaq_earnings_rows
    key = (fetch, date_iso)
    now = time.time()
    hit = _nearby_cache.get(key)
    if hit:
        past = date_iso < datetime.now(timezone.utc).astimezone(_ET).date().isoformat()
        ttl = (_NEARBY_TTL_NONE_S if not hit[1] else
               _NEARBY_TTL_PAST_S if past else _NEARBY_TTL_AHEAD_S)
        if now - hit[0] < ttl:
            return hit[1]
    try:
        rows = fetch(date_iso)
    except Exception as e:
        log.warning(f"calendar: Nasdaq nearby-date read failed for {date_iso} ({e})")
        rows = None
    if len(_nearby_cache) > 400:
        _nearby_cache.clear()
    _nearby_cache[key] = (now, rows)
    return rows


def nasdaq_listed_elsewhere(date_iso: str, symbols: list[str]) -> dict[str, str]:
    """symbol -> the nearest other date Nasdaq's calendar lists it on, within
    NEARBY_DAYS either side of `date_iso`. A name with an entry is not
    "missing from Nasdaq yet": Nasdaq has it on another day, as scheduled
    there or as already reported there.

    2026-11-17 (audit run 12 C1, C2, A11; also ARM in run 8 and Brookfield
    in run 11): the rule that keeps a large Finnhub-only name looked at one
    date. The 11-17 sheet and its X post listed QXO, which had reported on
    11-12, the 11-16 sheet listed PDD (Nasdaq: 11-19) and the 11-17 sheet
    WSM (11-19). A date that cannot be read says nothing, so the name is
    then kept as before.

    Three requests at a time. From the worker the 20 dates read in 0.4 s
    and a request straight after was served (2026-11-17)."""
    from concurrent.futures import ThreadPoolExecutor, wait
    from datetime import date as _date, timedelta
    want = {s.strip().upper() for s in symbols or [] if s and s.strip()}
    try:
        day = _date.fromisoformat(date_iso)
    except ValueError:
        return {}
    if not want:
        return {}
    days = [day + timedelta(days=k) for k in range(-NEARBY_DAYS, NEARBY_DAYS + 1) if k]
    days = [d for d in days if d.weekday() < 5]
    days.sort(key=lambda d: abs((d - day).days))             # nearest first
    with _nearby_lock:
        pool = ThreadPoolExecutor(max_workers=3)
        try:
            futures = [pool.submit(_nasdaq_rows_cached, d.isoformat()) for d in days]
            wait(futures, timeout=_NEARBY_BUDGET_S)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
    found: dict[str, str] = {}
    for d, f in zip(days, futures):
        rows = f.result() if f.done() and not f.cancelled() else None
        for sym in want.intersection(rows or {}):
            found.setdefault(sym, d.isoformat())
    return found


# Yahoo's report dates, read for a name only Nasdaq lists on a date.
_YAHOO_DATES_TTL_S = 6 * 3600
_YAHOO_DATES_BUDGET_S = 6.0
_yahoo_dates_cache: dict = {}


def _session_of(clock: str) -> str:
    """'07:00' -> bmo, '16:05' -> amc. Midnight is Yahoo's blank."""
    return "" if clock == "00:00" or "09:30" <= clock < "16:00" else "bmo" if clock < "09:30" else "amc"


def _yahoo_dates_one(sym: str) -> dict[str, str] | None:
    import time
    hit = _yahoo_dates_cache.get(sym)
    if hit and time.time() - hit[0] < _YAHOO_DATES_TTL_S:
        return hit[1]
    try:
        import yfinance as yf
        df = yf.Ticker(sym.replace(".", "-")).get_earnings_dates(limit=4)    # BRK.B is BRK-B there
        dates = {str(i)[:10]: _session_of(str(i)[11:16]) for i in df.index} if df is not None else {}
    except Exception as e:
        log.info(f"calendar: Yahoo report dates unavailable for {sym} ({e})")
        return None
    if len(_yahoo_dates_cache) > 500:
        _yahoo_dates_cache.clear()
    _yahoo_dates_cache[sym] = (time.time(), dates)
    return dates


def yahoo_report_dates(symbols: list[str], budget_s: float = _YAHOO_DATES_BUDGET_S) -> dict[str, dict[str, str]]:
    """symbol -> the report dates Yahoo lists for it (recent and next, New
    York dates), each with its session ('bmo', 'amc' or ''), for the symbols Yahoo answered inside the time budget.

    2026-12-01 (audit runs 14 and 15): BHP was added to the 11-24 and 12-01
    sheets and their X posts as an after-the-close report from Nasdaq's
    calendar alone. BHP reports half-yearly, next in February 2027, and
    Yahoo lists that date."""
    import os
    from concurrent.futures import ThreadPoolExecutor, wait
    want = sorted({(s or "").strip().upper() for s in symbols or [] if (s or "").strip()})
    if not want or os.environ.get("CALENDAR_YAHOO_DATES_OFFLINE"):
        return {}
    pool = ThreadPoolExecutor(max_workers=4)
    try:
        futures = {s: pool.submit(_yahoo_dates_one, s) for s in want}
        wait(list(futures.values()), timeout=budget_s)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    out = {}
    for s, f in futures.items():
        res = f.result() if f.done() and not f.cancelled() else None
        if res:
            out[s] = res
    return out


def reconcile_earnings(date_iso: str, raw: list[dict], nasdaq_rows: dict | None,
                       resolve_caps, listed_elsewhere=None, report_dates=None) -> dict:
    """Finnhub's earnings rows for one date, checked against Nasdaq's.

    The one place the date, session and cap of an earnings row are decided.
    The calendar sheet and /ask's lookup_earnings_slate both call it; before
    2026-10-18 the slate tool read Finnhub alone and told the room GE, PM
    and Gilead reported on days they did not, and missed SpaceX (audit A2).

    `resolve_caps(symbols) -> {sym: {"cap", "name"}}` supplies caps for the
    symbols Nasdaq has no dollar cap for. `listed_elsewhere(date_iso,
    symbols) -> {SYM: date}` says which of the large names Nasdaq lacks for
    this date it lists on a nearby one (default `nasdaq_listed_elsewhere`).
    `report_dates(symbols) -> {SYM: {dates}}` is the third source for a name
    only one of the two lists (default `yahoo_report_dates`): one Yahoo lists
    with other dates and not this one is left out. Returns bmo / amc symbol
    lists, `confirmed` sessions, `caps`, and the QC lists."""
    out = {"date_unconfirmed": [], "nasdaq_only_added": [], "session_from_nasdaq": [],
           "finnhub_only_kept": [], "listed_elsewhere": {}, "nasdaq_only_refused": {},
           "finnhub_only_refused": {}}
    raw = list(raw or [])
    # Second source on the report DATE (2026-09-14, Cracker Barrel: Finnhub
    # kept a stale Monday date after the company announced 9/23). A row
    # survives only if Nasdaq also lists the symbol for this date. When
    # Nasdaq is down the sheet falls back to Finnhub alone, because a
    # missing second source is not evidence that a report moved.
    nasdaq_caps: dict[str, dict] = {}
    if nasdaq_rows:
        kept_raw, off, big_unconfirmed = [], [], []
        absent = [s for s in ((r.get("symbol") or "").strip() for r in raw)
                  if s and s.upper() not in nasdaq_rows]
        try:
            absent_caps = db.get_market_caps(absent) if absent else {}
        except Exception:
            absent_caps = {}
        for r in raw:
            sym = (r.get("symbol") or "").strip()
            if sym and sym.upper() not in nasdaq_rows:
                if _too_big_to_drop(r, absent_caps):
                    # A large company Nasdaq has not listed YET stays, flagged
                    # unconfirmed. SpaceX ($2T) was on Finnhub for 10/20 but
                    # reached Nasdaq's list only after the 3 PM sheet, so the
                    # sheet, its X post and /ask's slate all left it out
                    # (2026-10-26 audit A1/C1).
                    big_unconfirmed.append(sym)
                    kept_raw.append({**r, "_date_unconfirmed": True})
                else:
                    off.append(sym)
            else:
                kept_raw.append(r)
        if big_unconfirmed:
            # "Not listed yet" means on none of Nasdaq's nearby dates. A
            # name Nasdaq has on another day moved or already reported.
            try:
                moved = (listed_elsewhere or nasdaq_listed_elsewhere)(date_iso, big_unconfirmed) or {}
            except Exception as e:
                log.warning(f"calendar: nearby-date check failed for {date_iso} ({e})")
                moved = {}
            moved = {s: moved[s.upper()] for s in big_unconfirmed if s.upper() in moved}
            if moved:
                out["listed_elsewhere"] = dict(sorted(moved.items()))
                log.info(f"calendar: dropped for {date_iso}, Nasdaq lists them on another "
                         f"date: {out['listed_elsewhere']}")
                kept_raw = [r for r in kept_raw
                            if not (r.get("_date_unconfirmed")
                                    and (r.get("symbol") or "").strip() in moved)]
                big_unconfirmed = [s for s in big_unconfirmed if s not in moved]
                off.extend(moved)
        # The other direction (2026-09-16): a name Nasdaq lists that
        # Finnhub has on another date (General Mills, estimated 9/15 by
        # Finnhub, announced 9/23) never reached the sheet, because the
        # check only removes rows. A Nasdaq-only name at or above the cap
        # floor (on Nasdaq's own cap) is added with Nasdaq's session, and
        # Nasdaq's cap and name stand in when the profile fetch fails.
        have = {(r.get("symbol") or "").strip().upper() for r in kept_raw}
        candidates = [sym for sym, info in nasdaq_rows.items()
                      if sym not in have and float(info.get("cap") or 0) >= MIN_CAP_ALWAYS_SHOW]
        # A third source for a name only one of the two lists: Yahoo's report
        # dates, read once for both. Yahoo silent or unreachable: kept.
        ask = big_unconfirmed + candidates
        try:
            ydates = ((report_dates or yahoo_report_dates)(ask) or {}) if ask else {}
        except Exception as e:
            log.warning(f"calendar: Yahoo report-date check failed for {date_iso} ({e})")
            ydates = {}
        if big_unconfirmed:
            # A Finnhub-only name goes when Yahoo dates this report elsewhere:
            # Conagra went out on the 12-17 sheet and its X post from Finnhub
            # alone and reports January 6. Last quarter's date alone says
            # nothing about this one, so older dates are not read.
            since = (datetime.strptime(date_iso, "%Y-%m-%d") - timedelta(days=21)).strftime("%Y-%m-%d")
            refused = {}
            for s in big_unconfirmed:
                near = sorted(d for d in ydates.get(s.upper()) or () if d >= since)
                if near and date_iso not in near:
                    refused[s] = near[-1]
            if refused:
                out["finnhub_only_refused"] = refused
                log.info(f"calendar: Finnhub-only name(s) for {date_iso} dropped, Yahoo "
                         f"lists other report dates: {refused}")
                kept_raw = [r for r in kept_raw
                            if not (r.get("_date_unconfirmed")
                                    and (r.get("symbol") or "").strip() in refused)]
                big_unconfirmed = [s for s in big_unconfirmed if s not in refused]
                off.extend(refused)
        if off:
            out["date_unconfirmed"] = sorted(set(off))
            log.info(f"calendar: {len(off)} Finnhub row(s) for {date_iso} "
                     f"not on Nasdaq's calendar, dropped: {out['date_unconfirmed'][:20]}")
        if big_unconfirmed:
            out["finnhub_only_kept"] = sorted(set(big_unconfirmed))
            log.info(f"calendar: kept {out['finnhub_only_kept']} for {date_iso} "
                     "although Nasdaq does not list them yet (large companies)")
        raw = kept_raw
        added = []
        for sym, info in nasdaq_rows.items():
            if sym not in candidates:
                continue
            ys = ydates.get(sym)
            if ys and date_iso not in ys:
                out["nasdaq_only_refused"][sym] = sorted(ys)[-1]
                continue
            raw.append({"symbol": sym, "hour": info.get("hour") or ""})
            nasdaq_caps[sym] = {"cap": float(info.get("cap") or 0),
                                "name": info.get("name") or sym, "logo": ""}
            added.append(sym)
        if added:
            out["nasdaq_only_added"] = sorted(added)
            log.info(f"calendar: {len(added)} Nasdaq-only name(s) for {date_iso} "
                     f"added above the cap floor: {out['nasdaq_only_added']}")
        if out["nasdaq_only_refused"]:
            log.info(f"calendar: Nasdaq-only name(s) for {date_iso} not added, Yahoo "
                     f"lists other report dates: {out['nasdaq_only_refused']}")
    else:
        log.warning(f"calendar: Nasdaq date check skipped for {date_iso}; Finnhub dates unverified")

    bmo_syms, amc_syms = [], []
    confirmed: dict[str, bool] = {}
    # Finnhub can return a symbol more than once for one date (a revised
    # row, or the same name under two sessions). First row wins, or the
    # cap ranking puts the same company on consecutive lines.
    _seen: set[str] = set()
    for r in raw:
        sym = (r.get("symbol") or "").strip()
        if not sym or sym in _seen:
            continue
        _seen.add(sym)
        hour = (r.get("hour") or "").lower()
        # Nasdaq's session, when it has one, fills a blank Finnhub hour
        # and wins a conflict (2026-09-17: Darden, General Mills, Accenture).
        nq_hour = ((nasdaq_rows or {}).get(sym.upper()) or {}).get("hour") or ""
        if nq_hour and nq_hour != hour:
            if hour in ("bmo", "amc"):
                log.info(f"calendar: {sym} session {hour} (Finnhub) -> {nq_hour} (Nasdaq)")
            out["session_from_nasdaq"].append(sym)
            hour = nq_hour
        # blank / dmh (during market hours) land in AMC, flagged unconfirmed
        if hour == "bmo":
            bmo_syms.append(sym)
            confirmed[sym] = not r.get("_date_unconfirmed")
        else:
            amc_syms.append(sym)
            confirmed[sym] = hour == "amc" and not r.get("_date_unconfirmed")

    caps = resolve_caps(bmo_syms + amc_syms) or {}
    for sym, info in nasdaq_caps.items():
        if float((caps.get(sym) or {}).get("cap") or 0) <= 0:
            caps[sym] = info
    # Nasdaq's cap is in dollars; Finnhub's profile2 cap is in the company's
    # reporting currency. TSM ranked at 64,571,599 $M (Taiwan dollars), and
    # ERIC (Swedish kronor) and WIT (rupees) were bolded as $50B+ names
    # above SCHW (2026-10-18 audit C1). Nasdaq wins whenever it has one.
    for sym in bmo_syms + amc_syms:
        nq = (nasdaq_rows or {}).get(sym.upper()) or {}
        n_cap = float(nq.get("cap") or 0)
        if n_cap > 0:
            caps[sym] = {**(caps.get(sym) or {}), "cap": n_cap}
            caps[sym].setdefault("name", nq.get("name") or sym)
    # A large name kept without Nasdaq's confirmation ranks with the large
    # names even when no profile cap is available (Finnhub has no SPCX
    # profile): it was kept because it is big.
    for sym in out.get("finnhub_only_kept", []):
        if float((caps.get(sym) or {}).get("cap") or 0) <= 0:
            caps[sym] = {**(caps.get(sym) or {}), "cap": float(EARN_IMPORTANT_CAP_MUSD),
                         "cap_estimated": True}
            caps[sym].setdefault("name", sym)
    out.update({"bmo": bmo_syms, "amc": amc_syms, "confirmed": confirmed, "caps": caps,
                "nasdaq_checked": bool(nasdaq_rows)})
    return out


def one_class_per_company(ranked: list[str]) -> list[str]:
    """Keep the first (largest) share class of each company: GOOGL and GOOG,
    FOXA and FOX took two of the 15 slots (2026-10-30 audit C1). Companies are
    matched on the exchange's security name, never guessed from the symbol."""
    from discord_bot import listed_symbols
    seen: set[str] = set()
    out: list[str] = []
    for sym in ranked:
        try:
            name = listed_symbols.name(sym)
        except Exception:
            name = ""
        if name and name in seen:
            continue
        if name:
            seen.add(name)
        out.append(sym)
    return out


def build_calendar_day(date_iso: str, full: bool = False) -> CalendarDay:
    """Assemble everything the renderer needs for one session date.

    `full` returns every reconciled reporting company, with no implied move
    and no logo: report/calendar_post.py chooses from them and prices only
    the names it shows."""
    from world_context import bond_market_closed, is_us_market_holiday
    from report.implied_move import reset_chain_presence

    reset_chain_presence()
    day = CalendarDay(
        date_iso=date_iso,
        weekday_label=_weekday_label(date_iso),
        is_holiday=is_us_market_holiday(date_iso) or False,
        bond_closed=bond_market_closed(date_iso),
    )

    # --- economic events (FF; None = feed down, [] = quiet day) ---
    econ = news_data.fetch_us_econ_events_for_date(date_iso)
    # Friday's 3 PM sheet covers Monday, and the ForexFactory feed stops
    # at Saturday (next week's list lands on the weekend), so every
    # Monday sheet printed "no notable US releases" whatever was
    # scheduled (2026-09-25). Past the feed's reach, fill the majors
    # from FRED's schedule and mark the section partial.
    covers = news_data.ff_feed_covers(date_iso)
    if covers is False:
        econ = news_data.fetch_us_major_releases_from_fred(date_iso)
        day.econ_partial = True
        day.econ_partial_reason = "next_week"
    elif covers is None:
        # FF down (429s readily, 2026-09-26: the Monday 9/28 sheet shipped
        # "unavailable tonight"). FRED's majors beat an empty block.
        fred = news_data.fetch_us_major_releases_from_fred(date_iso)
        if fred is not None:
            econ = fred
            day.econ_partial = True
            day.econ_partial_reason = "feed_down"
    if econ is None:
        # Neither feed answered. The agencies' own release dates are in the
        # repository and need no request: the sheet lists those and says
        # which releases that covers (2026-12-13, audit run 17 C1: the
        # Monday sheet read "unavailable tonight" on three of five Fridays).
        sched = news_data.official_major_releases(date_iso)
        if sched is not None:
            econ, day.econ_schedule_names = sched
            day.econ_partial = True
            day.econ_partial_reason = "schedule_only"
    if econ is None:
        day.econ_available = False
    else:
        rows = sorted(econ, key=lambda e: e.get("time") or "")
        day.econ = _dedupe_econ([
            EconRow(
                time_et=_to_et_hhmm(e["time"]),
                event=(e.get("event") or "").strip(),
                impact=(e.get("impact") or "").lower(),
                important=econ_is_important(e.get("event") or "",
                                            e.get("impact") or ""),
            )
            for e in rows
            if e.get("time") and e.get("event")
            and not is_non_chair_fed_speech(e.get("event") or "")
        ])

    # --- industry events: verified conference sessions from the corpus
    # (spec 2026-09-09). Best-effort: no sessions, no band; a failure
    # here costs the band, never the sheet.
    try:
        sessions = db.conference_sessions_for_date(date_iso)
        if sessions:
            admitted = sorted({str(t).upper() for s in sessions
                               for t in (s.get("tickers") or [])
                               if str(t).upper() in NDX_TICKERS})
            conf_caps = _resolve_caps(admitted) if admitted else {}
            day.conferences = build_conference_rows(sessions, date_iso, conf_caps)
            if day.conferences:
                log.info(f"calendar: {len(day.conferences)} industry event row(s) for "
                         f"{date_iso} from {len(sessions)} verified session(s)")
    except Exception as e:
        log.warning(f"calendar: conference sessions unavailable ({e})")

    # --- earnings (holiday closed-card renders no earnings columns) ---
    if day.is_holiday:
        return day

    raw = news_data.fetch_earnings_calendar_all(date_iso)
    if raw is None:
        day.earnings_available = False
        return day

    rec = reconcile_earnings(date_iso, raw, _nasdaq_rows_for(date_iso), _resolve_caps)
    day.date_unconfirmed = rec["date_unconfirmed"]
    day.nasdaq_only_added = rec["nasdaq_only_added"]
    day.session_from_nasdaq = rec["session_from_nasdaq"]
    day.finnhub_only_kept = rec["finnhub_only_kept"]
    day.listed_elsewhere = rec["listed_elsewhere"]
    day.nasdaq_only_refused = rec["nasdaq_only_refused"]
    day.finnhub_only_refused = rec["finnhub_only_refused"]
    day.nasdaq_checked = rec.get("nasdaq_checked", True)
    bmo_syms, amc_syms = rec["bmo"], rec["amc"]
    confirmed, caps = rec["confirmed"], rec["caps"]

    # Names a bank wrote earnings content about recently (bold rows).
    # Best-effort: an empty set only costs the bold, never the sheet.
    try:
        covered = db.recently_covered_tickers(days=EARN_COVERAGE_DAYS)
    except Exception as e:
        log.warning(f"calendar: coverage lookup failed ({e})")
        covered = set()

    # A name earns its row by having an honestly-priceable implied move
    # (owner call 2026-08-27: the 8 dash rows on that sheet were all
    # illiquid tail names — zero-bid legs, spreads wider than the mid,
    # no ATM put — and the owner would rather not show them at all).
    # Walk each session's cap-ranked pool and keep the first TOP_N
    # names whose ATM straddle prices, backfilling past rank TOP_N
    # where needed, within a bounded fetch budget.
    def _rank(syms: list[str], session: str) -> tuple[list[EarnRow], int]:
        # Confirmed sessions only (owner call 2026-08-27, extending the
        # priced-move rule): a blank/dmh Finnhub hour meant the row
        # rendered under AFTER CLOSE with a * flag, which was honest but
        # noisy — 40-60% of raw rows lack an hour, skewing small-cap.
        # The owner would rather not show them. The unconfirmed names
        # still count toward "+N more", so the sheet stays honest about
        # what it is not showing.
        def _cap(sym: str) -> float:
            return float(caps.get(sym, {}).get("cap") or 0)

        # A name is a candidate when its session is confirmed OR it is
        # big enough to matter regardless (see MIN_CAP_ALWAYS_SHOW).
        ranked = one_class_per_company(sorted(
            (s for s in syms
             if confirmed.get(s) or _cap(s) >= MIN_CAP_ALWAYS_SHOW),
            key=lambda s: -_cap(s)
        ))
        kept = [(s, None) for s in sorted(syms, key=lambda s: -_cap(s))] if full else _select_priced(
            ranked, date_iso,
            always_keep={s for s in ranked
                         if _cap(s) >= MIN_CAP_ALWAYS_SHOW},
            session=session)
        if not kept and ranked:
            # WHOLESALE failure — Yahoo down, module broken (the
            # 2026-08-27 numpy/LD_LIBRARY_PATH incident), or a session
            # of pure micro-caps. An empty earnings column under a
            # "Before Open" band claims nobody reports tomorrow, which
            # is a lie; the old dash rows only claimed we couldn't
            # price them. Degrade to the dashes, never to the lie.
            log.warning(
                f"calendar: 0/{len(ranked)} names priced an implied "
                f"move — falling back to unpriced top-{TOP_N} rows")
            # This branch is for Yahoo being DOWN, when chain presence
            # is unknown (None) and every name keeps its dash. A name
            # Yahoo positively answered for stays subject to the floor
            # rule: $5B+ renders unpriced, below the floor it needs a
            # priced straddle and it did not get one. 2026-09-04 was a
            # six-name micro-cap Friday; the old `is not False` put
            # KNOP ($390M) on the sheet alone with a dash, which is the
            # PDI defect again on a day the honest column is empty.
            kept = [(s, None) for s in ranked[:TOP_N]
                    if _has_options(s) is None
                    or (_has_options(s) and _cap(s) >= MIN_CAP_ALWAYS_SHOW)]
        rows = [
            EarnRow(
                symbol=s,
                name=str(caps.get(s, {}).get("name") or s),
                cap_musd=float(caps.get(s, {}).get("cap") or 0),
                session_confirmed=confirmed.get(s, False),
                implied_move=mv,
                important=earn_is_important(
                    s, float(caps.get(s, {}).get("cap") or 0), covered),
            )
            for s, mv in kept
        ]
        return rows, max(0, len(syms) - len(rows))

    day.bmo, day.dropped_bmo = _rank(bmo_syms, "bmo")
    day.amc, day.dropped_amc = _rank(amc_syms, "amc")

    if full:
        return day
    # Logos for the names that actually made the sheet. Resolved AFTER
    # selection so an excluded name costs no artwork fetch. Cache-first
    # and best-effort: a sheet with no logos is fine, a sheet that
    # failed to render is not.
    try:
        shown = [r.symbol for r in day.bmo + day.amc]
        logos = _resolve_logos(shown, caps)
        for r in day.bmo + day.amc:
            r.logo = logos.get(r.symbol) or b""
    except Exception as e:
        log.warning(f"calendar: logos unavailable ({e})")
    return day
