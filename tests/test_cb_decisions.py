"""The BoE's and the ECB's decided rate on the pulse's calendar rows (2026-12-17).

That morning the pulse listed both decisions as released with only the
forecasts. ForexFactory carries no actuals, and neither bank's rate series
shows a decision on its own day, so the rate is read from the release.
"""
from datetime import datetime
from unittest.mock import patch

from report import cb_decisions as C

# The sentence of the ECB's release of 2026-12-17, as published.
ECB_2026_12_17 = (
    "<p>The Governing Council today decided to raise the three key ECB interest rates by "
    "25 basis points.</p><p>Accordingly, the interest rates on the deposit facility, the main "
    "refinancing operations and the marginal lending facility will be increased to 2.75%, "
    "2.90% and 3.15% respectively, with effect from 23 December 2026.</p>")

# Older order (2023) and the unchanged wording.
ECB_OLD_ORDER = (
    "Accordingly, the interest rates on the main refinancing operations, the marginal lending "
    "facility and the deposit facility will be increased to 4.50%, 4.75% and 4.00% "
    "respectively, with effect from 20 September 2023.")
ECB_UNCHANGED = (
    "The interest rates on the deposit facility, the main refinancing operations and the "
    "marginal lending facility will remain unchanged at 2.00%, 2.15% and 2.40% respectively.")

BOE_FEED = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Bank Rate maintained at 4% - December 2026 Monetary Policy Summary and Minutes</title>
<pubDate>Thu, 17 Dec 2026 12:00:00 Z</pubDate><link>https://www.bankofengland.co.uk/x</link></item>
<item><title>Bank rate increased to 4% - November 2026 Monetary Policy Summary and Minutes</title>
<pubDate>Thu, 05 Nov 2026 12:00:00 Z</pubDate><link>https://www.bankofengland.co.uk/y</link></item>
</channel></rss>"""

ECB_FEED = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Monetary policy decisions</title><pubDate>Thu, 17 Dec 2026 14:15:00 +0100</pubDate>
<link>https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp261217.en.html</link></item>
</channel></rss>"""


def _reset():
    C._FEEDS.clear()
    C._DECIDED.clear()


def _fake_get(pages):
    calls = []

    def get(url):
        calls.append(url)
        return pages.get(url)
    return get, calls


def test_the_ecb_sentence_gives_the_main_refinancing_rate_in_either_order():
    assert C.ecb_mro_from_release(ECB_2026_12_17) == 2.90
    assert C.ecb_mro_from_release(ECB_OLD_ORDER) == 4.50
    assert C.ecb_mro_from_release(ECB_UNCHANGED) == 2.15


def test_an_ecb_page_without_the_sentence_reads_nothing():
    assert C.ecb_mro_from_release("<p>The Governing Council will meet again on 4 February.</p>") is None
    # rates out of their order are a misread, not a decision
    assert C.ecb_mro_from_release(
        "The interest rates on the deposit facility, the main refinancing operations and the "
        "marginal lending facility will be 3.15%, 2.90% and 2.75%.") is None


def test_boe_titles():
    assert C.boe_rate_from_title("Bank Rate maintained at 4% - December 2026 Monetary Policy Summary") == 4.0
    assert C.boe_rate_from_title("Bank rate increased to 4% - November 2026") == 4.0
    assert C.boe_rate_from_title("Bank Rate reduced to 3.75% - August 2026") == 3.75
    assert C.boe_rate_from_title("Monetary Policy Report - November 2026") is None


def _rows():
    return [
        {"event": "BoE Interest Rate Decision", "country": "GB", "time": "2026-12-17T12:00:00",
         "actual": None, "estimate": 4.0, "prev": 4.0, "unit": "%"},
        {"event": "ECB Interest Rate Decision", "country": "EU", "time": "2026-12-17T13:15:00",
         "actual": None, "estimate": 2.65, "prev": 2.65, "unit": "%"},
        {"event": "BoJ Interest Rate Decision", "country": "JP", "time": "2026-12-19T03:00:00",
         "actual": None, "unit": "%"},
    ]


def test_the_pulse_rows_of_2026_12_17_get_both_decisions():
    _reset()
    get, _ = _fake_get({C.BOE_FEED_URL: BOE_FEED, C.ECB_FEED_URL: ECB_FEED,
                        "https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp261217.en.html":
                            ECB_2026_12_17.encode()})
    with patch.object(C, "_get", get):
        out = C.enrich_rows_with_cb_actuals(_rows(), now=datetime(2026, 12, 17, 15, 0))
    assert out[0]["actual"] == 4.0 and out[0]["actual_source"] == "boe:release"
    assert out[1]["actual"] == 2.90 and out[1]["actual_source"] == "ecb:release"
    assert out[2]["actual"] is None


def test_a_release_from_another_day_is_not_this_rows_decision():
    """Before the BoE posts December's decision, November's title is in the
    feed: it must not become December's actual."""
    _reset()
    feed = BOE_FEED.replace(b"17 Dec 2026", b"18 Dec 2026")
    get, _ = _fake_get({C.BOE_FEED_URL: feed, C.ECB_FEED_URL: b"<rss><channel/></rss>"})
    with patch.object(C, "_get", get):
        out = C.enrich_rows_with_cb_actuals(_rows(), now=datetime(2026, 12, 17, 15, 0))
    assert out[0]["actual"] is None and out[1]["actual"] is None


def test_a_row_still_ahead_fetches_nothing():
    _reset()
    get, calls = _fake_get({})
    with patch.object(C, "_get", get):
        out = C.enrich_rows_with_cb_actuals(_rows(), now=datetime(2026, 12, 17, 11, 0))
    assert calls == [] and all(r["actual"] is None for r in out)


def test_a_dead_feed_leaves_the_rows_alone():
    _reset()
    get, _ = _fake_get({})
    with patch.object(C, "_get", get):
        out = C.enrich_rows_with_cb_actuals(_rows(), now=datetime(2026, 12, 17, 15, 0))
    assert all(r["actual"] is None for r in out)


def test_only_the_pulse_context_reads_the_releases():
    import inspect
    from report import news_data
    src = inspect.getsource(news_data._fetch_economic_events_raw)
    i = src.index("if patient:")
    assert src.index("enrich_rows_with_cb_actuals", i) > i


# The BoJ (2026-12-18): the statement of 2026-12-18 as published, first point.
BOJ_2026_12_18 = (
    "1. At the Monetary Policy Meeting held today, the Policy Board of the Bank of Japan decided, by\n"
    "a 7-2 majority vote, to set the following guideline for money market operations for the\n"
    "intermeeting period: [Note]\n"
    "The Bank will encourage the uncollateralized overnight call rate to remain at around 1.5\n"
    "percent.1\n")
BOJ_STATEMENT_URL = "http://www.boj.or.jp/en/mopo/mpmdeci/mpr_2026/k261218a.pdf"
BOJ_FEED = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Change in the Guideline for Money Market Operations</title>
<pubDate>Fri, 18 Dec 2026 12:40:00 +0900</pubDate>
<link>http://www.boj.or.jp/en/mopo/mpmdeci/mpr_2026/k261218a.pdf</link></item>
<item><title>(Reference) Change in the Guideline for Money Market Operations (December 2026 MPM)</title>
<pubDate>Fri, 18 Dec 2026 11:53:00 +0900</pubDate>
<link>http://www.boj.or.jp/en/mopo/mpmdeci/mpr_2026/k261218b.pdf</link></item>
</channel></rss>"""


def _pdf(text: str) -> bytes:
    import pymupdf
    doc = pymupdf.open()
    doc.new_page().insert_text((40, 60), text, fontsize=9)
    return doc.tobytes()


def test_boj_statement_wordings():
    assert C.boj_rate_from_statement(BOJ_2026_12_18) == 1.5
    assert C.boj_rate_from_statement(
        "The Bank will encourage the uncollateralized overnight call rate to remain at "
        "around 0.5 percent.") == 0.5
    # the 2024 range is not one rate
    assert C.boj_rate_from_statement(
        "The Bank will encourage the uncollateralized overnight call rate to remain at "
        "around 0 to 0.1 percent.") is None


def test_the_boj_row_of_2026_12_18_gets_the_hike():
    _reset()
    rows = [{"event": "BoJ Interest Rate Decision", "country": "JP",
             "time": "2026-12-18T02:53:00", "estimate": 1.5, "prev": 1.25, "actual": None}]
    get, calls = _fake_get({C.BOJ_FEED_URL: BOJ_FEED, BOJ_STATEMENT_URL: _pdf(BOJ_2026_12_18)})
    with patch.object(C, "_get", get):
        out = C.enrich_rows_with_cb_actuals(rows, now=datetime(2026, 12, 18, 13, 0))
    assert out[0]["actual"] == 1.5 and out[0]["actual_source"] == "boj:release"
    assert not any(u.endswith("k261218b.pdf") for u in calls)   # the reference copy


def test_a_boj_statement_from_another_day_is_not_this_rows_decision():
    _reset()
    rows = [{"event": "BoJ Interest Rate Decision", "country": "JP",
             "time": "2027-01-22T03:00:00", "actual": None}]
    get, _ = _fake_get({C.BOJ_FEED_URL: BOJ_FEED, BOJ_STATEMENT_URL: _pdf(BOJ_2026_12_18)})
    with patch.object(C, "_get", get):
        out = C.enrich_rows_with_cb_actuals(rows, now=datetime(2027, 1, 22, 13, 0))
    assert out[0]["actual"] is None


def test_a_tentative_boj_row_dated_the_day_before_still_matches():
    _reset()
    rows = [{"event": "BoJ Interest Rate Decision", "country": "JP",
             "time": "2026-12-17T05:00:00", "actual": None}]
    feed = BOJ_FEED.replace(b"Change in the Guideline for Money Market Operations</title>",
                            b"Statement on Monetary Policy (December 2026 MPM)</title>", 1)
    get, _ = _fake_get({C.BOJ_FEED_URL: feed, BOJ_STATEMENT_URL: _pdf(BOJ_2026_12_18)})
    with patch.object(C, "_get", get):
        out = C.enrich_rows_with_cb_actuals(rows, now=datetime(2026, 12, 18, 13, 0))
    assert out[0]["actual"] == 1.5
