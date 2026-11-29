"""Where each fact of a posted /ask answer came from (discord_bot/answer_trace.py,
2026-11-29). The cases are the shapes of the 2026-11-29 audit's findings,
with neutral text in place of member messages."""
import json
from types import SimpleNamespace as NS

from discord_bot import answer_trace as T

PRICES = '{"quotes": [{"symbol": "SPY", "change_pct": -1.1519}, {"symbol": "QQQ", "change_pct": -2.8278}]}'


def test_a_figure_no_payload_carries_is_listed():
    # audit A4: the index moves were the feed's, the volatility level was not
    answer = ("→ **QQQ -2.8%** and **SPY -1.2%** as tech sells off\n\n"
              "→ Volatility index pinned near 38.5 into the holiday")
    t = T.trace(answer, PRICES, data_evidence=PRICES)
    assert t["figures"] == 3 and t["unsourced_figures"] == ["38.5"]
    assert not T.clean(t)


def test_a_line_code_posted_is_not_checked():
    # growth code computed from two payload figures is in no payload as written
    line = "→ Reports Mon Feb 15, after the close. Consensus: EPS **$7.14** (+821.3% y/y)."
    t = T.trace(line + "\n\n→ The model's own line.", '{"eps": 7.14}', posted=[line])
    assert t["code"] == 1 and t["lines"] == 2 and t["unsourced_figures"] == []


def test_footers_and_the_hedge_line_are_not_part_of_the_answer():
    answer = ("→ SPY -1.2% today\n\nSources:\n[1] [cbsnews.com](<https://x>)\n"
              "Data: live prices (Finnhub)\n→ ⚠️ Couldn't verify these specifics against a live source.")
    t = T.trace(answer, PRICES)
    assert t["lines"] == 1 and t["figures"] == 1 and T.clean(t)


def test_a_denial_needs_the_turns_own_data_to_deny_it_too():
    # audit A1: "there's no real news about ..." with no search behind it
    answer = "nobody reported that. there's no real news about the chief executive being in therapy."
    t = T.trace(answer, "chat: someone says the CEO is in therapy", data_evidence="")
    assert t["denials"] == 1 and len(t["unsourced_denials"]) == 1
    backed = T.trace(answer, "", data_evidence="search: there is no news of any therapy report")
    assert backed["denials"] == 1 and backed["unsourced_denials"] == []


def test_a_denial_is_never_backed_by_chat_alone():
    answer = "The company holds no stake in the venture."
    t = T.trace(answer, "member: they have no stake lol", data_evidence="")
    assert t["unsourced_denials"] == ["The company holds no stake in the venture."]


def test_a_quote_must_be_in_what_the_turn_saw():
    # audit A2: one quote real, one the model's own words in quote marks
    chat = "Recent channel chat (oldest first):\nmember1: Either severe, or Fatal pain\n"
    answer = 'The room called it **"fatal pain"** and said "nobody holds a real thesis".'
    t = T.trace(answer, chat)
    assert t["quotes"] == 2 and t["unsourced_quotes"] == ["nobody holds a real thesis"]


def test_the_bots_own_earlier_answer_does_not_back_a_quote():
    evidence = ("[YOUR RECENT /ASK ANSWERS TO THIS ASKER]\n"
                "[YOU said earlier to this asker, re: 'acch']: the room called it \"total garbage\"\n"
                "Recent channel chat (oldest first):\nmember1: buying more\n")
    t = T.trace('The room is treating it as "total garbage".', evidence)
    assert t["unsourced_quotes"] == ["total garbage"]


def test_an_inch_mark_does_not_open_a_quote():
    t = T.trace('Bought a 65" TV and made the "full port" call.', "member: full port")
    assert t["quotes"] == 1 and t["unsourced_quotes"] == []


def test_single_word_quotes_and_curly_quotes():
    answer = "He said “full port worthy” and then “yes”."
    t = T.trace(answer, "member: Full port worthy")
    assert t["quotes"] == 1 and t["unsourced_quotes"] == []


def test_the_summary_line_reads_back():
    t = {"lines": 4, "code": 2, "figures": 5, "unsourced_figures": ["38.5"],
         "denials": 1, "unsourced_denials": ["there's no real news"], "quotes": 0, "unsourced_quotes": []}
    line = T.summary(t, "20261129T100000000")
    assert line.startswith("id 20261129T100000000 · figures 4 of 5 sourced (unsourced: 38.5)")
    assert "code lines 2 of 4" in line
    assert T.parse_summary(line) == {"figures": (4, 5), "denials": (0, 1), "quotes": (0, 0)}


def test_a_failure_gives_an_empty_trace_not_an_exception(monkeypatch):
    from discord_bot import figure_provenance
    monkeypatch.setattr(figure_provenance, "check", lambda *a, **k: 1 / 0)
    t = T.trace("→ SPY -1.2%", PRICES)
    assert t["error"] == "ZeroDivisionError" and t["figures"] == 0


def test_the_ledger_keeps_every_tool_result_in_full():
    big = {"status": "ok", "points": [{"close": i} for i in range(2000)]}
    contents = [
        NS(role="user", parts=[NS(text="the prompt", function_response=None)]),
        NS(role="model", parts=[NS(text="model words", function_response=None)]),
        NS(role="user", parts=[NS(text=None, function_response=NS(name="lookup_price_history", response=big)),
                               NS(text="[ANSWER OUTLINE] ...", function_response=None)]),
    ]
    tools, blocks = T.ledger_parts(contents, user_content="the prompt")
    assert tools == [{"tool": "lookup_price_history", "result": big}]
    assert blocks == ["[ANSWER OUTLINE] ..."]


def test_the_ledger_is_written_and_old_days_dropped(tmp_path):
    d = tmp_path / "ask-ledger"
    d.mkdir()
    (d / "2020-01-01.jsonl").write_text("{}\n", encoding="utf-8")
    path = T.write_ledger(tmp_path, {"id": "x", "question": "q"})
    assert path is not None and json.loads(path.read_text(encoding="utf-8").splitlines()[-1])["id"] == "x"
    assert not (d / "2020-01-01.jsonl").exists()


def test_code_lines_come_from_the_blocks_and_the_stock_body():
    meta = {"answer_blocks": [{"tool": "x", "lines": ["→ a", ""]}],
            "stock_body": {"lines": ["→ b"], "desks": [{"line": "→ c"}, "junk"]}}
    assert T.code_lines(meta) == ["→ a", "→ b", "→ c"]
