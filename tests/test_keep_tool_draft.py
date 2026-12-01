"""A draft built on the turn's own data stands instead of the search-only
retry (2026-12-01, audit run 14 A5, A12, A20)."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from discord_bot import bot as B  # noqa: E402

EVIDENCE = ('{"symbol": "ICP", "price": 2.004, "prev_close": 1.95, "change_pct": 2.77} '
            '{"week52_high": 4.12, "market_cap": 1050000000}')


def test_a_draft_on_tool_data_stands_and_loses_its_unsourced_line():
    draft = ("→ **ICP** closed at **$2.004**, up 2.77% on the day.\n\n"
             "→ It sits well under its 52-week high of $4.12, with a market cap near $1.05B.\n\n"
             "→ Analysts see fair value at $3.75.")
    kept = B._keep_tool_draft(draft, EVIDENCE)
    assert kept is not None
    text, cut = kept
    assert cut == 1 and "$3.75" not in text and "$2.004" in text and "$4.12" in text


def test_a_draft_mostly_unsourced_goes_to_the_retry():
    draft = ("→ **ICP** closed at **$2.004**.\n\n→ Revenue was $812M, up 14%, with margins at 31%.")
    assert B._keep_tool_draft(draft, EVIDENCE) is None


def test_a_draft_with_no_figures_goes_to_the_retry():
    assert B._keep_tool_draft("→ The market is closed tomorrow for the holiday.", EVIDENCE) is None


def test_chat_search_is_not_a_data_tool():
    assert not B._data_tool_answered([{"tool": "search_chat_messages", "status": "ok"}])
    assert B._data_tool_answered([{"tool": "lookup_market_price", "status": "ok"}])
    assert not B._data_tool_answered([{"tool": "lookup_market_price", "status": "no_data"}])
