"""Calendar data-layer correctness.

Two bugs, both of which put a WRONG sheet in front of readers rather
than a visibly broken one:

1. A failed Finnhub market-cap lookup cached as cap 0 under the SAME
   7-day TTL as a success. The calendar ranks earnings by cap, so one
   transient failure sorted a mega-cap below micro-caps and dropped it
   from the sheet for a week.

2. Econ events were filtered by the UTC date string prefix. The feed
   stamps UTC and the sheet is an ET document, so an 8 PM ET event
   (00:00 UTC next day) filed under tomorrow and rendered as "20:00" —
   right time, wrong day.
"""
import sys

import db
from report.news_data import _et_date


# ---------------------------------------------------------------- caps

def _write_cap(symbol: str, cap: float, name: str, age_days: int) -> None:
    """Write a cache row with a controlled age. Bypasses upsert, which
    always stamps now()."""
    conn = db.get_connection()
    conn.execute("CREATE TABLE IF NOT EXISTS symbol_market_cap ("
                 "symbol TEXT PRIMARY KEY, market_cap_musd REAL, "
                 "name TEXT, fetched_at TEXT NOT NULL "
                 "DEFAULT (datetime('now')))")
    conn.execute(
        "INSERT OR REPLACE INTO symbol_market_cap "
        "(symbol, market_cap_musd, name, fetched_at) "
        "VALUES (?, ?, ?, datetime('now', ?))",
        (symbol, cap, name, f"-{age_days} days"))
    conn.commit()


def test_failed_lookup_from_yesterday_refetches():
    """THE BUG. A cap-0 row written yesterday must NOT be served, so
    _resolve_caps counts it a miss and refetches tonight."""
    _write_cap("FAILSYM", 0, "FAILSYM", age_days=1)
    got = db.get_market_caps(["FAILSYM"])
    assert "FAILSYM" not in got, (
        f"a failed lookup from yesterday was served from cache: {got}. "
        "That is the week-long benching bug.")


def test_failed_lookup_from_today_is_still_cached():
    """The failure row still earns a TTL — it just earns a 1-day one.
    Without this the retry loop runs hot within the same evening."""
    _write_cap("FRESHFAIL", 0, "FRESHFAIL", age_days=0)
    assert "FRESHFAIL" in db.get_market_caps(["FRESHFAIL"])


def test_successful_lookup_keeps_the_seven_day_ttl():
    """The fix must not shorten the success TTL — that would restore
    the nightly Finnhub hammering the cache exists to prevent."""
    _write_cap("GOODSYM", 3_000_000.0, "Good Corp", age_days=3)
    got = db.get_market_caps(["GOODSYM"])
    assert "GOODSYM" in got, "a 3-day-old SUCCESS must still be cached"
    assert got["GOODSYM"]["cap"] == 3_000_000.0


def test_success_older_than_ttl_is_dropped():
    _write_cap("STALESYM", 3_000_000.0, "Stale Corp", age_days=9)
    assert "STALESYM" not in db.get_market_caps(["STALESYM"])


def test_null_cap_is_treated_as_a_failure_not_a_success():
    """COALESCE guard: a NULL cap is a failed lookup, not a huge one."""
    _write_cap("NULLSYM", None, "Null Corp", age_days=3)
    assert "NULLSYM" not in db.get_market_caps(["NULLSYM"]), (
        "a NULL cap from 3 days ago took the SUCCESS branch")


def test_failure_expires_by_calendar_day_not_elapsed_hours():
    """The nightly job runs on a ~24h cadence, so an elapsed-time cutoff
    of exactly 1 day lands every real retry ON the boundary, where `>=`
    keeps the stale failure. This is that exact case and it must expire.
    It failed before the query moved to date() comparison."""
    _write_cap("EDGEFAIL", 0, "EDGEFAIL", age_days=1)
    assert "EDGEFAIL" not in db.get_market_caps(["EDGEFAIL"])


# ------------------------------------------------ earnings assembly

def _build_with(raw_rows, econ_rows=(), moves=None, caps=None, no_chain=None, covered=None,
                chain_unknown=False, nasdaq=None, ff_covers=True, fred_rows=()):
    """Run build_calendar_day against canned feed rows. Patches every
    network boundary and restores them, so nothing here touches
    Finnhub, ForexFactory, or Yahoo.

    `moves`: dict symbol -> implied move for the patched fetch. Default
    prices EVERY symbol at 5.0 so assembly tests stay about assembly;
    pass a dict (possibly empty) to control who prices.
    `chain_unknown`: Yahoo is down, chain presence is None for every
    name. This is the only state that triggers the wholesale fallback
    (2026-09-03): a name Yahoo answered for but could not price stays
    subject to the cap floor, so a micro-cap day renders empty rather
    than as one dash row (KNOP, 2026-09-04)."""
    from report import calendar_data as cd
    from report import news_data as nd

    orig_earn = nd.fetch_earnings_calendar_all
    orig_nasdaq = nd.fetch_nasdaq_earnings_rows
    orig_econ = nd.fetch_us_econ_events_for_date
    orig_covers = nd.ff_feed_covers
    orig_fred = nd.fetch_us_major_releases_from_fred
    orig_caps = cd._resolve_caps
    orig_move = cd._implied_move_fetch
    orig_pace = cd._MOVE_PACE_S
    try:
        nd.fetch_earnings_calendar_all = lambda d: list(raw_rows)
        nd.fetch_us_econ_events_for_date = lambda d: list(econ_rows)
        # the FF week's reach (2026-09-25): True keeps every existing
        # test on the FF rows it supplies, and nothing touches the network
        nd.ff_feed_covers = lambda d: ff_covers
        nd.fetch_us_major_releases_from_fred = lambda d: (None if fred_rows is None else list(fred_rows))
        # second-source date check (2026-09-14): None = Nasdaq
        # unavailable, so existing tests keep Finnhub's rows as given
        nd.fetch_nasdaq_earnings_rows = lambda d: (
            None if nasdaq is None else
            {s: dict(v) for s, v in nasdaq.items()} if isinstance(nasdaq, dict) else
            {s: {'hour': '', 'cap': 0.0} for s in nasdaq})
        # every symbol resolves to a distinct descending cap so ranking
        # is deterministic and never hits the network
        # Default caps sit BELOW MIN_CAP_ALWAYS_SHOW so the tier
        # rules under test are the session/move ones; pass `caps` to
        # exercise the cap floor.
        cd._resolve_caps = (lambda syms: dict(caps)) if caps else (
            lambda syms: {
                s: {"cap": 1000.0 - i, "name": f"{s} Inc"}
                for i, s in enumerate(dict.fromkeys(syms))
            })
        cd._implied_move_fetch = (lambda s, d, session=None: 5.0) if moves is None else (
            lambda s, d, session=None: moves.get(s))
        cd._MOVE_PACE_S = 0
        # every name has a chain unless a test says otherwise (2026-09-02)
        orig_has = cd._has_options
        cd._has_options = (lambda s: None) if chain_unknown else (
            lambda s: s not in (no_chain or set()))
        # desk coverage for bold rows: empty unless a test supplies it
        orig_cov = db.recently_covered_tickers
        db.recently_covered_tickers = lambda days=7: set(covered or ())
        return cd.build_calendar_day("2026-08-27")
    finally:
        nd.fetch_earnings_calendar_all = orig_earn
        nd.fetch_us_econ_events_for_date = orig_econ
        nd.ff_feed_covers = orig_covers
        nd.fetch_us_major_releases_from_fred = orig_fred
        cd._resolve_caps = orig_caps
        cd._implied_move_fetch = orig_move
        cd._MOVE_PACE_S = orig_pace
        cd._has_options = orig_has
        db.recently_covered_tickers = orig_cov
        nd.fetch_nasdaq_earnings_rows = orig_nasdaq


def test_duplicate_symbol_appears_once():
    """Finnhub can return one symbol twice for a date. Ranking is by
    cap, so the two copies sort ADJACENT and the sheet shows the same
    company on consecutive lines."""
    day = _build_with([
        {"symbol": "AAPL", "hour": "amc"},
        {"symbol": "AAPL", "hour": "amc"},
        {"symbol": "MSFT", "hour": "amc"},
    ])
    syms = [r.symbol for r in day.amc]
    assert syms.count("AAPL") == 1, f"AAPL rendered twice: {syms}"
    assert "MSFT" in syms


def test_duplicate_across_sessions_keeps_first_row():
    """A symbol listed under BOTH sessions must not appear on both
    halves of the sheet. First row wins."""
    day = _build_with([
        {"symbol": "NVDA", "hour": "bmo"},
        {"symbol": "NVDA", "hour": "amc"},
    ])
    assert [r.symbol for r in day.bmo] == ["NVDA"]
    assert [r.symbol for r in day.amc] == []


def test_blank_hour_is_excluded_but_counted():
    """Owner call 2026-08-27: a name whose session Finnhub cannot
    confirm (blank/dmh hour) does not render at all — it used to show
    under AFTER CLOSE with a * flag. It still counts toward "+N more"
    so the sheet stays honest about what it is not showing."""
    day = _build_with([{"symbol": "XYZ", "hour": ""},
                       {"symbol": "OK", "hour": "amc"}],
                      moves={"OK": 4.0})
    assert [r.symbol for r in day.amc] == ["OK"]
    assert day.dropped_amc == 1


def test_dmh_hour_is_excluded_too():
    day = _build_with([{"symbol": "MIDDAY", "hour": "dmh"}])
    assert day.amc == []
    assert day.dropped_amc == 1


def test_bmo_is_confirmed():
    day = _build_with([{"symbol": "XYZ", "hour": "bmo"}])
    assert day.bmo[0].session_confirmed is True


# ------------------------------------ implied-move selection (owner
# call 2026-08-27: a name earns its row by pricing an honest implied
# move; unpriceable names are dropped, not dashed)

def test_unpriceable_name_is_dropped_and_backfilled():
    """The 8/27 incident shape: illiquid names between liquid ones. The
    unpriceable one vanishes and the next-ranked name takes its slot."""
    from report import calendar_data as cd
    orig = cd.TOP_N
    try:
        cd.TOP_N = 2
        day = _build_with(
            [{"symbol": s, "hour": "amc"} for s in
             ("BIG", "ILLIQUID", "NEXT")],
            moves={"BIG": 5.0, "NEXT": 3.0},   # ILLIQUID -> None
        )
    finally:
        cd.TOP_N = orig
    assert [r.symbol for r in day.amc] == ["BIG", "NEXT"]
    assert [r.implied_move for r in day.amc] == [5.0, 3.0]
    # the dropped name counts toward "+N more" so the sheet stays
    # honest about coverage
    assert day.dropped_amc == 1


def test_every_shown_row_has_a_move():
    """The rule itself: when at least one name prices, nothing dashless
    reaches the sheet."""
    day = _build_with(
        [{"symbol": s, "hour": "bmo"} for s in ("AA", "BB", "CC")],
        moves={"AA": 4.2},
    )
    assert [r.symbol for r in day.bmo] == ["AA"]
    assert all(r.implied_move is not None for r in day.bmo)
    assert day.dropped_bmo == 2


def test_wholesale_move_failure_falls_back_to_dashes():
    """Yahoo down / module broken (the numpy incident): every fetch
    returns None. An EMPTY earnings column would claim nobody reports
    tomorrow — a lie. The dashes only claim we couldn't price them, so
    that is the degradation."""
    day = _build_with(
        [{"symbol": s, "hour": "amc"} for s in ("AA", "BB")],
        moves={}, chain_unknown=True,
    )
    assert [r.symbol for r in day.amc] == ["AA", "BB"]
    assert all(r.implied_move is None for r in day.amc)


def test_micro_cap_day_that_yahoo_answered_renders_empty():
    """2026-09-04: Finnhub listed six micro-caps, Yahoo answered for all
    of them and none priced a straddle. That is not Yahoo down, so the
    fallback must not put KNOP ($390M) on the sheet alone with a dash.
    Below the floor a name needs a priced straddle; above it a name
    with a chain renders unpriced."""
    day = _build_with(
        [{"symbol": s, "hour": "bmo"} for s in ("KNOP", "BIGCO")],
        moves={},
        caps={"KNOP": {"cap": 390.0, "name": "Knot"}, "BIGCO": {"cap": 60_000.0, "name": "Big"}},
    )
    assert [r.symbol for r in day.bmo] == ["BIGCO"]
    assert day.bmo[0].implied_move is None


def test_selection_respects_the_fetch_budget():
    """The walk must stop at TOP_N + MOVE_FETCH_BUDGET_EXTRA attempts,
    or one all-illiquid tail turns the nightly render into an unbounded
    Yahoo crawl."""
    from report import calendar_data as cd
    calls = []
    orig_move, orig_pace = cd._implied_move_fetch, cd._MOVE_PACE_S
    try:
        cd._implied_move_fetch = lambda s, d, session=None: calls.append(s)  # None
        cd._MOVE_PACE_S = 0
        pool = [f"S{i:02d}" for i in range(cd.TOP_N * 4)]
        kept = cd._select_priced(pool, "2026-08-27")
    finally:
        cd._implied_move_fetch, cd._MOVE_PACE_S = orig_move, orig_pace
    assert kept == []
    assert len(calls) == cd.TOP_N + cd.MOVE_FETCH_BUDGET_EXTRA


def test_selection_stops_once_top_n_priced():
    """No fetch is spent past the point the sheet is full."""
    from report import calendar_data as cd
    calls = []
    orig_move, orig_pace = cd._implied_move_fetch, cd._MOVE_PACE_S
    try:
        cd._implied_move_fetch = (
            lambda s, d, session=None: (calls.append(s), 5.0)[1])
        cd._MOVE_PACE_S = 0
        pool = [f"S{i:02d}" for i in range(cd.TOP_N * 4)]
        kept = cd._select_priced(pool, "2026-08-27")
    finally:
        cd._implied_move_fetch, cd._MOVE_PACE_S = orig_move, orig_pace
    assert len(kept) == cd.TOP_N
    assert len(calls) == cd.TOP_N


def test_a_raising_fetch_is_an_unpriceable_name_not_a_crash():
    from report import calendar_data as cd
    orig_move, orig_pace = cd._implied_move_fetch, cd._MOVE_PACE_S

    def boom(s, d, session=None):
        if s == "BAD":
            raise RuntimeError("chain fetch exploded")
        return 4.0
    try:
        cd._implied_move_fetch = boom
        cd._MOVE_PACE_S = 0
        kept = cd._select_priced(["BAD", "GOOD"], "2026-08-27")
    finally:
        cd._implied_move_fetch, cd._MOVE_PACE_S = orig_move, orig_pace
    assert kept == [("GOOD", 4.0)]


# ------------------------------------------------------ destination

def test_calendar_channel_fallback_is_the_pulse_channels():
    """An UNSET CALENDAR_CHANNEL_IDS must resolve to DISCORD_CHANNEL_ID.
    A new routing setting that defaults to "post nowhere" silently kills
    the daily sheet on every deploy that has not set the new var yet."""
    from config import settings
    resolved = (settings.calendar_channel_ids or "").strip() or (
        settings.discord_channel_id or "").strip()
    assert resolved == (settings.discord_channel_id or "").strip()


def test_calendar_channel_override_wins_when_set():
    from config import settings
    override = "123,456"
    resolved = (override or "").strip() or (
        settings.discord_channel_id or "").strip()
    assert resolved == "123,456"


# ------------------------------------------------------------ ET dates

def test_evening_et_event_files_under_its_et_date():
    """00:30 UTC on the 27th is 8:30 PM ET on the 26th."""
    assert _et_date("2026-08-27T00:30:00") == "2026-08-26"


def test_midnight_utc_boundary():
    assert _et_date("2026-08-27T00:00:00") == "2026-08-26"


def test_morning_et_event_keeps_its_date():
    """12:30 UTC is 8:30 AM ET — same calendar day, the common case."""
    assert _et_date("2026-08-26T12:30:00") == "2026-08-26"


def test_late_et_evening_still_previous_day():
    """03:59 UTC is 11:59 PM ET the day before."""
    assert _et_date("2026-08-27T03:59:00") == "2026-08-26"


def test_est_and_edt_both_handled():
    """January is EST (UTC-5), August is EDT (UTC-4). A hardcoded offset
    gets one of these wrong."""
    assert _et_date("2026-01-27T04:30:00") == "2026-01-26"   # EST -5
    assert _et_date("2026-01-27T05:30:00") == "2026-01-27"
    assert _et_date("2026-08-27T03:30:00") == "2026-08-26"   # EDT -4
    assert _et_date("2026-08-27T04:30:00") == "2026-08-27"


def test_z_suffix_parses():
    assert _et_date("2026-08-27T00:30:00Z") == "2026-08-26"


def test_filter_routes_evening_event_to_its_et_date():
    """Through the REAL filter, not just the helper.

    The helper tests above all passed while `_et_date` sat unused and
    the filter still did a UTC prefix match -- they tested a function,
    not the behaviour. This one patches the feed and asserts on what
    fetch_us_econ_events_for_date actually returns.
    """
    from report import news_data as nd

    feed = [
        # 8:30 PM ET on the 26th, stamped 00:30 UTC on the 27th
        {"country": "US", "time": "2026-08-27T00:30:00",
         "event": "Fed Speaker", "impact": "high"},
        # 8:30 AM ET on the 27th
        {"country": "US", "time": "2026-08-27T12:30:00",
         "event": "Jobless Claims", "impact": "medium"},
        # not US
        {"country": "EUR", "time": "2026-08-27T12:30:00",
         "event": "ECB Speaker", "impact": "high"},
    ]
    orig = nd._fetch_ff_economic_events
    try:
        nd._fetch_ff_economic_events = lambda: list(feed)
        got_26 = nd.fetch_us_econ_events_for_date("2026-08-26")
        got_27 = nd.fetch_us_econ_events_for_date("2026-08-27")
    finally:
        nd._fetch_ff_economic_events = orig

    names_26 = [e["event"] for e in got_26]
    names_27 = [e["event"] for e in got_27]
    assert names_26 == ["Fed Speaker"], (
        f"the 8 PM ET event belongs on the 26th, got {names_26}")
    assert names_27 == ["Jobless Claims"], (
        f"the 8 PM ET event leaked onto the 27th, got {names_27}")


def test_filter_keeps_the_us_only_rule():
    from report import news_data as nd
    feed = [{"country": "GBP", "time": "2026-08-27T12:30:00",
             "event": "BOE Speaker", "impact": "high"}]
    orig = nd._fetch_ff_economic_events
    try:
        nd._fetch_ff_economic_events = lambda: list(feed)
        assert nd.fetch_us_econ_events_for_date("2026-08-27") == []
    finally:
        nd._fetch_ff_economic_events = orig


def test_unparseable_stamp_falls_back_to_prefix():
    """Garbage must not drop the event silently — fall back to the raw
    prefix so it behaves as it did before, no worse."""
    assert _et_date("not-a-timestamp") == "not-a-time"
    assert _et_date("") == ""


# --- econ duplicate rows (2026-09-08) -------------------------------------

def _er(time_et, event, impact="low", important=False):
    from report.calendar_data import EconRow
    return EconRow(time_et=time_et, event=event, impact=impact,
                   important=important)


def test_the_same_print_a_minute_apart_collapses_to_one_row():
    """Observed on the posted 09-09 sheet: the feed carried "ADP Weekly
    Employment Change" at both 8:15 and 8:16 and the calendar rendered
    two rows. Earnings have been deduped since the sheet shipped; econ
    never was."""
    from report.calendar_data import _dedupe_econ
    rows = _dedupe_econ([
        _er("8:15", "ADP Weekly Employment Change"),
        _er("8:16", "ADP Weekly Employment Change"),
        _er("13:01", "10-y Bond Auction"),
    ])
    assert [r.time_et for r in rows] == ["8:15", "13:01"], rows


def test_the_same_name_later_in_the_day_keeps_its_own_row():
    """A window, not a name match: a second auction or a second speaker
    hours later is a real second event."""
    from report.calendar_data import _dedupe_econ
    rows = _dedupe_econ([
        _er("10:00", "Fed Speaker"),
        _er("14:00", "Fed Speaker"),
    ])
    assert [r.time_et for r in rows] == ["10:00", "14:00"]


def test_a_collapse_never_downgrades_a_print():
    """If the duplicate is the one flagged important, the surviving row
    takes the higher impact with it."""
    from report.calendar_data import _dedupe_econ
    rows = _dedupe_econ([
        _er("8:30", "Core PPI m/m", impact="low", important=False),
        _er("8:31", "Core PPI m/m", impact="high", important=True),
    ])
    assert len(rows) == 1
    assert rows[0].important is True and rows[0].impact == "high"


def test_unparseable_times_fall_back_to_an_exact_match():
    from report.calendar_data import _dedupe_econ
    rows = _dedupe_econ([
        _er("All Day", "Bank Holiday"),
        _er("All Day", "Bank Holiday"),
        _er("Tentative", "Bank Holiday"),
    ])
    assert [r.time_et for r in rows] == ["All Day", "Tentative"]


if __name__ == "__main__":
    sys.exit("run via: py -3.12 tests/run_tests.py")


# ---------------------------------------------------------------- logos

def _write_logo(symbol: str, blob: bytes, age_days: int) -> None:
    conn = db.get_connection()
    conn.execute("CREATE TABLE IF NOT EXISTS symbol_logo ("
                 "symbol TEXT PRIMARY KEY, image BLOB, "
                 "fetched_at TEXT NOT NULL DEFAULT (datetime('now')))")
    conn.execute(
        "INSERT OR REPLACE INTO symbol_logo (symbol, image, fetched_at) "
        "VALUES (?, ?, datetime('now', ?))",
        (symbol, blob, f"-{age_days} days"))
    conn.commit()


def test_logo_hit_keeps_the_long_ttl():
    _write_logo("LOGOOK", b"\x89PNG-ish", age_days=20)
    assert "LOGOOK" in db.get_symbol_logos(["LOGOOK"])


def test_logo_hit_expires_eventually():
    _write_logo("LOGOOLD", b"\x89PNG-ish", age_days=40)
    assert "LOGOOLD" not in db.get_symbol_logos(["LOGOOLD"])


def test_logo_miss_expires_sooner_than_a_hit():
    """A cached MISS (b'') must not survive as long as a real logo, or
    one bad fetch hides a company's logo for the full month."""
    _write_logo("LOGOMISS", b"", age_days=20)
    assert "LOGOMISS" not in db.get_symbol_logos(["LOGOMISS"]), (
        "a 20-day-old MISS took the long success TTL")


def test_fresh_logo_miss_is_still_cached():
    """Misses do earn a TTL — otherwise every logoless name refetches
    nightly."""
    _write_logo("LOGOMISS2", b"", age_days=1)
    got = db.get_symbol_logos(["LOGOMISS2"])
    assert "LOGOMISS2" in got and got["LOGOMISS2"] == b""


def test_downscale_produces_a_square_rgba_tile():
    import io
    from PIL import Image
    from report.calendar_data import _downscale_logo, LOGO_PX
    src = Image.new("RGBA", (512, 128), (10, 20, 30, 255))
    buf = io.BytesIO()
    src.save(buf, "PNG")
    out = _downscale_logo(buf.getvalue())
    assert out, "a valid wide PNG must downscale, not be dropped"
    tile = Image.open(io.BytesIO(out))
    assert tile.size == (LOGO_PX * 2, LOGO_PX * 2), tile.size
    assert tile.mode == "RGBA", "corners need alpha to sit on the sheet"


def test_downscale_rejects_garbage_without_raising():
    """A broken logo degrades to no logo. The calendar renders
    unattended at 04:00; it must never fail over artwork."""
    from report.calendar_data import _downscale_logo
    assert _downscale_logo(b"not an image at all") == b""
    assert _downscale_logo(b"") == b""


def test_resolve_logos_skips_symbols_with_no_fresh_profile():
    """A symbol whose CAP came from cache had no profile call, so we
    learned nothing about its logo. Caching b'' for it would mark every
    warm-cap name as logoless."""
    from report import calendar_data as cd
    # No live Finnhub call: a session with a Finnhub key set would fetch a
    # real profile and cache its logo (2026-12-19, cloud environment).
    orig = cd.news_data.fetch_symbol_profiles
    cd.news_data.fetch_symbol_profiles = lambda syms, **k: {}
    try:
        got = cd._resolve_logos(["NOPROFILE"], {"NOPROFILE": {"cap": 1.0}})
    finally:
        cd.news_data.fetch_symbol_profiles = orig
    assert "NOPROFILE" not in got
    assert db.get_symbol_logos(["NOPROFILE"]) == {}


def test_resolve_logos_caches_a_real_empty_logo():
    """Finnhub answered and has no logo. That IS cacheable."""
    from report import calendar_data as cd
    got = cd._resolve_logos(
        ["NOART"], {"NOART": {"cap": 1.0, "name": "x", "logo": ""}})
    assert got.get("NOART") == b""
    assert db.get_symbol_logos(["NOART"]).get("NOART") == b""


def test_an_override_logo_wins_over_a_stale_cached_one():
    """2026-10-05 audit: Finnhub still serves PENG's old SGH mark. The
    override fetches Penguin's own site icon and never caches it."""
    from report import calendar_data as cd
    _write_logo("PENG", b"old-sgh-png", age_days=1)
    calls = []
    orig_http, orig_down = cd._http_bytes, cd._downscale_logo
    try:
        cd._http_bytes = lambda url, timeout=8: calls.append(url) or b"raw"
        cd._downscale_logo = lambda raw: b"penguin"
        got = cd._resolve_logos(["PENG"], {})
    finally:
        cd._http_bytes, cd._downscale_logo = orig_http, orig_down
    assert got["PENG"] == b"penguin"
    assert calls == ["https://www.google.com/s2/favicons?domain=penguinsolutions.com&sz=128"]
    assert db.get_symbol_logos(["PENG"])["PENG"] == b"old-sgh-png", "cache untouched"


def test_resolve_logos_never_downloads_a_cached_symbol():
    from report import calendar_data as cd
    _write_logo("CACHEDLOGO", b"\x89PNG-ish", age_days=1)
    calls = []
    orig = cd._http_bytes
    try:
        cd._http_bytes = lambda url, timeout=8: calls.append(url) or b""
        got = cd._resolve_logos(
            ["CACHEDLOGO"],
            {"CACHEDLOGO": {"logo": "http://example.invalid/l.png"}})
    finally:
        cd._http_bytes = orig
    assert calls == [], f"downloaded a cached logo: {calls}"
    assert got["CACHEDLOGO"] == b"\x89PNG-ish"


# ------------------------------------------- cap floor (2026-09-01)

def test_big_cap_renders_without_a_confirmed_session():
    """The 9/1 defect: the sheet renders at 00:00 UTC, when Finnhub has
    not yet filled `hour` for many names. MongoDB and GitLab were
    dropped from AMC while the room asked the bot who reports tonight;
    both were confirmed hours later. Above the cap floor a name renders
    regardless."""
    day = _build_with([{"symbol": "MDB", "hour": ""}],
                      moves={"MDB": 15.7},
                      caps={"MDB": {"cap": 36_465.0, "name": "MongoDB"}})
    assert [r.symbol for r in day.amc] == ["MDB"]
    assert day.amc[0].session_confirmed is False


def test_big_cap_renders_without_a_priced_move():
    """"This major reports tonight, unpriced" is information; silently
    omitting it is not."""
    day = _build_with([{"symbol": "MDB", "hour": "amc"}], moves={},
                      caps={"MDB": {"cap": 36_465.0, "name": "MongoDB"}})
    assert [r.symbol for r in day.amc] == ["MDB"]
    assert day.amc[0].implied_move is None


def test_small_cap_exclusions_still_stand():
    """Below the floor the owner's rules are unchanged: unconfirmed or
    unpriceable small names stay off the sheet."""
    # A third name PRICES, so the wholesale-failure fallback (which
    # shows everything with dashes rather than claim an empty session)
    # does not fire and the exclusions are what is actually under test.
    day = _build_with([{"symbol": "TINY", "hour": ""},
                       {"symbol": "SMALL", "hour": "amc"},
                       {"symbol": "OKAY", "hour": "amc"}],
                      moves={"OKAY": 6.0},
                      caps={"TINY": {"cap": 100.0, "name": "Tiny"},
                            "SMALL": {"cap": 200.0, "name": "Small"},
                            "OKAY": {"cap": 300.0, "name": "Okay"}})
    assert [r.symbol for r in day.amc] == ["OKAY"], (
        "TINY is unconfirmed and SMALL cannot price; both are below the "
        "cap floor, so both stay off the sheet")
    assert day.dropped_amc == 2


# ------------------------------------------ bold econ rows (2026-09-02)

def test_tier_one_series_and_high_impact_are_important():
    from report.calendar_data import econ_is_important as imp
    assert imp("Unemployment Claims", "medium")
    assert imp("ISM Services PMI", "medium")
    assert imp("Core PCE Price Index m/m", "high")
    assert imp("Non-Farm Employment Change", "high")
    assert imp("Fed Chair Warsh Speaks", "high")
    assert imp("Some Obscure Print", "high"), "feed-rated high is bold whatever the name"


def test_speeches_revisions_and_minor_prints_stay_regular():
    from report.calendar_data import econ_is_important as imp
    assert not imp("FOMC Member Waller Speaks", "low")
    assert not imp("Revised Nonfarm Productivity q/q", "low")
    assert not imp("Final Services PMI", "low")
    assert not imp("Natural Gas Storage", "low")
    assert not imp("Challenger Job Cuts y/y", "low")
    assert not imp("Trade Balance", "low")


def test_only_the_chair_speaks_on_the_sheet():
    """2026-09-30: the 10/1 sheet listed eight FOMC member speeches."""
    from report.calendar_data import is_non_chair_fed_speech as fed
    for ev in ("FOMC Member Waller Speaks", "Fed Vice Chair Jefferson Speaks",
               "Fed Vice Chair for Supervision Bowman Speaks",
               "Fed Governor Cook Testifies", "FOMC Member Powell Speaks"):
        assert fed(ev), ev
    for ev in ("Fed Chair Warsh Speaks", "Fed Chair Warsh Testifies", "FOMC Statement",
               "FOMC Press Conference", "FOMC Meeting Minutes", "Beige Book",
               "Fed Monetary Policy Report Speech",          # a release, not a person
               "Fed Chair Smith Speaks",                     # the feed's title outranks a stale world_context
               "Federal Funds Rate", "President Trump Speaks", "ISM Manufacturing PMI"):
        assert not fed(ev), ev
    day = _build_with([], econ_rows=[
        {"time": "2026-10-01T13:05:00Z", "event": "FOMC Member Barkin Speaks", "impact": "low"},
        {"time": "2026-10-01T14:00:00Z", "event": "FOMC Member Waller Speaks", "impact": "medium"},
        {"time": "2026-10-01T14:00:00Z", "event": "ISM Manufacturing PMI", "impact": "medium"},
        {"time": "2026-10-01T18:00:00Z", "event": "Fed Chair Warsh Speaks", "impact": "high"}])
    assert [r.event for r in day.econ] == ["ISM Manufacturing PMI", "Fed Chair Warsh Speaks"]
    assert [r.important for r in day.econ] == [True, True]
    # 9/28 had only member speeches: an empty block that is not a feed outage
    quiet = _build_with([], econ_rows=[
        {"time": "2026-09-28T12:15:00Z", "event": "FOMC Member Bowman Speaks", "impact": "low"}])
    assert quiet.econ == [] and quiet.econ_available and not quiet.econ_partial


def test_build_marks_important_rows():
    day = _build_with([], econ_rows=[
        {"time": "2026-08-27T12:30:00Z", "event": "Unemployment Claims", "impact": "medium"},
        {"time": "2026-08-27T14:30:00Z", "event": "Natural Gas Storage", "impact": "low"}])
    flags = {r.event: r.important for r in day.econ}
    assert flags == {"Unemployment Claims": True, "Natural Gas Storage": False}, flags


# ------------------------------------------ bold earnings rows (2026-09-02)

def test_company_importance_rules():
    from report.calendar_data import earn_is_important as imp
    assert imp("NVDA", 10.0, set()), "major-ticker list"
    assert imp("AVGO", 1_728_905.0, set()), "mega-cap"
    assert imp("MDB", 36_465.0, {"MDB"}), "a bank wrote earnings content about it this week"
    assert not imp("TLYS", 119.0, {"MDB"}), "small, uncovered, not on the list"


def test_build_marks_covered_and_megacap_rows_important():
    day = _build_with([{"symbol": "AVGO", "hour": "amc"}, {"symbol": "MDB", "hour": "amc"},
                       {"symbol": "TLYS", "hour": "amc"}],
                      moves={"AVGO": 8.4, "MDB": 12.0, "TLYS": 30.0},
                      caps={"AVGO": {"cap": 1_728_905.0, "name": "Broadcom"},
                            "MDB": {"cap": 36_465.0, "name": "MongoDB"},
                            "TLYS": {"cap": 119.0, "name": "Tillys"}},
                      covered={"MDB"})
    flags = {r.symbol: r.important for r in day.amc}
    assert flags == {"AVGO": True, "MDB": True, "TLYS": False}, flags


def test_coverage_lookup_failure_only_costs_the_bold():
    """A failed coverage query must never cost the sheet, only the bold."""
    from report import calendar_data as cd
    from report import news_data as nd
    o = (nd.fetch_earnings_calendar_all, nd.fetch_us_econ_events_for_date, cd._resolve_caps,
         cd._implied_move_fetch, cd._MOVE_PACE_S, cd._has_options, db.recently_covered_tickers,
         nd.fetch_nasdaq_earnings_rows)

    def boom(days=7):
        raise RuntimeError("db down")
    try:
        nd.fetch_earnings_calendar_all = lambda d: [{"symbol": "OK", "hour": "amc"}]
        nd.fetch_nasdaq_earnings_rows = lambda d: None
        nd.fetch_us_econ_events_for_date = lambda d: []
        cd._resolve_caps = lambda syms: {"OK": {"cap": 10.0, "name": "Ok Inc"}}
        cd._implied_move_fetch = lambda s, d, session=None: 4.0
        cd._MOVE_PACE_S = 0
        cd._has_options = lambda s: True
        db.recently_covered_tickers = boom
        day = cd.build_calendar_day("2026-08-27")
    finally:
        (nd.fetch_earnings_calendar_all, nd.fetch_us_econ_events_for_date, cd._resolve_caps,
         cd._implied_move_fetch, cd._MOVE_PACE_S, cd._has_options, db.recently_covered_tickers,
         nd.fetch_nasdaq_earnings_rows) = o
    assert [r.symbol for r in day.amc] == ["OK"] and day.amc[0].important is False


def test_floor_name_with_no_options_chain_is_dropped():
    """The 2026-09-03 sheet: PDI, a $7.4B closed-end fund with no
    listed options, rendered with a dash and an unconfirmed flag on the
    cap floor alone. No options, no row, whatever the cap."""
    day = _build_with([{"symbol": "PDI", "hour": ""}], moves={},
                      caps={"PDI": {"cap": 7_436.0, "name": "PIMCO Dynamic Income"}},
                      no_chain={"PDI"})
    assert day.amc == [] and day.dropped_amc == 1


def test_floor_name_with_a_chain_but_no_price_keeps_its_dash():
    """AVGO-class: a real chain that would not price at that hour still
    renders unpriced, which is the information the floor exists for."""
    day = _build_with([{"symbol": "MDB", "hour": ""}], moves={},
                      caps={"MDB": {"cap": 36_465.0, "name": "MongoDB"}})
    assert [r.symbol for r in day.amc] == ["MDB"]
    assert day.amc[0].implied_move is None


def test_floor_does_not_resurrect_junk_above_it_by_accident():
    """The floor is a cap test, not a bypass: a big name still counts
    toward TOP_N and ranks by cap like everything else."""
    from report import calendar_data as cd
    orig_n = cd.TOP_N
    try:
        cd.TOP_N = 1
        day = _build_with([{"symbol": "MID", "hour": "amc"},
                           {"symbol": "BIG", "hour": ""}],
                          moves={"MID": 5.0, "BIG": 7.0},
                          caps={"BIG": {"cap": 300_000.0, "name": "Big"},
                                "MID": {"cap": 9_000.0, "name": "Mid"}})
    finally:
        cd.TOP_N = orig_n
    assert [r.symbol for r in day.amc] == ["BIG"]


# -------------------------------------------- implied move (2026-09-01)

def test_after_close_print_skips_the_same_day_expiry():
    """AVGO (AMC 9/2) priced off a 9/2 expiry, which settles at the
    close hours before the print, and came back unpriceable. An
    after-close print's first covering expiry is strictly AFTER the
    report date."""
    from report import implied_move as im
    from report import market_data as md
    seen = []

    def fake_chain(symbol, expiration_iso=None):
        seen.append(expiration_iso)
        exp = expiration_iso or "2026-09-02"
        return {"underlying_spot_price": 100.0,
                "expiration_dates": ["2026-09-02", "2026-09-04"],
                "chain": {"expiration_iso": exp,
                          "calls": [{"strike": 100.0, "bid": 3.0, "ask": 3.2}],
                          "puts": [{"strike": 100.0, "bid": 2.8, "ask": 3.0}]}}
    orig = md._fetch_yahoo_options_chain
    try:
        md._fetch_yahoo_options_chain = fake_chain
        pct = im.implied_move_pct("AVGO", "2026-09-02", session="amc")
    finally:
        md._fetch_yahoo_options_chain = orig
    assert "2026-09-04" in seen, seen
    assert pct == 6.0


def test_before_open_print_is_covered_by_a_same_day_expiry():
    from report import implied_move as im
    from report import market_data as md
    seen = []

    def fake_chain(symbol, expiration_iso=None):
        seen.append(expiration_iso)
        return {"underlying_spot_price": 100.0,
                "expiration_dates": ["2026-09-02", "2026-09-04"],
                "chain": {"expiration_iso": "2026-09-02",
                          "calls": [{"strike": 100.0, "bid": 3.0, "ask": 3.2}],
                          "puts": [{"strike": 100.0, "bid": 2.8, "ask": 3.0}]}}
    orig = md._fetch_yahoo_options_chain
    try:
        md._fetch_yahoo_options_chain = fake_chain
        pct = im.implied_move_pct("X", "2026-09-02", session="bmo")
    finally:
        md._fetch_yahoo_options_chain = orig
    assert "2026-09-04" not in seen, seen
    assert pct == 6.0


def test_class_share_symbol_is_translated_for_yahoo():
    """BF.B (Finnhub) is BF-B at Yahoo; the dotted form returns an empty
    chain and the sheet rendered a dash."""
    from report import implied_move as im
    from report import market_data as md
    asked = []
    orig = md._fetch_yahoo_options_chain
    try:
        md._fetch_yahoo_options_chain = lambda symbol, expiration_iso=None: (
            asked.append(symbol) or None)
        im.implied_move_pct("BF.B", "2026-09-02")
    finally:
        md._fetch_yahoo_options_chain = orig
    assert asked == ["BF-B"], asked


def test_session_reaches_the_pricer_from_the_calendar():
    """The BMO column must price with bmo semantics and AMC with amc."""
    seen = {}
    from report import calendar_data as cd
    from report import news_data as nd
    o_earn, o_econ, o_caps, o_move, o_pace = (
        nd.fetch_earnings_calendar_all, nd.fetch_us_econ_events_for_date,
        cd._resolve_caps, cd._implied_move_fetch, cd._MOVE_PACE_S)
    o_nasdaq = nd.fetch_nasdaq_earnings_rows
    try:
        nd.fetch_earnings_calendar_all = lambda d: [
            {"symbol": "A", "hour": "bmo"}, {"symbol": "B", "hour": "amc"}]
        nd.fetch_us_econ_events_for_date = lambda d: []
        nd.fetch_nasdaq_earnings_rows = lambda d: None
        cd._resolve_caps = lambda syms: {s: {"cap": 10.0, "name": s} for s in syms}
        cd._implied_move_fetch = lambda s, d, session: seen.__setitem__(s, session) or 5.0
        cd._MOVE_PACE_S = 0
        cd.build_calendar_day("2026-09-02")
    finally:
        nd.fetch_earnings_calendar_all, nd.fetch_us_econ_events_for_date = o_earn, o_econ
        cd._resolve_caps, cd._implied_move_fetch, cd._MOVE_PACE_S = o_caps, o_move, o_pace
        nd.fetch_nasdaq_earnings_rows = o_nasdaq
    assert seen == {"A": "bmo", "B": "amc"}, seen


# ------------------------------------------------- logos (2026-09-01)

def test_warm_cap_name_without_a_logo_gets_a_profile_backfill():
    """AVGO's cap was cached, so no profile call ran and no logo URL was
    learned; the sheet rendered it bare. Shown names missing both a
    cached logo and a fresh profile get one bounded profile fetch."""
    from report import calendar_data as cd
    from report import news_data as nd
    asked = []
    o_prof, o_http, o_get, o_up = (nd.fetch_symbol_profiles, cd._http_bytes,
                                   db.get_symbol_logos, db.upsert_symbol_logos)
    try:
        db.get_symbol_logos = lambda syms: {}
        db.upsert_symbol_logos = lambda rows: None
        nd.fetch_symbol_profiles = lambda syms: (
            asked.extend(syms) or {s: {"cap": 1.0, "name": s, "logo": "http://x/l.png"} for s in syms})
        cd._http_bytes = lambda url, timeout=8: b""
        out = cd._resolve_logos(["AVGO", "SNOW"], {"SNOW": {"cap": 1.0, "logo": ""}})
    finally:
        nd.fetch_symbol_profiles, cd._http_bytes = o_prof, o_http
        db.get_symbol_logos, db.upsert_symbol_logos = o_get, o_up
    assert asked == ["AVGO"], asked
    assert "AVGO" in out and "SNOW" in out


# 2026-09-02 review: a rejected Yahoo session used to read as "no listed
# options" and drop a $1.7T name; the chain is unknown until a spot
# proves Yahoo answered. The memo also stops the second fetch per name.
def test_chain_presence_is_unknown_without_a_spot():
    from report import implied_move as IM
    IM.reset_chain_presence()
    assert IM._record_presence("AVGO", {"expiration_dates": [], "underlying_spot_price": None}) is None
    assert IM._record_presence("PDI", {"expiration_dates": [], "underlying_spot_price": 18.2}) is False
    assert IM._record_presence("NVDA", {"expiration_dates": ["2026-09-04"], "underlying_spot_price": 120.0}) is True
    assert IM._record_presence("X", None) is None
    assert IM.has_options_chain("PDI") is False and IM.has_options_chain("AVGO") is None
    IM.reset_chain_presence()


def test_has_options_chain_reads_the_memo_before_fetching():
    from unittest.mock import patch
    from report import implied_move as IM
    from report import market_data as MD
    calls = []

    def _fetch(sym, expiration_iso=None):
        calls.append(sym)
        return {"expiration_dates": ["2026-09-04"], "underlying_spot_price": 100.0}
    IM.reset_chain_presence()
    with patch.object(MD, "_fetch_yahoo_options_chain", _fetch):
        IM.implied_move_pct("NVDA", "2026-09-04")
        assert IM.has_options_chain("NVDA") is True
    assert calls == ["NVDA"], calls
    IM.reset_chain_presence()



# --- Friday's sheet for Monday (2026-09-25) ------------------------------
FRED_PCE = [{"event": "PCE (Personal Income and Outlays)", "country": "US",
             "time": "2026-08-27T12:30:00", "impact": "high", "estimate": None,
             "prev": None, "actual": None, "unit": "", "source": "fred"}]


def test_past_the_ff_week_the_majors_come_from_fred_and_are_marked_partial():
    """ForexFactory's feed stops at Saturday and next week's 404s, so
    every Monday sheet read "no notable US releases" whatever was due."""
    day = _build_with([], econ_rows=[], ff_covers=False, fred_rows=FRED_PCE)
    assert day.econ_partial is True and day.econ_available is True
    assert [r.event for r in day.econ] == ["PCE (Personal Income and Outlays)"]
    assert day.econ[0].time_et == "8:30" and day.econ[0].important


def test_a_quiet_partial_day_says_the_list_is_not_out_yet():
    from report import calendar_render as R
    day = _build_with([], econ_rows=[], ff_covers=False, fred_rows=[])
    assert day.econ_partial and day.econ == []
    assert R._econ_empty_text(day) == R.ECON_PARTIAL_EMPTY
    assert R.render_calendar_png(day)[1:4] == b"PNG"


def test_inside_the_ff_week_nothing_changes():
    day = _build_with([], econ_rows=[], ff_covers=True, fred_rows=FRED_PCE)
    assert day.econ_partial is False and day.econ == []


def test_ff_covers_reads_the_last_date_in_the_feed():
    from unittest.mock import patch as _p
    from report import news_data as nd
    week = [{"time": "2026-09-21T12:30:00"}, {"time": "2026-09-25T18:00:00"}]
    with _p.object(nd, "_fetch_ff_economic_events", return_value=week):
        assert nd.ff_feed_covers("2026-09-25") is True
        assert nd.ff_feed_covers("2026-09-28") is False
    with _p.object(nd, "_fetch_ff_economic_events", side_effect=RuntimeError("down")):
        assert nd.ff_feed_covers("2026-09-28") is None


def test_fred_that_cannot_answer_is_unavailable_not_quiet():
    """No FRED key or a failed schedule must not print 'no major US
    releases scheduled' on a Monday that may carry CPI."""
    day = _build_with([], econ_rows=[], ff_covers=False, fred_rows=None)
    assert day.econ_available is False


def _fallback_for(date_iso, fred_rows):
    from unittest.mock import patch as _p
    from report import fred_data as fd
    from report import news_data as nd
    with _p("config.settings.fred_api_key", "k"), \
         _p.object(fd, "fetch_fred_release_schedule", return_value=fred_rows), \
         _p.dict(fd._SCHEDULE_CACHE, {"rows": list(fred_rows)}):
        return nd.fetch_us_major_releases_from_fred(date_iso)


def test_the_monday_fallback_carries_ism():
    """2026-10-05: the Friday sheet for Monday said 'no major US releases
    scheduled' while ISM Services printed at 10:00. FRED does not
    schedule ISM, so the published dates are merged in."""
    rows = _fallback_for("2026-10-05", [])
    assert [(r["event"], r["time"]) for r in rows] == [("ISM Services PMI", "2026-10-05T14:00:00")]
    from report.calendar_data import econ_is_important
    assert econ_is_important(rows[0]["event"], rows[0]["impact"])


def test_the_fallback_merges_fred_ism_and_fomc_in_time_order():
    cpi = dict(FRED_PCE[0], event="CPI (Consumer Price Index)", time="2026-12-01T13:30:00")
    rows = _fallback_for("2026-12-01", [cpi])
    assert [r["event"] for r in rows] == ["CPI (Consumer Price Index)", "ISM Manufacturing PMI"]
    fomc = _fallback_for("2026-10-28", [])
    assert [(r["event"], r["time"]) for r in fomc] == [("FOMC Statement", "2026-10-28T18:00:00")]
    assert _fallback_for("2026-10-06", []) == []


def test_one_schedule_feeds_the_print_alerts_and_the_calendar():
    """One table, one annual update, one expiry alarm (2026-10-05 review:
    two tables in two files would drift)."""
    import world_context as W
    from report import print_watch as PW
    assert PW.OFFICIAL_RELEASES is W.OFFICIAL_RELEASES
    assert W.OFFICIAL_RELEASES["2026-10-05"] == ("ism_services",)
    keys = {k for ks in W.OFFICIAL_RELEASES.values() for k in ks}
    assert {"ism_manufacturing", "ism_services"} <= keys
    assert set(W.OFFICIAL_RELEASES_NOT_ON_FRED) <= keys


def test_sheet_times_are_12_hour_with_no_zone_per_row():
    """Owner, 2026-10-05: '16:30 EDT' became '4:30 PM'; the footer's
    ALL TIMES ET carries the zone once."""
    from unittest.mock import patch as _p
    from report import calendar_render as R
    from report.calendar_data import CalendarDay, EconRow, ConfRow
    assert R._clock("16:30") == "4:30 PM" and R._clock("8:15") == "8:15 AM"
    day = CalendarDay(date_iso="2026-10-06", weekday_label="TUESDAY 10/6", is_holiday=False,
                      econ=[EconRow("16:30", "API Weekly Statistical Bulletin", "low")])
    drawn = []
    real = R.ImageDraw.ImageDraw.text

    def spy(self, xy, text, *a, **k):
        drawn.append(text)
        return real(self, xy, text, *a, **k)

    with _p.object(R.ImageDraw.ImageDraw, "text", spy):
        R.render_calendar_png(day)
        day.conferences = [ConfRow("Morgan Stanley TMT", "12:30", ["NVDA"], True)]
        R.render_calendar_png(day)
    assert "4:30 PM" in drawn and "12:30 PM" in drawn
    assert not any("EDT" in t or "EST" in t for t in drawn)


def test_the_partial_note_promises_nothing_that_does_not_happen():
    from report import calendar_render as R
    assert "Sunday" not in R.ECON_PARTIAL_EMPTY + R.ECON_PARTIAL_NOTE


def test_fred_helper_returns_none_without_a_key():
    from unittest.mock import patch as _p
    from report import news_data as nd
    with _p("config.settings.fred_api_key", ""):
        assert nd.fetch_us_major_releases_from_fred("2026-09-28") is None


def test_a_partial_day_with_rows_renders_in_both_layouts():
    from report import calendar_render as R
    from report.calendar_data import ConfRow
    day = _build_with([], econ_rows=[], ff_covers=False, fred_rows=FRED_PCE)
    assert R.render_calendar_png(day)[1:4] == b"PNG"
    day.conferences = [ConfRow("Morgan Stanley TMT", "09:00", ["NVDA", "AMD"], True)]
    assert R.render_calendar_png(day)[1:4] == b"PNG"


def test_nasdaq_dollar_cap_beats_finnhub_home_currency_cap():
    """2026-10-18 audit C1: Finnhub's profile2 cap is in the company's own
    currency. ERIC's 316,914 (Swedish kronor) ranked and bolded it above
    SCHW; Nasdaq's dollar cap wins whenever Nasdaq has one."""
    day = _build_with(
        [{"symbol": "ERIC", "hour": "bmo"}, {"symbol": "SCHW", "hour": "bmo"}],
        caps={"ERIC": {"cap": 316914.0, "name": "Ericsson"},
              "SCHW": {"cap": 166829.0, "name": "Charles Schwab"}},
        nasdaq={"ERIC": {"hour": "bmo", "cap": 27000.0, "name": "Ericsson"},
                "SCHW": {"hour": "bmo", "cap": 166829.0, "name": "Charles Schwab"}})
    assert [r.symbol for r in day.bmo] == ["SCHW", "ERIC"]
    eric = next(r for r in day.bmo if r.symbol == "ERIC")
    assert eric.cap_musd == 27000.0 and not eric.important


def test_profile_cap_in_a_foreign_currency_is_converted(monkeypatch):
    from report import news_data as nd
    monkeypatch.setattr(nd, "_fetch_json", lambda url: {
        "marketCapitalization": 64571599.0, "currency": "TWD", "name": "TSMC"})
    monkeypatch.setattr(nd, "_usd_per", lambda cur: 0.031)
    monkeypatch.setattr(nd.settings, "finnhub_api_key", "k")
    out = nd.fetch_symbol_profiles(["TSM"], pace_seconds=0)
    assert round(out["TSM"]["cap"]) == round(64571599.0 * 0.031)


def test_unconvertible_currency_is_unknown_not_wrong(monkeypatch):
    from report import news_data as nd
    monkeypatch.setattr(nd, "_fetch_json", lambda url: {
        "marketCapitalization": 1843868.0, "currency": "INR", "name": "Wipro"})
    monkeypatch.setattr(nd, "_usd_per", lambda cur: None)
    monkeypatch.setattr(nd.settings, "finnhub_api_key", "k")
    assert nd.fetch_symbol_profiles(["WIT"], pace_seconds=0)["WIT"]["cap"] == 0.0


def test_keep_rule_uses_cap_before_home_currency_revenue_2026_10_26():
    """Code review: Finnhub's revenue estimate is in home currency, so a
    cached cap decides; revenue only for a name with no cap (SpaceX)."""
    from report import calendar_data as cd
    small_yen = {"symbol": "ZZJP", "revenueEstimate": 150_000_000_000}
    assert not cd._too_big_to_drop(small_yen, {"ZZJP": {"cap": 3_000}})
    assert cd._too_big_to_drop({"symbol": "SPCX", "revenueEstimate": 4.2e9}, {})
    assert cd._too_big_to_drop({"symbol": "BIG"}, {"BIG": {"cap": 60_000}})


# --- neither feed answers: the agencies' schedule (2026-12-13, audit run 17 C1)

def _schedule_day(date_iso):
    from unittest.mock import patch as _p
    from report import calendar_data as cd
    with _p.object(cd.news_data, "fetch_us_econ_events_for_date", return_value=None), \
         _p.object(cd.news_data, "ff_feed_covers", return_value=False), \
         _p.object(cd.news_data, "fetch_us_major_releases_from_fred", return_value=None), \
         _p.object(cd.news_data, "fetch_earnings_calendar_all", return_value=[]), \
         _p.object(cd.news_data, "fetch_nasdaq_earnings_rows", return_value=None), \
         _p.object(cd.db, "conference_sessions_for_date", return_value=[]):
        return cd.build_calendar_day(date_iso)


def test_with_no_feed_the_monday_sheet_reads_the_agencies_schedule():
    """The Friday sheets for 11-16, 12-07 and 12-14 read "Economic:
    unavailable tonight": past the ForexFactory week FRED was the only
    source, and FRED did not answer."""
    from report import calendar_render as R
    quiet = _schedule_day("2026-12-14")
    assert quiet.econ_available and quiet.econ == [] and quiet.econ_partial_reason == "schedule_only"
    assert R._econ_empty_text(quiet) == ("no CPI, jobs, PPI, PCE, FOMC or ISM release scheduled "
                                         "\u00b7 others not checked")
    assert R.render_calendar_png(quiet)[1:4] == b"PNG"
    ppi = _schedule_day("2026-12-15")
    assert [(r.time_et, r.event, r.important) for r in ppi.econ] == [("8:30", "PPI (Producer Price Index)", True)]
    assert R._econ_partial_note(ppi) == R.ECON_SCHEDULE_NOTE
    assert R.render_calendar_png(ppi)[1:4] == b"PNG"
    assert [(r.time_et, r.event) for r in _schedule_day("2026-12-09").econ] == [("14:00", "FOMC Statement")]
    # ISM's 2027 dates joined the table on 2026-12-30, so the text covers them
    assert R._econ_empty_text(_schedule_day("2027-01-11")) == (
        "no CPI, jobs, PPI, PCE, FOMC or ISM release scheduled \u00b7 others not checked")
    assert [(r.time_et, r.event) for r in _schedule_day("2027-02-01").econ] == [
        ("10:00", "ISM Manufacturing PMI")]


def test_a_date_outside_the_agencies_schedule_is_still_unavailable():
    """The table cannot say nothing is due on a date it does not reach."""
    assert _schedule_day("2026-08-27").econ_available is False
    assert _schedule_day("2029-01-08").econ_available is False


def test_fred_still_comes_first_when_it_answers():
    day = _build_with([], econ_rows=[], ff_covers=False, fred_rows=FRED_PCE)
    assert day.econ_partial_reason == "next_week" and day.econ_schedule_names == []
