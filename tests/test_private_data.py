"""Bank text and member data go to the private repository (2026-12-16, owner).
Each test is a way they could reach the public one again: a write, a job's
checkout, a job's log, an artifact, or the copy of the edition that has to
stay public."""
import json
import re
from pathlib import Path

import pytest
import yaml

from github_bridge import client
from scripts import omnipulse_body as O
from scripts import pilot_config as C

FLOWS = {p.name: p.read_text(encoding="utf-8") for p in Path(".github/workflows").glob("*.yml")}


@pytest.mark.parametrize("path,private", [
    ("pilot/source-text/2026-12-15/1.meta.json", True), ("pilot/lane/waiting.json", True),
    ("ask-logs/2026-12-15.md", True), ("ask-qc/2026-12-15.md", True), ("/ask-qc", True),
    ("profile-snapshots/user-profiles-snapshot.md", True),
    ("pulse-context/latest.json", True), ("pulse-output/pending/x.md", True), ("pulse-output/drafts/x.md", True),
    ("pulse-output/archive-adjudications/x.json", True), ("pulse-output/findings-queue.md", True),
    ("pulse-output/a-folder-added-later/x", True),
    ("pulse-output/archive/x.md", False), ("pulse-output/web/fragments/x.html", False), ("pulse-output/web/latest.json", False),
    ("omnipulse/2026-12-16.clean.md", False)])
def test_every_request_goes_to_the_repository_that_holds_the_path(monkeypatch, path, private):
    monkeypatch.setattr(C, "PRIVATE_PULSE_FILES", True)
    asked = []
    monkeypatch.setattr(client, "_request", lambda m, p, body=None: asked.append((m, p)) or {"sha": "s"})
    client.get_file(path, ref="b")
    client.list_dir(path, ref="b")
    client.put_file(path, "x", "m", ref="b")
    client.delete_file(path, "m", ref="b")
    repo = C.PRIVATE_REPO if private else C.PUBLIC_REPO
    assert len(asked) >= 6 and all(p.lower().startswith(f"/repos/{repo}/contents/".lower()) for _, p in asked)


def test_a_folder_of_more_than_a_thousand_files_is_listed_whole(monkeypatch):
    names = [f"{i}.json" for i in range(2170)]

    def request(method, url, body=None):
        if "/git/trees/" in url:
            assert url.startswith(f"/repos/{C.PRIVATE_REPO}/git/trees/pilot-data%3Apilot%2Flane%2Ftriage%2F2026-12-15")
            return {"tree": [{"path": n, "type": "blob", "sha": "s", "size": 1} for n in names]}
        return [{"name": n, "path": n, "type": "file"} for n in names[:1000]]      # what the contents API does
    monkeypatch.setattr(client, "_request", request)
    got = client.list_dir("pilot/lane/triage/2026-12-15", ref="pilot-data")
    assert [g["name"] for g in got] == names and got[0]["path"] == "pilot/lane/triage/2026-12-15/0.json"
    assert {g["type"] for g in got} == {"file"}


def test_the_switch_sends_everything_back(monkeypatch):
    monkeypatch.setattr(C, "PRIVATE_DATA", False)
    assert C.PUBLIC_REPO.lower() in client._repo_path("ask-logs/x.md").lower()


def test_one_constant_sends_the_pulse_files_back_and_nothing_else(monkeypatch):
    monkeypatch.setattr(C, "PRIVATE_PULSE_FILES", False)
    assert not C.is_private("pulse-context/latest.json") and not C.is_private("pulse-output/pending/x.md")
    assert C.is_private("pilot/x") and C.is_private("ask-logs/x.md")


def test_the_daily_review_reads_and_writes_the_working_files_where_they_are():
    flow = FLOWS["ask-qc.yml"]
    assert "pulse-data/pulse-output/driver" not in flow and "pulse-data/pulse-output/qc-headless" not in flow
    public = next(s for s in _steps("ask-qc.yml") if s.get("name") == "Commit to pulse-data")
    assert "env.PULSE_FILES == 'pulse-data'" in public["if"]
    judge = Path("docs/superpowers/routines/pulse-qc-headless.md").read_text(encoding="utf-8")
    assert set(re.findall(r"pulse-data/[\w./$-]+", judge)) == {"pulse-data/pulse-output/archive/$QC_PULSE_TS.md"}


def test_no_writer_of_member_or_bank_files_goes_round_the_client():
    """Everything on the worker that names one of these folders writes with the client."""
    jobs = Path("scheduler/jobs.py").read_text(encoding="utf-8")
    for folder in ("ask-logs", "ask-qc", "profile-snapshots"):
        assert re.search(rf'path=f?"{folder}/', jobs)
    assert jobs.count("gh_client.put_file(") == 3


# ------------------------------------------------------------------ the jobs

def _steps(name):
    return [s for j in yaml.safe_load(FLOWS[name])["jobs"].values() for s in j["steps"]]


@pytest.mark.parametrize("name,path", [("pilot-readers.yml", "pilot-data"), ("pilot-editor.yml", "pilot-data"),
                                       ("pilot-analysis.yml", "pilot-data"), ("ask-qc.yml", "member-data")])
def test_a_job_checks_the_data_out_of_the_data_repository(name, path):
    found = [s["with"] for s in _steps(name) if (s.get("with") or {}).get("path") == path]
    assert found
    for w in found:
        assert w["repository"] == "${{ steps.data.outputs.repo }}" and "PRIVATE_DATA_TOKEN" in w["token"]
    assert "pulse-data/ask-" not in FLOWS[name]


def test_nothing_a_job_leaves_in_public_carries_the_text():
    for name, text in FLOWS.items():
        assert "upload-artifact" not in text, name
        # a model's output goes to a file, never through tee to the log
        assert not re.search(r"\|\s*tee\b", text), name
        assert not re.search(r"(?m)^\s*(tail|head|cat)\b(?!.*>).*(run\.log|raw\.md)", text), name
    one = Path("scripts/pilot_read_one.sh").read_text(encoding="utf-8")
    assert not re.search(r"(?m)^\s*(head|tail|cat) .*reader_(out|err)\.txt[^>]*$", one)
    assert "::warning::$1" not in one
    judge = next(s for s in _steps("ask-qc.yml") if s.get("name") == "Checkout member data")
    assert judge["with"]["persist-credentials"] is False
    # an edition whose step failed is not published
    pub = next(s for s in _steps("pilot-editor.yml") if s.get("name") == "Publish the finished edition")
    assert "success()" in pub["if"]


# -------------------------------------------------------- the public edition

BODY = "# H\n\n## 2. THE MAIN EVENT\n\n### M\n\nText.\n\n## 3. BRIEFS\n\n### A\n\nA.\n\n### B\n\nB.\n"


def _edition(tmp_path, **cit):
    meta = {"unread_source_files_at_edit": 4, "structural_problems": [], "provenance": {"model_requested": "m"},
            "pack": {"documents": 9, "from_backlog": True, "max_doc_id": 32902},
            "accounting": {"high_notes": 2, **{k: 0 for k in O.NOTE_STATES}, "packed": 2, "medium": {"notes": 3}},
            "citations": {"failures": [{"sentence": "SECRET", "reason": "SECRET"}], "dropped": [{"sentence": "SECRET"}],
                          "dropped_share": 0.02, "remaining_failures": 0, **cit}}
    (tmp_path / "2026-12-16.clean.md").write_text(BODY, encoding="utf-8")
    (tmp_path / "2026-12-16.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return meta


@pytest.mark.parametrize("cit", [{}, {"dropped_share": 0.5}, {"remaining_failures": 2}])
def test_the_public_copy_says_only_what_the_gate_reads_and_is_judged_the_same(tmp_path, cit):
    meta = _edition(tmp_path, **cit)
    assert O.public_copy(str(tmp_path), "2026-12-16", str(tmp_path / "o")) == ["2026-12-16.clean.md", "2026-12-16.meta.json"]
    raw = (tmp_path / "o/2026-12-16.meta.json").read_text(encoding="utf-8")
    assert "SECRET" not in raw and "32902" not in raw and "provenance" not in raw
    assert O.problems(BODY, json.loads(raw)) == O.problems(BODY, meta)
    assert O.to_insights(BODY, json.loads(raw)) == O.to_insights(BODY, meta)
    assert (tmp_path / "o/2026-12-16.clean.md").read_text(encoding="utf-8") == BODY


def test_a_day_without_an_edition_publishes_the_marker_without_its_reason(tmp_path):
    assert O.public_copy(str(tmp_path), "2026-12-16", str(tmp_path / "o")) == []
    (tmp_path / "2026-12-16.skip.json").write_text('{"date": "2026-12-16", "why": "SECRET"}', encoding="utf-8")
    assert O.public_copy(str(tmp_path), "2026-12-16", str(tmp_path / "o")) == ["2026-12-16.skip.json"]
    assert "SECRET" not in (tmp_path / "o/2026-12-16.skip.json").read_text(encoding="utf-8")


def test_the_routine_reads_the_public_copy(monkeypatch):
    asked = []
    monkeypatch.setattr(O, "_raw_get", lambda url, token: asked.append(url))
    O.fetch("2026-12-16", "", wait_s=0)
    assert asked and all(f"/{C.PUBLIC_REPO}/pulse-data/omnipulse/2026-12-16." in u for u in asked)
