"""What a POSTED edition used of each note (report/research_coverage.py,
scripts/pilot_evidence.py, 2026-12-15): recorded only after the post, whole
or not at all, and repaired by the next run whatever died in between."""
import asyncio
import json
from datetime import date
from types import SimpleNamespace as NS

import pytest

import db
from report import research_coverage as RC
from scripts import pilot_evidence as E

DAY = "2026-12-16"


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A worker database and a pilot-data branch that live in memory."""
    from config import settings
    from github_bridge import client as gh
    monkeypatch.setattr(settings, "db_path", str(tmp_path / "x.db"))
    db.reset_connections()
    files = {}
    monkeypatch.setattr(gh, "get_file_text", lambda p, ref=None: files.get(p))
    monkeypatch.setattr(gh, "put_file", lambda p, b, m, ref=None: files.__setitem__(p, b))
    monkeypatch.setattr(RC, "_last_published", None)
    monkeypatch.setattr(RC, "_released", lambda today: [])
    monkeypatch.setattr(RC, "_closes", lambda today: ["S&P 500: Tue Dec 15 7,200.00"])
    yield files
    db.reset_connections()


def _manifest(files, edition, notes):
    files[f"pilot/shadow/{edition}.coverage.json"] = json.dumps({"edition": edition, "notes": notes})


def _post(edition, body_source="omnipulse", kind="daily"):
    return db.insert_daily_report(
        report_date=edition, report_type=kind, report_json=json.dumps({"body_source": body_source}),
        report_markdown=f"# T\n\n## 1. RECAP\n\nr\n\n## 2. THE MAIN EVENT\n\n### {edition} theme\n\nbody\n\n"
                        "## 3. BRIEFS\n\n### b\n\nx\n\n## 4. WHAT TO WATCH\n\nw", pdf_count=1, input_tokens=0,
        output_tokens=0)


NOTES = {"7": {"origin": "analysis", "items": 3, "shown": ["a", "b"], "cited": ["a"]},
         "8": {"origin": "top", "items": 9, "shown": ["c"], "cited": []}}


def _editions(files):
    return json.loads(files["pilot/coverage/published.json"])["editions"]


def test_an_edition_that_was_never_posted_uses_nothing(world):
    _manifest(world, DAY, NOTES)
    RC.reconcile(date(2026, 12, 16))
    assert db.covered_editions() == set() and _editions(world) == []
    # a light or classic pulse that day posted something else
    _post(DAY, "light")
    _post(DAY, "classic")
    _post(DAY, "omnipulse", kind="manual")          # a test fire
    RC.reconcile(date(2026, 12, 16))
    assert db.covered_editions() == set() and _editions(world) == []


def test_a_worker_that_dies_after_the_post_is_repaired_by_the_next_run(world, monkeypatch):
    _manifest(world, DAY, NOTES)
    _post(DAY)
    # the write itself fails half way: none of the edition is recorded
    real = db.record_research_coverage
    monkeypatch.setattr(db, "record_research_coverage", lambda rows: 1 / 0)
    assert "error" in RC.reconcile(date(2026, 12, 16))
    assert db.covered_editions() == set() and "pilot/coverage/published.json" not in world
    monkeypatch.setattr(db, "record_research_coverage", real)
    assert RC.reconcile(date(2026, 12, 16))["recorded"] == 2
    assert _editions(world) == [DAY]
    rows = {r[0]: r[1] for r in db.get_connection().execute("SELECT pdf_file_id, outcome FROM research_coverage")}
    assert rows == {7: "cited", 8: "shown"}
    # and any number of runs after it change nothing
    again = RC.reconcile(date(2026, 12, 17))
    assert again["recorded"] == 0 and not again["published"]


def test_a_batch_of_rows_is_written_whole_or_not_at_all(world):
    with pytest.raises(Exception):
        db.record_research_coverage([(1, DAY, "cited", "{}"), (2, DAY, None, "{}")])
    assert db.covered_editions() == set()


def test_the_editor_is_not_told_an_edition_counts_before_its_record_exists(world):
    _post(DAY)                      # posted, and its manifest is missing
    out = RC.reconcile(date(2026, 12, 16))
    assert out["missing"] == [DAY] and _editions(world) == []


def test_the_editor_gets_the_last_posted_bodies_and_no_light_one(world):
    for d, kind in (("2026-12-09", "omnipulse"), ("2026-12-10", "light"), ("2026-12-14", "classic"), (DAY, "omnipulse")):
        _post(d, kind)
    RC.reconcile(date(2026, 12, 16))
    recent = json.loads(world["pilot/coverage/published.json"])["recent"]
    assert [r["date"] for r in recent] == [DAY, "2026-12-14", "2026-12-09"]
    assert "theme" in recent[0]["text"] and "RECAP" not in recent[0]["text"] and "WATCH" not in recent[0]["text"]


# ------------------------------------------------------------ the manifest

def test_only_posted_themes_use_evidence():
    pack = {"cards": {f"c{i}": {"file": f"{i}.json", "key": f"k{i}", "tier": "analysis"} for i in range(1, 6)},
            "note_items": {"1": 4}}
    md = ("# H\n\n## 2. THE MAIN EVENT\n\n### m\n\nA [c1, c2].\n\n## 3. BRIEFS\n\n### one\n\nB [c3].\n\n"
          "### past the cap\n\nC [c4].\n")
    cov = E.coverage(pack, md, max_briefs=1)
    assert {n: c["cited"] for n, c in cov.items()} == {"1": ["k1"], "2": ["k2"], "3": ["k3"], "4": [], "5": []}
    assert cov["1"]["items"] == 4 and all(c["shown"] for c in cov.values())


# ------------------------------------------------- duplicates, double posts

def test_the_same_bytes_under_another_name_are_not_new_research(world):
    a = db.insert_pdf_file("/Current/A/x.pdf", "x.pdf", "/tmp/x", content_hash="h1")
    assert db.find_same_file("h1") == a
    assert db.find_same_file("h2") is None and db.find_same_file(None) is None
    # the copy is known by its path, and no queue or window picks it up
    b = db.insert_pdf_file("/Current/B/y.pdf", "y.pdf", "", status="DUPLICATE", content_hash="h1")
    assert b and db.find_same_file("h1") == a
    assert [p["id"] for p in db.get_pending_pdfs()] == [a]
    # a copy of a file that failed is worth trying
    db.get_connection().execute("UPDATE pdf_files SET status = 'FAILED' WHERE id = ?", (a,))
    db.get_connection().commit()
    assert db.find_same_file("h1") is None


def _channel(posted, me=1):
    class Ch:
        id = 5

        async def _it(self):
            for embeds, author in posted:
                yield NS(author=NS(id=author), embeds=embeds)

        def history(self, limit):
            return self._it()
    return Ch()


def test_a_pulse_discord_already_has_is_not_posted_twice():
    from github_bridge.jobs import _already_posted
    e = [NS(title="", description="# T\nDec 16"), NS(title="RECAP", description="words"), NS(title="", description="foot")]
    bot = NS(user=NS(id=1))
    whole = [([x], 1) for x in e]
    assert asyncio.run(_already_posted(bot, _channel(whole), e))
    assert not asyncio.run(_already_posted(bot, _channel(whole[:2]), e)), "a partial post is sent again"
    assert not asyncio.run(_already_posted(bot, _channel([([x], 9) for x in e]), e)), "someone else's message"
    assert not asyncio.run(_already_posted(bot, _channel([]), e))
    assert not asyncio.run(_already_posted(bot, NS(id=5), e)), "no history to read: post as before"


def test_the_editor_is_given_the_last_closes_and_the_day_in_progress_is_not_one(monkeypatch):
    """2026-12-28: an edition was built on the S&P close of a week before."""
    from report import market_data
    calls = []

    def bars(symbol, start, adjust=True):
        calls.append(symbol)
        return [{"date": d, "close": c} for d, c in (("2026-12-21", 7349.16), ("2026-12-24", latest), ("2026-12-28", 7000.0))
                if c]
    monkeypatch.setattr(market_data, "fetch_price_history", bars)
    monkeypatch.setattr(RC, "_closes_cache", None)
    latest = None                       # the newest close is not in the feed yet: read again next time
    assert RC._closes(date(2026, 12, 28))[0] == "S&P 500: Mon Dec 21 7,349.16"
    latest = 7430.93
    got = RC._closes(date(2026, 12, 28))
    assert got[0] == "S&P 500: Mon Dec 21 7,349.16, Thu Dec 24 7,430.93" and got[3].endswith("%")
    n = len(calls)
    assert RC._closes(date(2026, 12, 28)) == got and len(calls) == n
    from scripts.pilot_evidence import context_block
    assert "LATEST CLOSES" in context_block({"closes": got}) and "LATEST CLOSES" not in context_block({})


def test_a_failed_price_feed_never_stops_the_record(monkeypatch):
    from report import market_data
    monkeypatch.setattr(market_data, "fetch_price_history", lambda *a, **k: 1 / 0)
    monkeypatch.setattr(RC, "_closes_cache", None)
    assert RC._closes(date(2026, 12, 28)) == []


def test_the_closes_reach_the_file_the_editor_reads(world):
    RC.reconcile(date(2026, 12, 16))
    assert json.loads(world["pilot/coverage/published.json"])["closes"] == ["S&P 500: Tue Dec 15 7,200.00"]
