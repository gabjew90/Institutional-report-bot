"""Fetch live market data to ground the Market Pulse in current reality.

Sources:
- Binance.US for BTC/ETH/SOL (price + 24h change + midnight UTC anchor)
- Finnhub /quote for traditional markets (SPY/QQQ/VIXY/oil/gold/TLT/UUP)

CoinGecko was previously the primary crypto source but its free public API
became unreliable from Railway IPs (consistent HTTP 429). Binance.US public
endpoints are unauthenticated, generous-limit, and provide both current
price and the 24h ticker we need.

This runs synchronously at pulse time, inserted into the synthesis prompt so
the synthesis layer uses current prices instead of whatever stale numbers
the research quoted.
"""

import json
import logging
import urllib.parse
import urllib.request
from datetime import datetime

log = logging.getLogger(__name__)

# Traditional market tickers fetched from Finnhub. Using ETF tickers directly
# in the pulse (no $SPX/$NDX/etc. translation) per user preference.
_FINNHUB_TICKERS = [
    "SPY",    # S&P 500 ETF
    "QQQ",    # Nasdaq 100 ETF
    "VIXY",   # VIX short-term futures ETF
    "BNO",    # Brent oil ETF
    "USO",    # WTI oil ETF
    "GLD",    # Gold ETF
    "TLT",    # Long duration Treasuries (inverse yield)
    "UUP",    # US Dollar index ETF
]


def _fetch_json(url: str, timeout: float = 5.0) -> dict | None:
    req = urllib.request.Request(url, headers={"User-Agent": "MarketPulseBot/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except Exception as e:
        log.warning(f"Market data fetch failed for {url[:60]}: {e}")
        return None


def _fetch_binance_24h(symbol: str) -> dict | None:
    """Get current price + rolling 24h change from Binance.US."""
    url = f"https://api.binance.us/api/v3/ticker/24hr?symbol={symbol}"
    data = _fetch_json(url)
    if not data or not isinstance(data, dict):
        return None
    try:
        price = float(data.get("lastPrice"))
        change = float(data.get("priceChangePercent"))
    except (ValueError, TypeError):
        return None
    # a pair Binance.US no longer trades answers with a zero price: no quote
    # (2026-11-30, FARTCOIN was posted to the model as $0.00 with status ok)
    if price <= 0:
        return None
    return {"price": price, "change_24h_rolling": change}


def _fetch_coingecko_by_symbol(symbol: str) -> dict | None:
    """A coin Binance.US does not list, from CoinGecko's keyless API: the
    coin with this symbol and the best market-cap rank (2026-10-26 audit
    A5: the TREE token was answered with LendingTree's stock price)."""
    found = _fetch_json("https://api.coingecko.com/api/v3/search?query="
                        + urllib.parse.quote(symbol.lower()))
    coins = [c for c in (found or {}).get("coins") or []
             if str(c.get("symbol") or "").upper() == symbol.upper() and c.get("id")]
    if not coins:
        return None
    coins.sort(key=lambda c: c.get("market_cap_rank") or 10**9)
    top = coins[0]
    px = _fetch_json("https://api.coingecko.com/api/v3/simple/price?vs_currencies=usd"
                     "&include_24hr_change=true&include_market_cap=true&ids="
                     + urllib.parse.quote(top["id"]))
    row = (px or {}).get(top["id"]) or {}
    try:
        price = float(row["usd"])
    except (KeyError, TypeError, ValueError):
        return None
    if price <= 0:
        return None
    return {"price": price, "change_24h": row.get("usd_24h_change"),
            "market_cap": row.get("usd_market_cap"), "name": top.get("name"),
            "other_coins_with_symbol": [c.get("name") for c in coins[1:4]]}


def _fetch_binance_midnight(symbol: str) -> float | None:
    """Get today's 00:00 UTC open price via Binance klines (no auth, generous limits).

    Uses Binance.US (api.binance.us) since the main Binance endpoint is geo-blocked
    with HTTP 451 for US IPs including Railway. symbol: Binance pair like 'BTCUSDT'.
    Returns the open of today's current 1d candle = exactly midnight UTC price.
    """
    url = f"https://api.binance.us/api/v3/klines?symbol={symbol}&interval=1d&limit=1"
    data = _fetch_json(url)
    if not data or not isinstance(data, list) or not data:
        return None
    try:
        # Kline format: [open_time, open, high, low, close, volume, ...]
        return float(data[0][1])
    except (ValueError, IndexError, TypeError):
        return None


def _fetch_crypto() -> dict:
    """Fetch crypto prices via Binance.US (current + 24h rolling + midnight UTC anchor)."""
    binance_map = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT"}
    out = {}
    for name, symbol in binance_map.items():
        b = _fetch_binance_24h(symbol)
        if not b:
            continue
        current = b["price"]
        rolling_24h = b["change_24h_rolling"]
        midnight_utc_price = _fetch_binance_midnight(symbol)
        change_utc_day = None
        if midnight_utc_price:
            change_utc_day = ((current - midnight_utc_price) / midnight_utc_price) * 100
        out[name] = {
            "price": current,
            "change_utc_day": change_utc_day,
            "change_24h_rolling": rolling_24h,
            "change_7d": None,  # Binance ticker doesn't expose 7d; previously CoinGecko-only
        }
    return out


def _fetch_yahoo_extended_hours(symbol: str) -> dict | None:
    """Fetch the most recent print + session classification from Yahoo
    chart endpoint, including extended-hours bars.

    The v8 chart endpoint with `includePrePost=true` returns minute-level
    bars across pre + regular + post sessions. We walk the close array
    from the end backwards to find the most recent non-null close, then
    use `tradingPeriods` to classify which session that bar belongs to.

    Used as a richer alternative to Finnhub /quote when the session is
    AFTER-HOURS or PRE-MARKET — Finnhub /quote does NOT return
    extended-hours prints. Falls back to None on any failure (Yahoo
    rate-limits datacenter IPs intermittently); caller should fall
    back to Finnhub.

    Returns dict with:
      - last_price       : most recent print
      - last_timestamp   : unix seconds for that bar
      - last_session     : 'pre' | 'regular' | 'post'
      - regular_close    : regularMarketPrice (today's 4 PM close, or
                           in-progress if currently OPEN)
      - prev_close       : previousClose (yesterday's regular close)
      - source           : 'yahoo'

    Or None on fetch/parse failure.
    """
    # Spoofed UA — Yahoo returns 401/403 to obvious bot user agents
    # but happily serves Mozilla/Chrome strings.
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        f"?interval=1m&range=1d&includePrePost=true"
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json,text/javascript,*/*;q=0.01",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            data = json.loads(resp.read())
    except Exception as e:
        log.info(f"yahoo AH fetch for {symbol} failed: {e}")
        return None

    try:
        result = data["chart"]["result"][0]
        meta = result["meta"]
        timestamps = result.get("timestamp") or []
        closes = (result.get("indicators", {}).get("quote", [{}])[0]
                  .get("close") or [])
    except (KeyError, IndexError, TypeError) as e:
        log.info(f"yahoo AH parse for {symbol} failed: {e}")
        return None

    if not timestamps or not closes or len(timestamps) != len(closes):
        return None

    # Walk backwards to find the last non-null bar.
    last_price = None
    last_timestamp = None
    for ts, c in zip(reversed(timestamps), reversed(closes)):
        if c is not None:
            last_price = float(c)
            last_timestamp = int(ts)
            break
    if last_price is None or last_timestamp is None:
        return None

    # Classify which session that bar belongs to using tradingPeriods.
    # Shape: {"pre": [[{start, end}]], "regular": [[...]], "post": [[...]]}
    last_session = "regular"
    try:
        periods = meta.get("tradingPeriods", {}) or {}
        for sess_key in ("pre", "regular", "post"):
            blocks = periods.get(sess_key) or []
            # Yahoo nests one level (list-of-lists)
            for block in blocks:
                if isinstance(block, list):
                    for p in block:
                        s = p.get("start")
                        e = p.get("end")
                        if s and e and s <= last_timestamp < e:
                            last_session = sess_key
                            break
                elif isinstance(block, dict):
                    s = block.get("start")
                    e = block.get("end")
                    if s and e and s <= last_timestamp < e:
                        last_session = sess_key
                        break
    except Exception:
        pass  # fall through with default 'regular'

    return {
        "last_price": last_price,
        "last_timestamp": last_timestamp,
        "last_session": last_session,
        "regular_close": meta.get("regularMarketPrice"),
        "prev_close": meta.get("previousClose"),
        "source": "yahoo",
    }


def fetch_price_history(
    symbol: str,
    start_iso: str,
    end_iso: str | None = None,
    interval: str = "1d",
    adjust: bool = True,
) -> list[dict] | None:
    """Daily (or weekly) close history for `symbol` via yfinance.

    Returns [{"date", "open", "high", "low", "close", "volume"}, ...]
    oldest-first, or None on failure / no data. Full OHLC so the model
    can draw real candlesticks (the room's charting bot sets that
    expectation); `close` alone drives the trade-board exit scoring.
    This is the ONLY source
    of historical market series in the codebase (2026-07-29): before it
    existed, /ask had current prices only, and the model fabricated
    weekly S&P closes to build a correlation chart. Also powers
    trade-board exit scoring.

    `interval`: '1d' | '1wk' | '1mo'.
    """
    try:
        import yfinance as yf
    except ImportError as e:
        log.warning(f"yfinance not installed: {e}")
        return None
    try:
        # adjust=False: closes adjusted for splits and not for dividends,
        # so a level is the price that printed (2026-11-21: a year-to-date
        # return was quoted from a dividend-adjusted January close).
        kwargs = {"start": start_iso, "interval": interval, "auto_adjust": adjust}
        if end_iso:
            kwargs["end"] = end_iso
        hist = yf.Ticker(symbol).history(**kwargs)
        if hist is None or len(hist) == 0:
            return None
        import math as _math

        out: list[dict] = []
        for idx, row in hist.iterrows():
            try:
                # yfinance yields NaN on non-trading days and for an
                # incomplete current bar. json.dumps writes that as bare
                # `NaN`, which is INVALID JSON — the Gemini API rejects
                # the whole request with 400 INVALID_ARGUMENT and the
                # user sees "something broke the model" (2026-07-29).
                # Drop any bar that isn't fully real.
                o = float(row["Open"])
                h = float(row["High"])
                lo = float(row["Low"])
                c = float(row["Close"])
                if any(_math.isnan(v) or _math.isinf(v)
                       for v in (o, h, lo, c)):
                    continue
                try:
                    vol = int(row.get("Volume") or 0)
                except Exception:
                    vol = 0
                out.append({
                    "date": str(idx)[:10],
                    "open": round(o, 4),
                    "high": round(h, 4),
                    "low": round(lo, 4),
                    "close": round(c, 4),
                    "volume": vol,
                })
            except Exception:
                continue
        return out or None
    except Exception as e:
        log.warning(f"price history fetch failed for {symbol}: {e}")
        return None


# ---- a quote on the day of a stock split ------------------------------------
# A split takes effect before the open, and for hours the feeds still give
# the unsplit price as the previous close. On 2026-11-20 the bot posted
# "SNDK $87.88 pre-market, -88.4% from the last close": $755.16 was the
# close before an 8-for-1 split, and the move was about -7%. Yahoo's daily
# history was already restated that morning, so the previous close is
# checked against it whenever a move is too large to be an ordinary session.

# price / previous close outside this band is checked against a split
SPLIT_SUSPECT = (0.6, 1.6)
# the feed's previous close over the restated one: a split, not a rounding gap
_SPLIT_FACTOR = (0.7, 1.4)


def split_label(factor: float) -> str:
    """'8-for-1 split', '1-for-10 reverse split', '3-for-2 split', or plain
    'stock split' when the factor is not a clean ratio."""
    for num, den in ((3, 2), (5, 2), (4, 3), (5, 4)):
        if abs(factor - num / den) < 0.02 * factor:
            return f"{num}-for-{den} split"
    if factor >= 1 and abs(factor - round(factor)) < 0.02 * factor:
        return f"{round(factor)}-for-1 split"
    if factor < 1 and abs(1 / factor - round(1 / factor)) < 0.02 / factor:
        return f"1-for-{round(1 / factor)} reverse split"
    return "stock split"


def split_base(price: float, prev_close: float, restated_close: float | None) -> tuple[float, str] | None:
    """(the previous close restated for a split, its label) when the feed's
    previous close is the unsplit price. None when the move is ordinary,
    when the history agrees with the feed (a real crash or spike), or when
    the restated close does not make the move ordinary either."""
    if not price or not prev_close or not restated_close:
        return None
    if SPLIT_SUSPECT[0] <= price / prev_close <= SPLIT_SUSPECT[1]:
        return None
    factor = prev_close / restated_close
    if _SPLIT_FACTOR[0] < factor < _SPLIT_FACTOR[1]:
        return None
    if not SPLIT_SUSPECT[0] <= price / restated_close <= SPLIT_SUSPECT[1]:
        return None
    return float(restated_close), split_label(factor)


def restated_last_close(symbol: str, now: datetime | None = None) -> float | None:
    """The last daily close before today in Yahoo's history, which is
    restated for splits. None when the history is unavailable."""
    from datetime import timedelta as _td
    from zoneinfo import ZoneInfo
    now = now or datetime.now(ZoneInfo("America/New_York"))
    today = now.date().isoformat()
    bars = fetch_price_history(symbol, (now.date() - _td(days=12)).isoformat(), adjust=False) or []
    before = [b for b in bars if b.get("date") and b["date"] < today and b.get("close")]
    return float(before[-1]["close"]) if before else None


def restate_quote(q: dict, base: float, label: str) -> None:
    """Rewrite one quote's previous close and its moves on the restated
    close, and say so on the quote."""
    old, price = float(q["prev_close"]), float(q["price"])
    q["prev_close"] = round(base, 4)
    rc = q.get("regular_session_close")
    if rc is not None and abs(float(rc) - old) <= 1e-6 * max(1.0, old):
        # before the open the latest close IS the previous close
        q["regular_session_close"] = rc = round(base, 4)
    if q.get("change_incl_after_hours_pct") is not None and rc is not None:
        # after hours: the session's own move, then the move with the late print
        q["change_pct"] = (float(rc) - base) / base * 100.0
        q["change_incl_after_hours_pct"] = (price - base) / base * 100.0
    else:
        q["change_pct"] = (price - base) / base * 100.0
    if rc is not None and q.get("extended_hours_change_pct") is not None and float(rc):
        q["extended_hours_change_pct"] = (price - float(rc)) / float(rc) * 100.0
    q["split_adjusted"] = label
    q["split_note"] = (f"prev_close and the moves are restated for a {label} that took effect after that close. "
                       f"The feed's own previous close was {old:,.2f}, the unsplit price.")


def volume_vs_average(symbol: str, now: datetime | None = None) -> dict | None:
    """Today's volume so far against the 20-session average, from the
    daily history (2026-10-18). During the session the latest bar is
    partial, so the payload says how far into the day it is."""
    from datetime import timedelta as _td
    from zoneinfo import ZoneInfo
    now = now or datetime.now(ZoneInfo("America/New_York"))
    bars = fetch_price_history(symbol, (now - _td(days=45)).strftime("%Y-%m-%d"))
    if not bars or len(bars) < 6:
        return None
    last = bars[-1]
    prior = [b["volume"] for b in bars[:-1] if b.get("volume")][-20:]
    if not prior or not last.get("volume"):
        return None
    avg = sum(prior) / len(prior)
    out = {"date": last["date"], "volume": int(last["volume"]),
           "avg_20d": int(avg), "pct_of_avg": round(last["volume"] / avg * 100)}
    if last["date"] == now.strftime("%Y-%m-%d"):
        open_t = now.replace(hour=9, minute=30, second=0, microsecond=0)
        mins = max(0, min(390, int((now - open_t).total_seconds() // 60)))
        out["session_minutes_elapsed"] = mins
        out["note"] = (f"volume so far today, {mins} of 390 session minutes in; "
                       "compare with the share of the day elapsed, not the full-day average")
    return out


def price_move_since(symbol: str, start_iso: str) -> dict | None:
    """{first, last, pct} move for `symbol` from `start_iso` to now, or
    None when history isn't available."""
    hist = fetch_price_history(symbol, start_iso)
    if not hist or len(hist) < 2:
        return None
    first = hist[0]["close"]
    last = hist[-1]["close"]
    if not first:
        return None
    return {
        "first": first,
        "last": last,
        "pct": round((last - first) / first * 100.0, 2),
    }


def score_lean_move(symbol: str, direction: str, start_iso: str) -> str | None:
    """A short, DIRECTION-AWARE outcome phrase for a trade lean — the
    honest close an exited board line needs ('went -5.2% against it')
    instead of vanishing silently. None when no price data (never
    fabricate an outcome)."""
    mv = price_move_since(symbol, start_iso)
    if not mv:
        return None
    pct = mv["pct"]
    is_short = (direction or "").strip().lower() in (
        "short", "sell", "fade", "trim"
    )
    # A short profits when price falls; a long when it rises.
    worked = (pct < 0) if is_short else (pct > 0)
    if abs(pct) < 0.5:
        return f"flat ({pct:+.1f}%) since flagged"
    if worked:
        return f"worked, {abs(pct):.1f}% in its favor"
    return f"went {abs(pct):.1f}% against it"


def _fetch_yahoo_options_chain(
    symbol: str,
    expiration_iso: str | None = None,
) -> dict | None:
    """Fetch the options chain for `symbol` via yfinance.

    Yahoo's v7/v8 endpoints introduced a session-crumb (CSRF) gate
    around 2024; raw urllib calls hit HTTP 401 from datacenter IPs.
    yfinance handles the crumb-session dance internally so we don't
    have to replicate it.

    Without `expiration_iso`, returns the chain for the nearest
    expiration plus the full list of available expirations (so the
    caller can re-call for a further-out one). With `expiration_iso`,
    returns that specific expiration's chain.

    Returns dict with:
      - underlying_symbol     : "SPY"
      - underlying_spot_price : current spot from yf info
      - expiration_dates      : list[str] (ISO YYYY-MM-DD, sorted)
      - chain                 : {"expiration_iso", "calls": [...], "puts": [...]}
        where each option is a dict (keys: strike, openInterest,
        volume, impliedVolatility, bid, ask, lastPrice, contractSymbol)
      - source                : "yahoo"

    Or None on fetch/parse failure (yfinance is generally reliable
    but can still hit Yahoo rate limits intermittently).
    """
    try:
        import yfinance as yf
    except ImportError as e:
        log.warning(f"yfinance not installed: {e}")
        return None

    try:
        ticker = yf.Ticker(symbol)
        expirations = list(ticker.options or [])
        if not expirations:
            # yfinance answers an empty tuple both for "no listed
            # options" and for a rejected session crumb (401/403); the
            # spot tells them apart. With a spot, Yahoo answered and the
            # chain is genuinely absent; without one, Yahoo is down and
            # callers treat the chain as unknown (2026-09-02).
            spot = None
            try:
                spot = float(ticker.fast_info["last_price"])
            except Exception:
                pass
            return {
                "underlying_symbol": symbol.upper(),
                "underlying_spot_price": spot,
                "expiration_dates": [],
                "chain": {"expiration_iso": None, "calls": [], "puts": []},
                "source": "yahoo",
            }

        target_iso = expiration_iso if expiration_iso in expirations else expirations[0]
        chain_obj = ticker.option_chain(target_iso)

        # Underlying spot — try yf's fast_info (faster, less rate-limited)
        # then fall back to .info. Both can fail under heavy yahoo load;
        # spot may end up None and ATM IV becomes None downstream — but
        # call/put volume + OI + put-call ratios still work without spot.
        spot = None
        try:
            spot = float(ticker.fast_info["last_price"])
        except Exception:
            try:
                spot = float(ticker.info.get("regularMarketPrice") or 0) or None
            except Exception:
                pass

        def _trade_day(ts) -> str | None:
            """The New York day a contract last traded, None when not given."""
            try:
                if ts is None or ts != ts:
                    return None
                return ts.tz_convert("America/New_York").date().isoformat()
            except Exception:
                return None

        def _df_to_dicts(df):
            """Convert yfinance options DataFrame to list[dict] of just
            the fields we need. yfinance columns: strike, lastPrice, bid,
            ask, change, percentChange, volume, openInterest,
            impliedVolatility, inTheMoney, contractSize, currency."""
            if df is None or df.empty:
                return []
            out = []
            for _, row in df.iterrows():
                out.append({
                    "strike": float(row["strike"]),
                    "openInterest": (
                        int(row["openInterest"])
                        if row["openInterest"] == row["openInterest"]  # NaN check
                        else 0
                    ),
                    "volume": (
                        int(row["volume"])
                        if row["volume"] == row["volume"]
                        else 0
                    ),
                    "impliedVolatility": (
                        float(row["impliedVolatility"])
                        if row["impliedVolatility"] == row["impliedVolatility"]
                        else None
                    ),
                    "bid": (
                        float(row["bid"])
                        if row["bid"] == row["bid"] else None
                    ),
                    "ask": (
                        float(row["ask"])
                        if row["ask"] == row["ask"] else None
                    ),
                    "lastPrice": (
                        float(row["lastPrice"])
                        if row["lastPrice"] == row["lastPrice"] else None
                    ),
                    "last_trade_day": _trade_day(row.get("lastTradeDate")),
                })
            return out

        chain = {
            "expiration_iso": target_iso,
            "calls": _df_to_dicts(chain_obj.calls),
            "puts": _df_to_dicts(chain_obj.puts),
        }
        return {
            "underlying_symbol": symbol.upper(),
            "underlying_spot_price": spot,
            "expiration_dates": expirations,
            "chain": chain,
            "source": "yahoo",
        }
    except Exception as e:
        log.info(f"yfinance options-chain fetch for {symbol} failed: {e}")
        return None


def summarize_options_chain(raw: dict) -> dict:
    """Aggregate a single-expiration chain into LLM-ready summary stats.

    Takes the raw fetch result from `_fetch_yahoo_options_chain` and
    collapses the per-strike call/put lists into:
      - call_volume / put_volume   : sum across all strikes
      - call_oi / put_oi           : sum across all strikes
      - put_call_volume_ratio      : put_vol / call_vol
      - put_call_oi_ratio          : put_oi / call_oi
      - atm_iv                     : IV of the strike NEAREST to spot
                                     (averaged across the call + put at
                                     that strike when both exist)
      - num_call_strikes / num_put_strikes
      - expiration_iso             : 'YYYY-MM-DD'
      - underlying_spot_price      : passthrough

    Returns ratios rounded to 3 decimals, IV to 4 decimals. ATM IV is
    None if the chain has no strikes or no IV values.
    """
    chain = raw.get("chain") or {}
    calls = chain.get("calls") or []
    puts = chain.get("puts") or []
    spot = raw.get("underlying_spot_price")

    def _sum(items, key):
        return sum(int(it.get(key) or 0) for it in items)

    call_vol = _sum(calls, "volume")
    put_vol = _sum(puts, "volume")
    call_oi = _sum(calls, "openInterest")
    put_oi = _sum(puts, "openInterest")

    atm_iv = None
    if spot and (calls or puts):
        all_strikes = (
            [(c.get("strike"), c.get("impliedVolatility"), "call") for c in calls]
            + [(p.get("strike"), p.get("impliedVolatility"), "put") for p in puts]
        )
        all_strikes = [
            (s, iv) for s, iv, _ in all_strikes if s is not None and iv is not None
        ]
        if all_strikes:
            # Find the strike(s) closest to spot, then average IV of call + put
            min_dist = min(abs(s - spot) for s, _ in all_strikes)
            atm_ivs = [iv for s, iv in all_strikes if abs(s - spot) == min_dist]
            if atm_ivs:
                atm_iv = round(sum(atm_ivs) / len(atm_ivs), 4)

    exp_iso = chain.get("expiration_iso")

    # Outside market hours Yahoo serves every contract with a zero bid and
    # ask, zero open interest and a placeholder IV of 1e-05 (ACN, 01:30 ET
    # 2026-10-01: the bot reported "ATM IV 0.8%, zero open interest"). With
    # no live bid anywhere the quote fields are not data; the volumes are
    # the last session's and stay.
    live = any((c.get("bid") or 0) > 0 for c in calls + puts)
    if not live:
        call_oi = put_oi = 0
        atm_iv = None

    return {
        "live_quotes": live,
        "underlying_symbol": raw.get("underlying_symbol"),
        "underlying_spot_price": spot,
        "expiration_iso": exp_iso,
        "call_volume": call_vol,
        "put_volume": put_vol,
        "call_oi": call_oi if live else None,
        "put_oi": put_oi if live else None,
        "put_call_volume_ratio": (
            round(put_vol / call_vol, 3) if call_vol else None
        ),
        "put_call_oi_ratio": (
            round(put_oi / call_oi, 3) if call_oi else None
        ),
        "atm_iv": atm_iv,
        "num_call_strikes": len(calls),
        "num_put_strikes": len(puts),
        "source": raw.get("source", "yahoo"),
        **_straddle_move(calls, puts, spot),
    }


def _straddle_move(calls: list, puts: list, spot) -> dict:
    """The move the at-the-money straddle prices through this expiration,
    in dollars and percent of spot (2026-09-30): "121% IV" is a figure a
    reader cannot use, "the market prices about $14, 7.7%, either way by
    Friday" is. Empty when either leg lacks a real two-sided quote."""
    from report.implied_move import _mid, _nearest_strike
    if not spot or spot <= 0 or not calls or not puts:
        return {}
    strike = _nearest_strike(calls, spot)
    call = next((c for c in calls if c.get("strike") == strike), None)
    put = next((p for p in puts if p.get("strike") == strike), None)
    cm, pm = (_mid(call) if call else None), (_mid(put) if put else None)
    if cm is None or pm is None:
        return {}
    straddle = cm + pm
    return {"atm_strike": strike, "implied_move_dollars": round(straddle, 2),
            "implied_move_pct": round(straddle / float(spot) * 100, 1)}


def _fetch_finnhub_quote(symbol: str) -> dict | None:
    """Fetch price + pct change for a symbol via Finnhub /quote.

    Returns dict with 'price', 'prev_close', 'change_pct' or None on failure.
    Finnhub response fields: c=current, pc=prev close, dp=pct change.
    """
    from config import settings
    key = settings.finnhub_api_key
    if not key:
        return None
    url = f"https://finnhub.io/api/v1/quote?symbol={urllib.parse.quote(symbol)}&token={urllib.parse.quote(key)}"
    data = _fetch_json(url)
    if not data or not isinstance(data, dict):
        return None
    price = data.get("c")
    prev_close = data.get("pc")
    pct = data.get("dp")  # already in percent form
    if price is None or price == 0:
        return None
    # t: unix seconds of the last trade. A stock that has not traded since an
    # earlier session still returns that session's price and move.
    return {"price": price, "prev_close": prev_close, "change_pct": pct, "as_of": data.get("t")}


def _fetch_traditional_markets() -> dict:
    """Fetch traditional market quotes via Finnhub, spaced to avoid bursts."""
    import time
    out = {}
    for ticker in _FINNHUB_TICKERS:
        data = _fetch_finnhub_quote(ticker)
        if data:
            mark_distribution(ticker, data)
            out[ticker] = data
        time.sleep(0.15)  # Finnhub free tier = 60 calls/min; 0.15s is conservative
    return out


# ---- a fund's move on its ex-dividend day -----------------------------------
# A fund's price drops by its distribution on the ex-dividend date, and the
# feed's previous close is not adjusted for it. On 2026-12-22 the pulse said
# $UUP "fell 2.62% Monday": 12-21 was its ex-dividend date ($0.7132, its
# yearly distribution), and counting the payout the fund was down about 0.3%.
# Every fund the snapshot quotes is checked against Yahoo's dividend record
# for the day of its last trade.

_DIV_CACHE: dict = {}  # symbol -> (fetched_at, {date_iso: amount})
_DIV_CACHE_TTL_S = 6 * 3600


def recent_distributions(symbol: str) -> dict[str, float]:
    """{ex-date: amount per share} over the last month, from Yahoo. Empty on
    any failure: no figure is better than a guessed one."""
    import time
    hit = _DIV_CACHE.get(symbol)
    if hit and time.monotonic() - hit[0] < _DIV_CACHE_TTL_S:
        return hit[1]
    found: dict[str, float] = {}
    try:
        import yfinance as yf
        hist = yf.Ticker(symbol).history(period="1mo", auto_adjust=False, actions=True)
        if hist is not None and "Dividends" in getattr(hist, "columns", []):
            for idx, amount in hist["Dividends"].items():
                if amount and float(amount) > 0:
                    found[str(idx)[:10]] = float(amount)
    except Exception as e:
        log.warning(f"dividend lookup failed for {symbol}: {e}")
        return {}
    _DIV_CACHE[symbol] = (time.monotonic(), found)
    return found


def mark_distribution(symbol: str, q: dict) -> None:
    """When the quote's last trade is on the fund's ex-dividend date, put the
    distribution on the quote and the move with the payout counted back."""
    from datetime import timezone
    from zoneinfo import ZoneInfo
    try:
        price, prev = float(q["price"]), float(q["prev_close"])
        day = datetime.fromtimestamp(int(q["as_of"]), timezone.utc).astimezone(
            ZoneInfo("America/New_York")).date().isoformat()
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return
    if not prev:
        return
    amount = recent_distributions(symbol).get(day)
    if not amount:
        return
    q["distribution"] = round(amount, 4)
    q["ex_dividend_date"] = day
    q["change_with_distribution_pct"] = round((price + amount - prev) / prev * 100.0, 2)


def _session_label(now_et: datetime) -> tuple[str, str]:
    """Classify the current NYSE session.

    Returns (short_code, explanatory_line) pair. short_code one of:
    - 'PRE-MARKET', 'OPEN', 'AFTER-HOURS', 'WEEKEND-CLOSED'

    A full market holiday is 'WEEKEND-CLOSED' too (the code means "no
    session today": the last print is the last session's close), and the
    regular session ends at 1:00 PM on an early-close day. Until
    2026-11-22 only weekends were known here, so a quote on Thanksgiving
    would have read as a live session's move, and one at 2 PM on the
    half day after it as still trading. `last_session_day` names the day
    the close belongs to.
    """
    # NOTE: the session label applies to US equities/bonds/futures. Crypto trades
    # 24/7/365, so crypto % is ALWAYS a live current-day move regardless of session.
    WEEKEND_NOTE = (
        "Markets CLOSED (weekend). Traditional markets (stocks/bonds/oil/gold/DXY) "
        "haven't traded since Friday 4pm ET — the % changes below reflect Friday's full session. "
        "Do NOT describe traditional-market % as 'today's' moves. "
        "Crypto trades 24/7 and its % IS a live current-day move — describe crypto as 'today's' normally."
    )
    PRE_MARKET_NOTE = (
        "Markets PRE-OPEN (before 9:30 AM ET). US CASH EQUITIES haven't opened yet — "
        "the stock %s below reflect YESTERDAY'S full session, not today. Phrase stock levels "
        "as 'heading into today's open' or 'yesterday's close left $SPY up X%'. "
        "IMPORTANT: do NOT write 'crypto is the only thing trading' / 'the one thing actually "
        "moving' / 'the only market open' — that's WRONG. Equity-index futures, Treasury futures, "
        "oil futures, and FX all trade pre-market; only the US cash stock market is closed. "
        "Crypto trades 24/7 so its % IS a live today's-move (describe it as 'today's' normally), "
        "but it is NOT 'the only thing trading'. If crypto moved overnight, note it as a live "
        "data point alongside the yesterday's-close stock levels — not as 'the only live market'."
    )
    OPEN_NOTE = (
        "Markets currently OPEN (regular session). Traditional-market % reflects today's session-to-date move "
        "from yesterday's close. Crypto % reflects today's move since 00:00 UTC."
    )
    AFTER_HOURS_NOTE = (
        "Markets CLOSED — after-hours (post 4 PM ET). Traditional-market % reflects today's full regular session (final). "
        "Crypto trades 24/7 — its % reflects today's move since 00:00 UTC."
    )

    import world_context as _wc
    today = now_et.date().isoformat()
    # Weekend
    if now_et.weekday() >= 5:  # Sat=5, Sun=6
        last = last_session_day(now_et)
        if last.weekday() == 4:
            return ("WEEKEND-CLOSED", WEEKEND_NOTE)
        # the Friday was a holiday: the last session is an earlier day
        return ("WEEKEND-CLOSED", WEEKEND_NOTE.replace("Friday 4pm ET", f"{last:%A}'s close")
                .replace("Friday's full session", f"{last:%A}'s full session"))
    holiday = _wc.is_us_market_holiday(today)
    if holiday:
        last = last_session_day(now_et)
        return ("WEEKEND-CLOSED", (
            f"Markets CLOSED today ({holiday}, a market holiday). Traditional markets "
            f"(stocks/bonds/oil/gold/DXY) haven't traded since {last:%A}'s close — the % changes below "
            f"reflect {last:%A}'s full session. Do NOT describe traditional-market % as 'today's' moves. "
            "Crypto trades 24/7 and its % IS a live current-day move — describe crypto as 'today's' normally."))
    # Weekday session
    hm = (now_et.hour, now_et.minute)
    close = _wc.market_close_time(today)
    if hm < (9, 30):
        last = last_session_day(now_et)
        if (now_et.date() - last).days == 1:
            return ("PRE-MARKET", PRE_MARKET_NOTE)
        # Monday, or the morning after a holiday: "yesterday" had no session
        return ("PRE-MARKET", PRE_MARKET_NOTE.replace("YESTERDAY'S full session", f"{last:%A}'s full session")
                .replace("yesterday's close", f"{last:%A}'s close"))
    if hm < close:
        if close != (16, 0):
            return ("OPEN", OPEN_NOTE + " Today is an early close: the regular session ends at 1:00 PM ET.")
        return ("OPEN", OPEN_NOTE)
    if close != (16, 0):
        return ("AFTER-HOURS", AFTER_HOURS_NOTE.replace(
            "post 4 PM ET", "the market closed early today, at 1:00 PM ET"))
    return ("AFTER-HOURS", AFTER_HOURS_NOTE)


def last_session_day(now_et: datetime):
    """The date of the session a quote's last regular-session print belongs
    to: today once today's session has opened, else the last trading day
    before today."""
    import world_context as _wc
    from datetime import date as _date
    today = now_et.date()
    if _wc.is_trading_day(today.isoformat()) and (now_et.hour, now_et.minute) >= (9, 30):
        return today
    return _date.fromisoformat(_wc.previous_trading_day(today.isoformat()))


# Yahoo yield-index symbols. NOTE: although the old CBOE convention
# quoted these indices at yield × 10, Yahoo's v8 chart endpoint returns
# the ACTUAL yield directly (^TNX = 4.53 means the 10Y yields 4.53%).
# Verified live on prod 2026-06-09: raw values 4.25 / 4.53 / 5.01
# matched the pulse-narrated levels exactly ("30Y briefly breached 5%").
# An initial /10 scaling based on the CBOE convention produced 0.453%
# — don't reintroduce it. 2Y has no reliable Yahoo index symbol —
# omitted rather than proxied.
_YIELD_SYMBOLS = {
    "^FVX": "5Y",
    "^TNX": "10Y",
    "^TYX": "30Y",
}


def _fetch_treasury_yields() -> dict[str, dict]:
    """Fetch live US Treasury yields via Yahoo's yield indices.

    Added 2026-06-09 — end-to-end review found the pulse discusses
    Treasury yields and curve shape constantly (research quotes them in
    nearly every macro piece) but the live snapshot only carried $TLT,
    a long-duration ETF whose price is a noisy proxy. Traders reading
    "the 30Y broke 5%" in INSIGHTS could not verify it against the
    snapshot. This gives RECAP/AUDIT the actual yield levels.

    Returns {tenor: {"yield_pct": float, "change_bps": float|None}}
    e.g. {"10Y": {"yield_pct": 4.44, "change_bps": +3.2}}.
    Empty dict on total failure — caller renders nothing rather than
    stale numbers.
    """
    out: dict[str, dict] = {}
    for symbol, tenor in _YIELD_SYMBOLS.items():
        try:
            yh = _fetch_yahoo_extended_hours(symbol)
        except Exception as e:
            log.info(f"treasury yield fetch {symbol} failed: {e}")
            continue
        if not yh or yh.get("last_price") is None:
            continue
        # Yahoo's v8 chart endpoint returns the actual yield (4.53 =
        # 4.53%) — no scaling. See _YIELD_SYMBOLS comment.
        yield_pct = round(float(yh["last_price"]), 3)
        change_bps = None
        prev = yh.get("prev_close")
        if prev:
            # Δ percentage points × 100 = bps (4.53 → 4.55 = +2 bps)
            change_bps = round((float(yh["last_price"]) - float(prev)) * 100.0, 1)
        # Sanity bound: US Treasury yields live in (0, 20). A value
        # outside that band means the quoting convention changed (e.g.,
        # Yahoo reverting to CBOE ×10) — drop rather than publish a
        # wrong-scale number into the pulse.
        if not (0.0 < yield_pct < 20.0):
            log.warning(
                f"treasury yield {tenor} out of sane range "
                f"({yield_pct}) — dropping; check quoting convention"
            )
            continue
        out[tenor] = {"yield_pct": yield_pct, "change_bps": change_bps}
    return out


def fetch_market_snapshot() -> str:
    """Return a human-readable snapshot of current market levels for the prompt."""
    import pytz
    crypto = _fetch_crypto()
    traditional = _fetch_traditional_markets()
    yields = _fetch_treasury_yields()

    et = pytz.timezone("America/New_York")
    now_et = datetime.utcnow().replace(tzinfo=pytz.UTC).astimezone(et)
    ts = now_et.strftime("%Y-%m-%d %H:%M %Z")
    session_code, session_note = _session_label(now_et)
    lines = [f"CURRENT MARKET DATA (as of {ts}, session: {session_code}):", session_note, ""]

    # Label the % column based on session so Gemini doesn't call it "today's" when it isn't
    _last = last_session_day(now_et)
    pct_label = {
        "OPEN": "session-to-date",
        "AFTER-HOURS": "today's session",
        # the day named: on a Monday morning or after a holiday it is not yesterday
        "PRE-MARKET": f"{_last:%A}'s session",
        "WEEKEND-CLOSED": f"{_last:%A}'s session",
    }.get(session_code, "last session")

    if traditional:
        lines.append(f"Traditional markets (% shown = {pct_label}):")
        for ticker, data in traditional.items():
            price = data.get("price")
            pct = data.get("change_pct")
            if price is None:
                continue
            pct_str = f"{pct:+.2f}%" if pct is not None else "n/a"
            line = f"  ${ticker}: ${price:,.2f} ({pct_str} {pct_label})"
            if data.get("distribution"):
                line += (f" EX-DIVIDEND that session: the price fell by its ${data['distribution']:,.4f} "
                         f"distribution, so counting the payout the move was "
                         f"{data['change_with_distribution_pct']:+.2f}%. Report that figure, "
                         f"not the price change, as the fund's move.")
            lines.append(line)
        lines.append("")

    if yields:
        # Real yield levels, not the $TLT proxy. Research quotes yields
        # constantly; this lets RECAP/AUDIT ground them in live numbers.
        lines.append("US Treasury yields (live via Yahoo yield indices; change = vs prior close):")
        for tenor in ("5Y", "10Y", "30Y"):
            data = yields.get(tenor)
            if not data:
                continue
            chg = data.get("change_bps")
            chg_str = f" ({chg:+.1f} bps)" if chg is not None else ""
            lines.append(f"  {tenor}: {data['yield_pct']:.2f}%{chg_str}")
        # Curve spread when both legs present — the steepness read the
        # research references as "the curve" without a number.
        if "10Y" in yields and "30Y" in yields:
            spread = round(
                (yields["30Y"]["yield_pct"] - yields["10Y"]["yield_pct"]) * 100
            )
            lines.append(f"  30Y-10Y spread: {spread:+d} bps")
        lines.append("")

    if crypto:
        # Crypto daily % is anchored at 00:00 UTC = 8pm ET prior day (during EDT).
        # Matches the way crypto desks / Coinglass / daily candles compute "day change."
        lines.append("Crypto (% shown = since 00:00 UTC today, which is 8pm ET yesterday during EDT):")
        for name, data in crypto.items():
            price = data.get("price")
            if price is None:
                continue
            utc_day = data.get("change_utc_day")
            rolling_24h = data.get("change_24h_rolling")
            # Prefer UTC-day anchor; fall back to 24h rolling only if midnight fetch failed
            if utc_day is not None:
                pct_str = f"{utc_day:+.2f}% UTC-day"
            elif rolling_24h is not None:
                pct_str = f"{rolling_24h:+.2f}% (rolling 24h — UTC-day unavailable)"
            else:
                pct_str = "% unavailable"
            lines.append(f"  ${name}: ${price:,.0f} ({pct_str})")
        lines.append("")

    if not crypto and not traditional:
        lines.append("(Market data unavailable — using research-quoted numbers.)")

    return "\n".join(lines)
