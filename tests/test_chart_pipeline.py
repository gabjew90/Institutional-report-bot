"""A chart request through the whole /ask pipeline with a scripted model
(2026-12-30): the chart is drawn by code, a turn without one is pushed to draw
it, and a reply changes the dates without changing what is counted."""
import asyncio
import json
from datetime import date, timedelta

import pytest
from google.genai import types

import db
from discord_bot import bot, chart_tool

CHANNEL = 4242
SQL = ("SELECT strftime('%Y-%m', posted_at) AS m, COUNT(*) AS n FROM chat_messages "
       "WHERE content LIKE '%bigger%' AND posted_at >= :start AND posted_at <= :end GROUP BY m")
PNG = b"\x89PNG"


def _resp(*parts, finish="STOP"):
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=list(parts)), finish_reason=finish)],
        usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=10, candidates_token_count=5))


def say(text):
    return _resp(types.Part(text=text))


def draw(**args):
    return _resp(types.Part(function_call=types.FunctionCall(name="draw_chart", args=args)))


class FakeClient:
    """Plays `script` to the calls that write the answer. Every side call
    (the flag classifier, the violence check) gets a harmless reply."""

    def __init__(self, script):
        self.script, self.seen = list(script), []
        self.aio = self
        self.models = self

    async def generate_content(self, model=None, contents=None, config=None):
        tools = getattr(config, "tools", None) or []
        names = {f.name for t in tools for f in (getattr(t, "function_declarations", None) or [])}
        python = any(getattr(t, "code_execution", None) is not None for t in tools)
        if names or python:
            self.seen.append({"names": names, "python": python, "contents": contents, "config": config})
            return self.script.pop(0) if self.script else say("Done.")
        self.seen.append({"names": set(), "python": False, "contents": contents, "config": config})
        return say('{"subject": "none", "says_how": false, "helps": false}')


def _text(contents):
    if isinstance(contents, str):
        return contents
    return "\n".join(getattr(p, "text", "") or json.dumps(getattr(getattr(p, "function_response", None), "response", None)
                                                          or "", default=str)
                     for c in contents for p in (getattr(c, "parts", None) or []))


@pytest.fixture
def room(tmp_path, monkeypatch):
    monkeypatch.setattr(db.settings, "db_path", str(tmp_path / "t.db"))
    db.reset_connections()
    conn = db.get_connection()
    today = date.today()
    first = today.replace(day=1)
    last_month = (first - timedelta(days=1)).replace(day=1)
    rows = [(last_month, 5), (first, 3)]
    n = 0
    for d, k in rows:
        for _ in range(k):
            n += 1
            conn.execute("INSERT INTO chat_messages (discord_message_id, channel_id, channel_name, author_id, content, "
                         "posted_at) VALUES (?, ?, 'stocks', 7, 'next one is bigger', ?)",
                         (n, CHANNEL, f"{d.isoformat()}T00:00:01"))
    conn.commit()
    logged = {}
    monkeypatch.setattr(db, "append_ask_interaction", lambda **k: logged.update(k))
    from discord_bot import answer_trace
    monkeypatch.setattr(answer_trace, "write_ledger", lambda base, rec: logged.update(ledger=rec))
    yield {"start": last_month.isoformat(), "this": first.isoformat(), "log": logged}
    db.reset_connections()


def ask(monkeypatch, script, question, turn=None):
    client = FakeClient(script)
    monkeypatch.setattr(bot, "_get_gemini_ask_client", lambda: client)
    if turn is not None:
        monkeypatch.setattr(db, "ask_turn_of_answer", lambda *a, **k: turn)
        question = f'[MESSAGE BEING REPLIED TO — from omniwiz — user_id 1]\n"→ Five, then three."\n\n[abe\'s message to you]\n{question}'
    meta: dict = {}
    out = asyncio.run(bot._answer_with_gemini(question, 7, channel_name="stocks", channel_id=CHANNEL,
                                              asker_display_name="abe", asker_username="abe", out_meta=meta))
    embeds, files = bot._normalize_ask_result(out)
    return "\n".join(e.description or "" for e in embeds), files, client


def guards(room):
    return room["log"]["meta"]["guards"]


def test_a_chart_request_posts_the_drawn_chart(room, monkeypatch):
    text, files, client = ask(monkeypatch, [
        draw(kind="bar", data=[{"name": "Messages saying bigger", "sql": SQL}], start=room["start"], by="month"),
        say("→ From 5 down to 3. It tracks volatility. Buy a thesaurus."),
    ], "Give me a chart of who says bigger by month")
    assert files and "peaked at **5**" in text and "Buy a thesaurus" in text and "volatility" not in text
    assert "chart-words:joke" in guards(room)
    assert "chart-request" in guards(room) and "chart:drawn:bar" in guards(room)
    kept = room["log"]["ledger"]["chart"]
    assert [p[1] for p in kept["figures"]["series"][0]["points"]] == [5, 3]
    assert "Messages saying bigger peaked at 5" in room["log"]["meta"]["chart_line"]


def test_an_answer_without_the_chart_is_pushed_to_draw_it(room, monkeypatch):
    text, files, client = ask(monkeypatch, [
        say("The room says it a lot."),
        draw(kind="bar", data=[{"name": "Messages saying bigger", "sql": SQL}], start=room["start"], by="month"),
        say("→ 5, then 3."),
    ], "Show me a chart of how often we say bigger")
    assert files
    assert "chart:forced" in guards(room)
    forced = client.seen[[i for i, s in enumerate(client.seen) if s["names"] == {"draw_chart"}][0]]
    assert forced["config"].tool_config.function_calling_config.allowed_function_names == ["draw_chart"]


def test_a_reply_changes_the_dates_and_keeps_the_count(room, monkeypatch):
    prior = {"spec": {"kind": "bar", "data": [{"name": "Messages saying bigger", "sql": SQL}], "start": room["this"],
                      "by": "month", "title": "Three"}, "figures": {"by": "month", "series": []}}
    text, files, client = ask(monkeypatch, [draw(start=room["start"]), say("→ 5 before, 3 now.")],
                              "do it from last month", turn={"tickers": [], "shape": "chart", "chart": prior})
    assert files
    assert "chart-earlier" in guards(room)
    kept = room["log"]["ledger"]["chart"]
    assert kept["spec"]["data"][0]["sql"] == SQL
    assert [p[1] for p in kept["figures"]["series"][0]["points"]] == [5, 3]
    assert "LIKE '%bigger%'" in _text(client.seen[-1]["contents"]) or any(
        "LIKE '%bigger%'" in _text(s["contents"]) for s in client.seen)


def test_the_retry_after_an_empty_answer_keeps_python(room, monkeypatch):
    """2026-12-29 22:40: the output ceiling was hit, and the retry could no
    longer draw."""
    monkeypatch.setattr(chart_tool, "force_call", _none)
    text, files, client = ask(monkeypatch, [_resp(finish="MAX_TOKENS"), say("→ no picture")],
                              "show me a chart to show correlation")
    retry = client.seen[[i for i, s in enumerate(client.seen) if s["python"]][-1]]
    assert not retry["names"] and retry["python"]
    assert chart_tool.FAILED_LINE in text
    assert any(g.startswith("chart:missing") for g in guards(room))


async def _none(*a, **k):
    return None


def test_an_ordinary_question_gets_no_chart_line(room, monkeypatch):
    text, files, client = ask(monkeypatch, [say("→ yes, terrible")], "is this room cooked")
    assert not files and chart_tool.FAILED_LINE not in text
    assert not any(g.startswith("chart") for g in guards(room))


def test_a_chart_of_a_count_is_not_answered_in_text(room, monkeypatch):
    """The count shortcut answered before the chart request was read."""
    text, files, client = ask(monkeypatch, [
        draw(kind="bar", data=[{"name": "Messages saying bigger", "sql": SQL}], start=room["start"], by="month"),
        say("→ 5, then 3."),
    ], "graph how many times abe said bigger in the last 60 days")
    assert files


def test_the_retrys_words_are_checked_against_the_chart(room, monkeypatch):
    text, files, client = ask(monkeypatch, [
        draw(kind="bar", data=[{"name": "Messages saying bigger", "sql": SQL}], start=room["start"], by="month"),
        _resp(finish="MAX_TOKENS"),
        say("→ up 412% since July"),
    ], "show me a chart of how often we say bigger")
    assert files and "412" not in text


def test_a_failed_call_is_owned_up_to(room, monkeypatch):
    bad = draw(kind="bar", data=[{"name": "x", "sql": "SELECT nope, COUNT(*) FROM chat_messages GROUP BY nope"}])
    text, files, client = ask(monkeypatch, [bad, bad, say("→ lol")] + [say("→ lol")] * 3, "show me a chart of nope")
    assert not files and chart_tool.FAILED_LINE in text


def test_a_reply_under_a_chart_may_draw_and_need_not(room, monkeypatch):
    """Anything that is not plainly a change is the model's call: it has the
    chart's data and the tool, and is not made to draw."""
    prior = {"spec": {"kind": "bar", "data": [{"name": "Messages saying bigger", "sql": SQL}], "start": room["start"],
                      "by": "month"}, "figures": {"by": "month", "series": []}}
    turn = {"tickers": [], "shape": "chart", "chart": prior}
    text, files, client = ask(monkeypatch, [say("→ skill issue")], "damn we are cooked in here", turn=turn)
    assert not files and "skill issue" in text and chart_tool.FAILED_LINE not in text
    assert "draw_chart" in client.seen[0]["names"]
    text, files, client = ask(monkeypatch, [draw(start=room["this"]), say("→ just this month.")], "ok and how bout only the recent stuff", turn=turn)
    assert files


def test_a_dark_joke_keeps_the_chart_it_asked_for(room, monkeypatch):
    from discord_bot import violence_guard as vg
    seen = []

    async def reads(answer, message, recent_chat="", client=None):
        seen.append(answer)
        return seen_as[0]
    monkeypatch.setattr(vg, "read", reads)

    async def no_joke(*a, **k):
        return "→ Log off."
    monkeypatch.setattr(vg, "fresh_joke", no_joke)
    script = lambda: [draw(kind="bar", data=[{"name": "Threats", "sql": SQL}], start=room["start"], by="month"),
                      say("→ From 5 down to 3. The broker lives.")]
    seen_as = ["joke"]
    text, files, _ = ask(monkeypatch, script(), "chart how often we threaten to kill the broker")
    assert files and "broker lives" in text and "[on the chart]" not in text
    assert "Threats" in seen[0].split("[on the chart]")[1]                      # what the picture says was read too
    seen_as[0] = "how"
    text, files, _ = ask(monkeypatch, script(), "chart how often we threaten to kill the broker")
    assert not files and "Log off" in text and "broker lives" not in text
    # a joke that came without the chart it was asked for says so
    seen_as[0] = "joke"
    text, files, _ = ask(monkeypatch, [say("→ The broker lives."), say("→ Still alive.")],
                         "chart how often we threaten to kill the broker")
    assert not files and chart_tool.FAILED_LINE in text



def test_a_rank_record_ships_with_a_rank_and_never_under_a_joke(room, monkeypatch):
    """The whole turn, because the block is added after every other step: no
    record and no Data line under a joke the lookup only fed (2026-12-31)."""
    payload = {"mode": "single_user", "status": "ok", "count": 1, "users": [{
        "display_name": "M", "username": "m", "user_id": 9, "trader_rank": 14, "trader_rank_total": 61,
        "trader_evidence": {"wins": 0, "losses": 0, "receipt_points": 0, "window_days": 21},
        "racism_rank": 2, "racism_rank_total": 31,
        "racism_evidence": {"race_edged": 147, "racial_slurs": 73, "messages": 2639, "window_days": 30}}]}
    monkeypatch.setattr(db, "lookup_user_ranks", lambda **k: json.loads(json.dumps(payload)))
    look = _resp(types.Part(function_call=types.FunctionCall(name="lookup_user_profile", args={"username": "m"})))
    joke, _, _ = ask(monkeypatch, [look, say("ask him once his boss finds the spreadsheet.")], "does he deserve it ?")
    assert "spreadsheet" in joke and "Evidence:" not in joke and "Data:" not in joke
    assert "rank-evidence:not-stated" in guards(room)
    ranked, _, _ = ask(monkeypatch, [look, say("he's #2 on the racism board.")], "where is he on it")
    assert "racism #2/31: 147 race-edged messages" in ranked and "Data: room trade ledger and chat tags" in ranked
    assert "rank-evidence" in guards(room)
