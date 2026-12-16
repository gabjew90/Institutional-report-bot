"""What the daily review can see, and how a serious finding reaches the owner
(2026-12-16). The review had read the pulse's input as rebuilt hours later and
never saw the notes an Omnipulse cites."""
import asyncio
import io
import json

import pytest
import yaml

from scripts import pulse_review_inputs as I
from scripts.pilot_verify_citations import evidence

PACK = {"cards": {"c1": {"bank": "Goldman Sachs", "claim": "exports 20.4mb/d", "anchor": "averaged at 20.4mb/d", "doc": "d1"}},
        "docs": {"d1": {"bank": "Goldman Sachs", "title": "Oil Tracker", "date": "2026-12-09", "brief": "Oil."}}}


def test_every_sentence_is_listed_with_the_words_it_cites():
    got = evidence("# H\n\n## 2. THE MAIN EVENT\n\n### T\n\nExports ran at 20.4 million barrels [c1]. Oil fell.\n", PACK)
    first, second = got.split("\n## ")[1:]
    assert first.startswith("Exports ran at 20.4 million barrels") and "averaged at 20.4mb/d" in first and "Oil Tracker" in first
    assert "[c1]" not in got and "no citation of its own" in second


def _github(monkeypatch, commits, files):
    def urlopen(req, timeout):
        url = req.full_url
        if "/commits?" in url:
            return io.BytesIO(json.dumps([{"sha": s} for s in commits]).encode())
        for key, body in files.items():
            if key in url:
                return io.BytesIO(body)
        raise OSError("404")
    monkeypatch.setenv("REPO", "o/r")
    monkeypatch.setenv("TOKEN", "t")
    monkeypatch.setattr(I.urllib.request, "urlopen", urlopen)


PULSE = "---\npdf_count: 9\ndumped_at_utc: {d}\nbody_source: omnipulse\n---\n\n# H\n"


def test_the_review_gets_the_input_the_pulse_had_not_a_later_one(tmp_path, monkeypatch, capsys):
    mine, later = "2026-12-16T13:49:23.306142Z", "2026-12-16T14:02:00.000000Z"
    dump = lambda d: json.dumps({"dumped_at_utc": d, "secret": "BANK TEXT"}).encode()      # noqa: E731
    _github(monkeypatch, ["new", "old"], {"ref=old": dump(mine), "ref=new": dump(later), "evidence.md": b"## S\n"})
    pulse = tmp_path / "2026-12-16T14-04-17Z.md"
    pulse.write_text(PULSE.format(d=mine))
    assert I.main(str(pulse), str(tmp_path / "in")) == 0
    assert json.loads((tmp_path / "in/context.json").read_bytes())["dumped_at_utc"] == mine
    assert (tmp_path / "in/omnipulse-evidence.md").read_bytes() == b"## S\n"
    assert "BANK TEXT" not in capsys.readouterr().out, "the job's log is public"


def test_an_input_that_cannot_be_found_is_named_and_never_replaced(tmp_path, monkeypatch, capsys):
    _github(monkeypatch, ["x"], {"ref=x": b'{"dumped_at_utc": "2026-12-16T15:00:00Z"}'})
    pulse = tmp_path / "2026-12-16T14-04-17Z.md"
    pulse.write_text(PULSE.format(d="2026-12-16T13:49:23Z"))
    I.main(str(pulse), str(tmp_path / "in"))
    out = capsys.readouterr().out
    assert "context.json: NOT AVAILABLE" in out and "omnipulse-evidence.md: NOT AVAILABLE" in out
    assert not list((tmp_path / "in").iterdir())


def test_the_jobs_write_and_fetch_the_evidence():
    editor = open(".github/workflows/pilot-editor.yml", encoding="utf-8").read()
    assert '--evidence-out "$OUTDIR/$EDIT_STEM.evidence.md"' in editor
    steps = yaml.safe_load(open(".github/workflows/ask-qc.yml", encoding="utf-8"))["jobs"]["grade"]["steps"]
    names = [s.get("name") for s in steps]
    assert names.index("Fetch what the pulse was written from") < names.index("Grade today's pulse")
    judge = open("docs/superpowers/routines/pulse-qc-headless.md", encoding="utf-8").read()
    assert "insufficient evidence to verify" in judge and "**unsupported**" in judge


# ------------------------------------------------------------------ the ping

@pytest.mark.parametrize("text,days", [
    ("# Queue\n\nIntro.\n", []), ("", []), (None, []),
    ("# Q\n\n## 2026-12-17\n\n### 14:02 A false price\nClaim: x\n", ["2026-12-17"]),
    ("# Q\n\n## 2026-12-15\n\n### [fixed abc] A\n\n## 2026-12-17\n- **Wrong figure**\n", ["2026-12-17"]),
    ("# Q\n\n## 2026-12-16\n- **[false alarm: in the notes] Figures**\n", []), ("# Q\n\n## 2026-12-18\n\n", [])])
def test_only_findings_nobody_has_marked_are_new(text, days):
    from scheduler.jobs import new_review_findings
    assert new_review_findings(text) == days


def test_the_owner_is_pinged_once_and_the_finding_itself_is_not_in_the_ping(monkeypatch):
    import db
    from discord_bot import ops_alert
    from scheduler import jobs
    sent, logged = [], set()

    async def ping(text, dedupe_key=""):
        sent.append(text)
    monkeypatch.setattr(ops_alert, "ops_alert", ping)
    monkeypatch.setattr(db, "watchdog_already_alerted", lambda kind, key: key in logged)
    monkeypatch.setattr(db, "log_event", lambda _i, kind, status, key: logged.add(key))

    class GH:
        @staticmethod
        def get_file_text(path):
            if path.startswith("pulse"):
                raise RuntimeError("GitHub is down")
            return "## 2026-12-17\n\n### MEMBER NAME lost money\n"
    for _ in range(2):
        asyncio.run(jobs._review_findings_alert(GH))
    assert len(sent) == 1 and "/ask answers (2026-12-17)" in sent[0] and "MEMBER" not in sent[0]


@pytest.mark.parametrize("hour,pinged", [(12, True), (20, False)])
def test_a_pulse_input_that_fails_to_refresh_pings_only_before_the_pulse(monkeypatch, hour, pinged):
    from datetime import datetime
    from discord_bot import ops_alert
    from github_bridge import jobs
    sent = []
    monkeypatch.setattr(ops_alert, "ops_alert_sync", lambda text, dedupe_key="": sent.append(text))
    monkeypatch.setattr(jobs, "bridge_enabled", lambda: True)
    monkeypatch.setattr(jobs.gh, "ensure_branch_exists", lambda: (_ for _ in ()).throw(RuntimeError("403")))

    class Clock(datetime):
        @classmethod
        def utcnow(cls):
            return datetime(2026, 12, 17, hour, 0)
    monkeypatch.setattr(jobs, "datetime", Clock)
    jobs._dump_context_job_inner()
    assert bool(sent) is pinged
