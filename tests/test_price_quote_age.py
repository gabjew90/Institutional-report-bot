"""The model's own price tool: index names and the age of a quote
(2026-12-01, audit run 14 A3, A4 and A6)."""
import asyncio
import pathlib
import sys
from datetime import date, datetime, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from discord_bot import ask_tools as T  # noqa: E402
from discord_bot import price_block as PB  # noqa: E402
from report import market_data as MD  # noqa: E402

FRI = date(2026, 11, 27)
MON = date(2026, 11, 30)


def _ts(d: date, hour_utc: int = 21) -> int:
    return int(datetime(d.year, d.month, d.day, hour_utc, tzinfo=timezone.utc).timestamp())


def test_index_names_are_priced_as_the_index():
    assert T._index_alias("VIX") == "^VIX"
    assert T._index_alias("NDX") == "^NDX"
    assert T._index_alias("SPX") == "^GSPC"
    assert T._index_alias("DOW") == "DOW"      # Dow Inc. is listed
    assert T._index_alias("AAPL") == "AAPL"


def test_a_quote_from_an_earlier_session_is_labelled_with_its_day():
    q = T.mark_last_trade({"symbol": "ACCH", "price": 0.05, "change_pct": 25.0}, FRI, MON)
    assert q["data_freshness"] == "last_trade" and q["last_trade_date"] == "2026-11-27"
    assert "change_pct" not in q and q["change_on_last_trade_day_pct"] == 25.0
    same = T.mark_last_trade({"symbol": "NVDA", "price": 180.0, "change_pct": 1.0}, MON, MON)
    assert same["change_pct"] == 1.0 and "last_trade_date" not in same
    assert T._et_date(0) is None
    # Finnhub's date stamp for a thin stock is midnight UTC of the trading day
    assert T._et_date(_ts(FRI, 0)) == FRI
    assert T._et_date(_ts(FRI, 21)) == FRI


def test_the_posted_line_names_the_day():
    q = T.mark_last_trade({"symbol": "ACCH", "price": 0.05, "change_pct": 25.0, "source": "finnhub"}, FRI, MON)
    line = PB.quote_line(q, "OPEN")
    assert line == "→ **ACCH** last traded **Fri Nov 27** at **$0.05** (+25.0% that day), with no trade since."
    assert "today" not in line


def _run(monkeypatch, symbols, finnhub=None, yahoo=None):
    monkeypatch.setattr(MD, "last_session_day", lambda now: MON)
    monkeypatch.setattr(MD, "_session_label", lambda now: ("OPEN", ""))
    monkeypatch.setattr(MD, "_fetch_finnhub_quote", lambda s: (finnhub or {}).get(s))
    monkeypatch.setattr(MD, "_fetch_yahoo_extended_hours", lambda s: (yahoo or {}).get(s))
    return asyncio.run(T._execute_market_price({"symbols": symbols}))


def test_tool_labels_a_stale_finnhub_quote(monkeypatch):
    res = _run(monkeypatch, ["ACCH"],
               finnhub={"ACCH": {"price": 0.05, "prev_close": 0.04, "change_pct": 25.0, "as_of": _ts(FRI)}})
    q = res["quotes"][0]
    assert q["data_freshness"] == "last_trade" and q["last_trade_date"] == "2026-11-27", q


def test_tool_takes_yahoos_later_trade_over_a_stale_finnhub_quote(monkeypatch):
    res = _run(monkeypatch, ["ACCH"],
               finnhub={"ACCH": {"price": 0.05, "prev_close": 0.04, "change_pct": 25.0, "as_of": _ts(FRI)}},
               yahoo={"ACCH": {"last_price": 0.06, "last_timestamp": _ts(MON, 16), "last_session": "regular",
                               "regular_close": 0.06, "prev_close": 0.05}})
    q = res["quotes"][0]
    assert q["source"] == "yahoo" and q["price"] == 0.06 and round(q["change_pct"]) == 20, q
    assert q["data_freshness"] == "live_regular_session"


def test_tool_prices_vix_by_its_name(monkeypatch):
    res = _run(monkeypatch, ["VIX"],
               yahoo={"^VIX": {"last_price": 40.03, "last_timestamp": _ts(MON, 16), "last_session": "regular",
                               "regular_close": 40.03, "prev_close": 26.0}})
    q = res["quotes"][0]
    assert q["symbol"] == "^VIX" and q["price"] == 40.03, q
