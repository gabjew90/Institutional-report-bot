"""How an /ask answer was received, read from the room's next 15 minutes
(discord_bot/room_outcome.py, 2026-12-09). The log-only measure counted 2
answers that did not land on a window where a hand count of the room found
12: a complaint said to the room is in chat, not in the ask logs."""
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import db
from discord_bot import room_outcome as RO

CH, ASKER, OTHER = 9001, 11, 22
T0 = datetime(2026, 12, 7, 20, 29, 0, tzinfo=timezone.utc)


def _seed():
    conn = db.get_connection()
    conn.execute("DELETE FROM ask_bot_answers")
    conn.execute("DELETE FROM chat_messages")
    conn.execute("DELETE FROM ask_outcome_reads")

    def answer(at, asker, q, a, shape=None):
        conn.execute("INSERT INTO ask_bot_answers (asker_user_id, channel_id, question, answer, answered_at, "
                     "turn_json) VALUES (?, ?, ?, ?, ?, ?)",
                     (asker, CH, q, a, at.strftime("%Y-%m-%d %H:%M:%S"),
                      json.dumps({"shape": shape}) if shape else None))

    def msg(mid, at, author, name, text, parent=None):
        conn.execute("INSERT INTO chat_messages (discord_message_id, channel_id, channel_name, author_id, "
                     "author_username, author_display, content, posted_at, reply_parent_id) "
                     "VALUES (?, ?, 'general', ?, ?, ?, ?, ?, ?)",
                     (mid, CH, author, name.lower(), name, text, at.isoformat(), parent))

    answer(T0, ASKER, "how long is the drive", "→ About two hours over the pass.", "unknown")
    answer(T0 + timedelta(minutes=2), OTHER, "nvda price", "→ **NVDA** at **$190**.", "price")
    answer(T0 + timedelta(hours=3), ASKER, "spy price", "→ **SPY** at **$700**.", "price")
    msg(1, T0 - timedelta(seconds=20), ASKER, "Ada", "how long is the drive")          # before the answer
    msg(2, T0 + timedelta(seconds=30), ASKER, "Ada", "The pass closes in winter", parent=999)
    msg(3, T0 + timedelta(minutes=1), OTHER, "Bo", "lol", parent=2)
    msg(4, T0 + timedelta(minutes=5), OTHER, "Bo", "thanks")
    msg(5, T0 + timedelta(minutes=16), OTHER, "Bo", "outside the window")
    conn.commit()
    return conn


def test_the_window_is_the_channels_next_fifteen_minutes():
    conn = _seed()
    rows = RO.answers(conn, T0 - timedelta(hours=1), T0 + timedelta(hours=6))
    assert [r["shape"] for r in rows] == ["unknown", "price", "price"]
    first = rows[0]
    msgs = RO.messages_after(conn, CH, first["answered_at"])
    assert [m["text"] for m in msgs] == ["The pass closes in winter", "lol", "thanks"]
    # a reply whose parent is not a stored message answers a bot post
    assert [m["reply_to"] for m in msgs] == ["the bot", "Ada", None]
    assert [m["minutes"] for m in msgs] == [0, 1, 5]
    assert RO.messages_after(conn, CH, rows[2]["answered_at"]) == []


def test_the_packet_marks_the_asker_and_the_bots_later_answers():
    conn = _seed()
    a = RO.answers(conn, T0 - timedelta(hours=1), T0 + timedelta(hours=1))[0]
    msgs, later = RO.messages_after(conn, CH, a["answered_at"]), RO.later_answers(conn, a)
    assert [b["text"] for b in later] == ["→ **NVDA** at **$190**."]
    text = RO.packet(a, msgs, *RO.names(conn, a), later)
    lines = text.splitlines()
    assert lines[0] == "[channel: #general]" and lines[1] == "[the asker: Ada]"
    tail = lines[lines.index("THE NEXT 15 MINUTES IN THE CHANNEL:") + 1:]
    assert tail == ["[m1] +0m Ada (the asker), replying to the bot: The pass closes in winter",
                    "[m2] +1m Bo, replying to Ada: lol",
                    '[bot] +2m the bot posted a later answer, to Bo: "→ **NVDA** at **$190**."',
                    "[m3] +5m Bo: thanks"]


def _msgs():
    return [{"id": 70, "author_id": ASKER}, {"id": 71, "author_id": OTHER}]


def test_a_verdict_must_rest_on_a_message_of_the_window():
    a = {"id": 1, "asker_id": ASKER}
    ok = RO.check(json.dumps({"verdict": "wrong", "evidence": ["m1", "[m1]", "m9"], "by_asker": False,
                              "note": "states the contrary"}), a, _msgs())
    assert ok["verdict"] == "wrong" and ok["evidence"] == [70] and ok["by_asker"] is True
    assert not ok["unbacked"]
    # no message named: the verdict cannot be checked, so it is not counted
    bare = RO.check(json.dumps({"verdict": "missed", "evidence": [], "by_asker": True, "note": ""}),
                    a, _msgs())
    assert bare["verdict"] == "no_signal" and bare["unbacked"] and bare["said"] == "missed"
    quiet = RO.check(json.dumps({"verdict": "no_signal", "evidence": ["m2"], "by_asker": False,
                                 "note": ""}), a, _msgs())
    assert quiet["verdict"] == "no_signal" and quiet["evidence"] == [] and not quiet["unbacked"]
    assert RO.check("not json", a, _msgs()) is None
    assert RO.check(json.dumps({"verdict": "great"}), a, _msgs()) is None
    assert set(RO.DID_NOT_LAND) < set(RO.VERDICTS) and "landed" not in RO.DID_NOT_LAND


def test_an_answer_nobody_posted_after_needs_no_model_call():
    out = asyncio.run(RO.read_one(None, {"id": 3, "asker_id": ASKER}, []))
    assert out["verdict"] == "no_signal" and not out["unbacked"]


class _Resp:
    def __init__(self, text):
        self.text = text


class _Client:
    """A stand-in model: the asker's reply to the bot is a correction."""

    def __init__(self, fail=False):
        self.seen, self.fail = [], fail
        self.aio = self
        self.models = self

    async def generate_content(self, model, contents, config):
        self.seen.append(contents)
        if self.fail:
            raise RuntimeError("quota")
        if "replying to the bot" in contents:
            return _Resp(json.dumps({"verdict": "wrong", "evidence": ["m1"], "by_asker": True,
                                     "note": "states the pass is closed"}))
        return _Resp(json.dumps({"verdict": "landed", "evidence": ["m1"], "by_asker": False, "note": "ok"}))


def _run(monkeypatch, client, now):
    import ai_analysis.usage_ledger as UL
    from config import settings
    monkeypatch.setattr(UL, "make_client", lambda caller, **k: client)
    monkeypatch.setattr(settings, "google_api_key", "k", raising=False)

    class _Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    monkeypatch.setattr(RO, "datetime", _Now)
    return asyncio.run(RO.run(days=3))


def test_the_nightly_run_stores_one_row_per_answer_and_reads_each_once(monkeypatch):
    _seed()
    client = _Client()
    now = T0 + timedelta(hours=12)
    out = _run(monkeypatch, client, now)
    assert out == {"read": 3, "judged": 2, "failed": 0, "did_not_land": 1}
    assert len(client.seen) == 2, "the answer with no message after it made no call"
    rows = {r["answered_at"]: r for r in db.outcome_reads(days=4000)}
    first = rows[T0.strftime("%Y-%m-%d %H:%M:%S")]
    assert (first["verdict"], first["by_asker"], first["messages"], first["shape"]) == ("wrong", 1, 3, "unknown")
    ev = json.loads(first["evidence_json"])
    assert len(ev["ids"]) == 1 and ev["unbacked"] is False
    assert "pass" not in json.dumps(first["evidence_json"]), "ids only, never message text"
    assert rows[(T0 + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")]["verdict"] == "no_signal"
    # a second run finds nothing left to read
    again = _Client()
    assert _run(monkeypatch, again, now) == {"read": 0, "judged": 0, "failed": 0, "did_not_land": 0}
    assert again.seen == []


def test_a_failed_call_stores_nothing_so_the_answer_is_read_next_time(monkeypatch):
    _seed()
    now = T0 + timedelta(hours=12)
    out = _run(monkeypatch, _Client(fail=True), now)
    assert out["failed"] == 2 and out["read"] == 1 and out["judged"] == 0   # the silent one needs no call
    assert _run(monkeypatch, _Client(), now)["read"] == 2


def test_an_answer_still_inside_its_window_waits(monkeypatch):
    _seed()
    out = _run(monkeypatch, _Client(), T0 + timedelta(minutes=10))
    assert out["read"] == 0


def test_the_job_runs_in_the_batch_process_and_has_a_switch():
    from scheduler import batch_proc as BP
    from scheduler.jobs import setup_scheduler
    assert "ask_outcome_read" in BP.BATCH_JOB_IDS
    batch = {j.id for j in setup_scheduler(None, role="batch").get_jobs()}
    assert {"ask_outcome_read", "ask_outcome_read_startup"} <= batch
    assert not {"ask_outcome_read", "ask_outcome_read_startup"} & {
        j.id for j in setup_scheduler(None, role="bot").get_jobs()}


def test_the_report_reads_the_table_read_only(tmp_path):
    _seed()
    conn = db.get_connection()
    a = RO.answers(conn, T0 - timedelta(hours=1), T0 + timedelta(hours=6))
    db.record_outcome_read(a[0], {"v": RO.VERSION, "verdict": "wrong", "evidence": [2], "by_asker": True,
                                  "unbacked": False, "note": "contrary fact", "said": "wrong"}, 3)
    db.record_outcome_read(a[1], {"v": RO.VERSION, "verdict": "landed", "evidence": [4], "by_asker": False,
                                  "unbacked": False, "note": "", "said": "landed"}, 1)
    db.record_outcome_read(a[2], RO.silent(), 0)
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts"))
    import room_outcome_report as REP
    rows = REP.load(os.environ["DB_PATH"], days=4000)
    s = REP.summarize(rows)
    assert (s["answers"], s["did_not_land"], s["by_asker"]) == (3, 1, 1)
    assert s["verdicts"] == {"wrong": 1, "missed": 0, "asked_again": 0, "mocked": 0, "landed": 1,
                             "no_signal": 1}
    text = REP.render(rows, examples=5)
    assert "Did not land: 1 (33.3%)" in text and "wrong, by the asker: contrary fact" in text
    assert "| price | 2 | 0 | 0.0% |" in text
    assert "Latest answers that did not land" not in REP.render(rows, examples=0)


def test_a_share_is_judged_by_what_its_sample_can_tell():
    """The monthly targets this replaced called 5 of 17 a miss."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts"))
    import room_outcome_report as REP
    rows = lambda n, bad: [{"did_not_land": i < bad} for i in range(n)]      # noqa: E731
    assert "43 of 276 answers did not land, 15.6%" in REP.usefulness(rows(276, 43))
    assert REP.usefulness(rows(276, 43)).endswith("no proven change from the baseline")
    assert REP.usefulness(rows(400, 100)).endswith("worse than the baseline")
    assert REP.usefulness(rows(400, 12)).endswith("better than the baseline")


def test_reliability_counts_market_days_only(tmp_path):
    import sqlite3
    from datetime import date
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts"))
    import room_outcome_report as REP
    con = sqlite3.connect(tmp_path / "r.db")
    con.executescript("CREATE TABLE daily_reports (report_date, report_type); CREATE TABLE calendar_posts (date_iso);"
                      "CREATE TABLE processing_log (event_type, status, created_at);"
                      "INSERT INTO daily_reports VALUES ('2026-11-25','daily'),('2026-11-27','manual');"
                      "INSERT INTO calendar_posts VALUES ('2026-11-25'),('2026-11-27');")
    con.commit()
    con.close()
    # Nov 25 to 29, 2026: Thanksgiving and a weekend are no market days
    got = REP.reliability(str(tmp_path / "r.db"), 5, today=date(2026, 11, 30))
    assert "pulse on 1 of 2 market days (missing 2026-11-27)" in got and "calendar sheet on 2 of 2 market days" in got


class _OneModelDown(_Client):
    """The judge model cannot be called; the /ask model answers."""

    def __init__(self, down):
        super().__init__()
        self.down, self.models_called = down, []

    async def generate_content(self, model, contents, config):
        self.models_called.append(model)
        if model == self.down:
            raise RuntimeError("404 model not found")
        return await super().generate_content(model, contents, config)


def test_the_ask_model_stands_in_when_the_judge_cannot_be_called(monkeypatch):
    from config import settings
    # the shipped default is the /ask model (owner, 2026-12-11)
    from config import Settings
    assert Settings.model_fields["room_outcome_model"].default == ""
    monkeypatch.setattr(settings, "room_outcome_model", "judge-x", raising=False)
    monkeypatch.setattr(settings, "ask_gemini_model", "ask-y", raising=False)
    conn = _seed()
    a = RO.answers(conn, T0 - timedelta(hours=1), T0 + timedelta(hours=1))[0]
    msgs = RO.messages_after(conn, CH, a["answered_at"])
    client = _OneModelDown("judge-x")
    out = asyncio.run(RO.read_one(client, a, msgs))
    assert client.models_called == ["judge-x", "ask-y"]
    assert out["verdict"] == "wrong" and out["model"] == "ask-y"
    # the same model for both: one attempt, and a failure is a failure
    monkeypatch.setattr(settings, "room_outcome_model", "", raising=False)
    down = _OneModelDown("ask-y")
    assert asyncio.run(RO.read_one(down, a, msgs)) is None and down.models_called == ["ask-y"]


def test_the_first_run_reads_a_month_back_and_later_runs_a_week(monkeypatch):
    conn = _seed()
    old = T0 - timedelta(days=20)
    conn.execute("INSERT INTO ask_bot_answers (asker_user_id, channel_id, question, answer, answered_at) "
                 "VALUES (?, ?, 'old q', 'old a', ?)", (ASKER, CH, old.strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()
    now = T0 + timedelta(hours=12)
    assert _run(monkeypatch, _Client(), now)["read"] == 4, "an empty table: the month is read"
    conn.execute("INSERT INTO ask_bot_answers (asker_user_id, channel_id, question, answer, answered_at) "
                 "VALUES (?, ?, 'older q', 'older a', ?)",
                 (ASKER, CH, (old - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()
    assert _run(monkeypatch, _Client(), now)["read"] == 0, "after that, only the last week"


def test_the_nightly_log_lines_carry_no_question():
    """The log is read from the cloud: the report goes there without the
    members' questions, each line marked so one log filter finds it."""
    _seed()
    conn = db.get_connection()
    a = RO.answers(conn, T0 - timedelta(hours=1), T0 + timedelta(hours=6))
    db.record_outcome_read(a[0], {"v": RO.VERSION, "verdict": "wrong", "evidence": [2], "by_asker": True,
                                  "unbacked": False, "note": "contrary fact", "said": "wrong"}, 3)
    from scripts import room_outcome_report as REP
    lines = REP.log_lines(os.environ["DB_PATH"], days=4000)
    assert lines and all(line.startswith(REP.LOG_PREFIX) for line in lines)
    text = "\n".join(lines)
    assert "Did not land: 1" in text and f"contrary fact | answer {a[0]['id']}" in text
    assert "Q:" not in text
    question = conn.execute("SELECT question FROM ask_bot_answers WHERE id = ?", (a[0]["id"],)).fetchone()[0]
    assert REP._asker_words(question)[:20] not in text
