"""The routine's writes to pulse-data, in code (2026-12-02).

On 2026-12-01 the pulse passed every gate and was never published: the
routine's model had no GitHub tool left, wrote its own push script, and the
session refused it. `scripts/pulse_push.py` is the one transport now, and
`pulse_driver.py publish` / `commit` are the only callers. A bare repository
on disk stands in for GitHub here."""
import json
import pathlib
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts import pulse_driver as PD  # noqa: E402
from scripts import pulse_push as PP  # noqa: E402
from scripts import pulse_seal as S  # noqa: E402

TS = "2026-12-02T14-05-00Z"


def _git(cwd, *args):
    p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True)
    assert p.returncode == 0, p.stderr.decode()
    return p.stdout


def _commit_to(remote, work, name, body, message):
    """A commit on pulse-data from somewhere else (the bridge)."""
    if not (work / ".git").exists():
        _git(work.parent, "clone", "-q", "--branch", "pulse-data", str(remote), str(work))
        _git(work, "config", "user.email", "bridge@example.invalid")
        _git(work, "config", "user.name", "bridge")
    else:
        _git(work, "pull", "-q", "origin", "pulse-data")
    (work / name).parent.mkdir(parents=True, exist_ok=True)
    (work / name).write_bytes(body)
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", message)
    _git(work, "push", "-q", "origin", "HEAD:pulse-data")


@pytest.fixture
def repos(tmp_path, monkeypatch):
    """(remote, checkout): a bare remote with a pulse-data branch, and the
    routine's checkout of another branch with that remote as origin. The
    private repository is the same one here, so these tests hold with
    PRIVATE_PULSE_FILES on or off."""
    monkeypatch.setenv("PULSE_PRIVATE_REPO", str(tmp_path / "checkout"))
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "init", "-q", str(seed)], check=True)
    _git(seed, "config", "user.email", "t@example.invalid")
    _git(seed, "config", "user.name", "t")
    (seed / "code.py").write_text("x = 1\n")
    _git(seed, "add", "-A")
    _git(seed, "commit", "-q", "-m", "code")
    _git(seed, "push", "-q", str(remote), "HEAD:refs/heads/work")
    _git(seed, "checkout", "-q", "--orphan", "pulse-data")
    _git(seed, "rm", "-q", "-rf", ".")
    (seed / "pulse-context").mkdir()
    (seed / "pulse-context" / "latest.json").write_text('{"pdf_count": 3}')
    _git(seed, "add", "-A")
    _git(seed, "commit", "-q", "-m", "bridge: dump")
    _git(seed, "push", "-q", str(remote), "HEAD:refs/heads/pulse-data")
    checkout = tmp_path / "checkout"
    _git(tmp_path, "clone", "-q", "--branch", "work", "--single-branch", str(remote), str(checkout))
    return remote, checkout


def _on_branch(remote, path):
    p = subprocess.run(["git", "-C", str(remote), "cat-file", "blob", f"pulse-data:{path}"],
                       capture_output=True)
    return p.stdout if p.returncode == 0 else None


def test_the_bytes_that_reach_the_branch_are_the_source_bytes(repos):
    remote, checkout = repos
    files = {"pulse-output/pending/a.md": "# Pulse\r\nline two — with a dash\n".encode("utf-8"),
             "pulse-output/driver/a.json": b'{"gates": {}}',
             "pulse-output/raw.bin": bytes(range(256))}
    res = PP.push(files, "routine: pulse a + artifacts", repo=checkout, sleep=lambda s: None)
    assert res["attempts"] == 1 and not res["unchanged"]
    for path, body in files.items():
        assert _on_branch(remote, path) == body
    # what was on the branch stays, and the commit sits on top of it
    assert _on_branch(remote, "pulse-context/latest.json") == b'{"pdf_count": 3}'
    log = _git(remote, "log", "--format=%an|%s", "pulse-data").decode().splitlines()
    assert log == ["pulse-routine|routine: pulse a + artifacts", "t|bridge: dump"]
    # nothing was checked out in the routine's working copy
    assert _git(checkout, "status", "--porcelain") == b""
    assert _git(checkout, "rev-parse", "--abbrev-ref", "HEAD").strip() == b"work"


@pytest.fixture
def two(repos, tmp_path, monkeypatch):
    """The session as it is since 2026-12-16: the private repository's
    checkout sits beside the public one, each with its own remote."""
    from scripts import pilot_config as C
    monkeypatch.setattr(C, "PRIVATE_PULSE_FILES", True)
    monkeypatch.delenv("PULSE_PRIVATE_REPO")
    monkeypatch.setattr(PP.Path, "home", lambda: tmp_path / "nobody")
    remote, checkout = repos
    private = tmp_path / "private.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(remote), str(private)], check=True)
    _git(tmp_path, "clone", "-q", "--branch", "work", "--single-branch", str(private),
         str(tmp_path / C.PRIVATE_REPO.split("/")[1]))
    return remote, private, checkout


def test_working_files_reach_the_private_repository_alone(two, tmp_path):
    public, private, checkout = two
    before = _git(public, "rev-parse", "pulse-data")
    d, _work = _driver(tmp_path, checkout)
    assert d.publish() == "PASS"
    assert _on_branch(private, f"pulse-output/pending/{TS}.md")
    assert _on_branch(private, f"pulse-output/driver/{TS}.json")
    assert _git(public, "rev-parse", "pulse-data") == before
    PP.push({"omnipulse/a.md": b"finished"}, "omnipulse", repo=checkout, sleep=lambda s: None)
    assert _on_branch(public, "omnipulse/a.md") == b"finished" and _on_branch(private, "omnipulse/a.md") is None
    with pytest.raises(PP.PushError, match="two repositories"):
        PP.push({"omnipulse/a.md": b"x", "pulse-output/drafts/a.md": b"x"}, "m", repo=checkout)


def test_the_context_is_read_from_the_private_repository(two, tmp_path):
    public, _private, checkout = two
    _commit_to(public, tmp_path / "bridge", "pulse-context/latest.json", b'{"pdf_count": 99}', "stale public copy")
    assert json.loads(PP.fetch_file("pulse-context/latest.json", repo=checkout)) == {"pdf_count": 3}


def test_a_session_without_the_private_checkout_says_so_and_pushes_nowhere(repos, tmp_path, monkeypatch):
    from scripts import pilot_config as C
    monkeypatch.setattr(C, "PRIVATE_PULSE_FILES", True)
    monkeypatch.setenv("PULSE_PRIVATE_REPO", str(tmp_path / "absent"))
    public, checkout = repos
    before = _git(public, "rev-parse", "pulse-data")
    d, _work = _driver(tmp_path, checkout)
    assert d.publish() == "BLOCK"
    assert "no checkout of it" in d.state["gates"]["publish"]["detail"]
    assert _git(public, "rev-parse", "pulse-data") == before


def test_a_push_that_loses_the_race_with_the_bridge_is_rebuilt(repos, tmp_path, monkeypatch):
    remote, checkout = repos
    real, calls = PP._build, []

    def build_then_bridge_commits(files, message, repo, base):
        commit = real(files, message, repo, base)
        if not calls:
            _commit_to(remote, tmp_path / "bridge", "pulse-context/latest.json",
                       b'{"pdf_count": 9}', "bridge: dump 2")
        calls.append(base)
        return commit

    monkeypatch.setattr(PP, "_build", build_then_bridge_commits)
    res = PP.push({"pulse-output/pending/a.md": b"# Pulse\n"}, "routine: pulse a",
                  repo=checkout, sleep=lambda s: None)
    assert res["attempts"] == 2 and len(set(calls)) == 2
    assert _on_branch(remote, "pulse-output/pending/a.md") == b"# Pulse\n"
    assert _on_branch(remote, "pulse-context/latest.json") == b'{"pdf_count": 9}'


def test_the_same_files_again_change_nothing(repos):
    remote, checkout = repos
    files = {"pulse-output/qc-reviews/a.md": b"review\n"}
    first = PP.push(files, "routine: QC review a", repo=checkout, sleep=lambda s: None)
    again = PP.push(files, "routine: QC review a", repo=checkout, sleep=lambda s: None)
    assert again["unchanged"] and again["sha"] == first["sha"]
    assert len(_git(remote, "log", "--format=%s", "pulse-data").decode().splitlines()) == 2


def test_a_refused_push_is_an_error_with_gits_own_words(repos, tmp_path):
    _remote, checkout = repos
    _git(checkout, "remote", "set-url", "origin", str(tmp_path / "nowhere.git"))
    with pytest.raises(PP.PushError) as e:
        PP.push({"a.md": b"x"}, "m", repo=checkout, attempts=2, sleep=lambda s: None)
    assert "fetch failed" in str(e.value)
    for bad in ("/etc/passwd", "../outside.md", "a\\b.md"):
        with pytest.raises(PP.PushError):
            PP.push({bad: b"x"}, "m", repo=checkout)
    with pytest.raises(PP.PushError):
        PP.push({"a.md": "text, not bytes"}, "m", repo=checkout)


# ------------------------------------------------------------ the driver

def _driver(tmp_path, checkout, composed=True, name="fire"):
    work = tmp_path / name
    work.mkdir()
    (work / "pulse_ts.txt").write_text(TS)
    d = PD.Driver(work)
    d.repo = checkout
    if composed:
        text = S.stamp("---\npdf_count: 12\nbody_source: classic\n---\n\n# Headline\n\n## 1. RECAP\n\nStocks rose.\n")
        (work / "final_with_frontmatter.md").write_bytes(text.encode("utf-8"))
        (work / "adjudication.json").write_text('{"themes": []}')
        (work / "lint_report.json").write_text("[]")
        (work / "draft.md").write_text("# draft\n")
        d.state["gates"]["compose"] = {
            "decision": "PASS", "file_sha256": PD._sha_bytes(text.encode("utf-8"))}
        d._save()
    return d, work


def test_publish_pushes_the_pulse_and_every_artifact_of_the_fire(repos, tmp_path, capsys):
    remote, checkout = repos
    d, work = _driver(tmp_path, checkout)
    d.progress("STEP_2_DONE")
    assert d.publish() == "PASS"
    assert "DECISION: PASS -- commit " in capsys.readouterr().out
    pulse = _on_branch(remote, f"pulse-output/pending/{TS}.md")
    assert pulse == (work / "final_with_frontmatter.md").read_bytes()
    assert S.problem(pulse.decode("utf-8")) is None
    for path in (f"pulse-output/pending-adjudications/{TS}.json", f"pulse-output/lint/{TS}.json",
                 f"pulse-output/drafts/{TS}.md"):
        assert _on_branch(remote, path) is not None, path
    trail = json.loads(_on_branch(remote, f"pulse-output/driver/{TS}.json"))
    assert trail["gates"]["compose"]["decision"] == "PASS"
    assert any(h.get("record") == "publish_started" for h in trail["history"])
    steps = [e["step"] for e in json.loads(_on_branch(remote, f"pulse-output/progress/{TS}.json"))["events"]]
    assert steps == ["STEP_2_DONE", "STEP_6_PUBLISH"]
    assert _git(remote, "log", "-1", "--format=%s", "pulse-data").decode().strip() == \
        f"routine: pulse {TS} + artifacts"
    # a second publish pushes nothing: the bridge may already have moved the file
    commits = _git(remote, "rev-list", "--count", "pulse-data")
    assert d.publish() == "PASS" and "already published" in d.state["gates"]["publish"]["detail"]
    assert _git(remote, "rev-list", "--count", "pulse-data") == commits


def test_publish_refuses_a_file_compose_did_not_write(repos, tmp_path):
    remote, checkout = repos
    d, work = _driver(tmp_path, checkout)
    f = work / "final_with_frontmatter.md"
    f.write_bytes(f.read_bytes().replace(b"rose", b"fell"))
    assert d.publish() == "BLOCK"
    assert "not the file compose wrote" in d.state["gates"]["publish"]["detail"]
    # no compose at all
    d2, _ = _driver(tmp_path, checkout, composed=False, name="fire2")
    assert d2.publish() == "BLOCK"
    assert _on_branch(remote, f"pulse-output/pending/{TS}.md") is None


def test_publish_refuses_without_the_adjudication_and_reports_a_failed_push(repos, tmp_path):
    remote, checkout = repos
    d, work = _driver(tmp_path, checkout)
    (work / "adjudication.json").unlink()
    assert d.publish() == "BLOCK"
    assert "adjudication.json" in d.state["gates"]["publish"]["detail"]
    (work / "adjudication.json").write_text("{}")
    _git(checkout, "remote", "set-url", "origin", str(tmp_path / "nowhere.git"))
    d._push = lambda files, message: PP.push(files, message, repo=checkout, attempts=1,
                                             sleep=lambda s: None)
    assert d.publish() == "BLOCK"
    detail = d.state["gates"]["publish"]["detail"]
    assert "the push failed" in detail and "Do not push another way" in detail
    assert _on_branch(remote, f"pulse-output/pending/{TS}.md") is None


def test_the_qc_review_the_skip_marker_and_the_failure_marker(repos, tmp_path):
    remote, checkout = repos
    d, work = _driver(tmp_path, checkout, composed=False)
    (work / "qc_review.md").write_text("# QC Review\n\nFine.\n", encoding="utf-8")
    assert d.commit("qc", []) == "PASS"
    assert _on_branch(remote, f"pulse-output/qc-reviews/{TS}.md") == b"# QC Review\n\nFine.\n"
    assert b"STEP_7_QC_DONE" in _on_branch(remote, f"pulse-output/progress/{TS}.json")

    # no holiday file: the gate never said skip
    assert d.commit("skip", []) == "BLOCK"
    (work / "holiday_skip.txt").write_text("Thanksgiving Day")
    (work / "pulse_ts.txt").write_text("2026-11-26T14-05-44Z")
    assert d.commit("skip", []) == "PASS"
    skip = _on_branch(remote, "pulse-output/qc-reviews/2026-11-26T14-05-44Z.md").decode("utf-8")
    assert skip.startswith("# Pulse skipped") and "Thanksgiving Day" in skip and "2026-11-26" in skip

    (work / "routine.log").write_text("line one\nHTTP Error 404\n")
    (work / "tb.txt").write_text("Traceback: boom")
    before = set(_git(remote, "ls-tree", "--name-only", "pulse-data", "pulse-output/qc-reviews/").split())
    assert d.commit("fail", ["STEP 2 (fetch context)", "HTTPError:", "404", "--detail",
                             str(work / "tb.txt")]) == "PASS"
    new = set(_git(remote, "ls-tree", "--name-only", "pulse-data", "pulse-output/qc-reviews/").split()) - before
    marker = _on_branch(remote, new.pop().decode()).decode("utf-8")
    assert "## Status: FAILED at STEP 2 (fetch context)" in marker
    assert "**Reason:** HTTPError: 404" in marker and "Traceback: boom" in marker
    assert "HTTP Error 404" in marker


def test_an_empty_qc_review_leaves_a_marker_instead(repos, tmp_path):
    remote, checkout = repos
    d, work = _driver(tmp_path, checkout, composed=False)
    assert d.commit("qc", []) == "PASS"
    assert _on_branch(remote, f"pulse-output/qc-reviews/{TS}.md") is None
    names = _git(remote, "ls-tree", "--name-only", "pulse-data", "pulse-output/qc-reviews/").split()
    assert len(names) == 1
    assert b"the QC sub-agent wrote no review" in _on_branch(remote, names[0].decode())


def test_the_routine_writes_to_the_branch_only_through_the_driver():
    md = (REPO / "docs/superpowers/routines/synthesis-routine.md").read_text(encoding="utf-8")
    boot = (REPO / "docs/superpowers/routines/routine-bootstrap.md").read_text(encoding="utf-8")
    # the transports that are gone: the GitHub tools and the api.github.com PUT
    for dead in ("mcp__github", "api.github.com", "push_files.json", "GH_TOKEN"):
        assert dead not in md, dead
    live_prompt = boot[boot.index("Daily Market Pulse synthesis."):]
    assert "GitHub MCP" not in live_prompt and "pulse_driver.py" in live_prompt
    step6 = md[md.index("## STEP 6"):md.index("## STEP 7")]
    assert "pulse_driver.py publish" in step6
    step7 = md[md.index("## STEP 7"):md.index("## STEP 8")]
    assert "pulse_driver.py commit qc" in step7
    assert "pulse_driver.py commit skip" in md and "pulse_driver.py commit fail" in md
    # the step log is local: no step waits on the network to record itself
    assert "pulse_driver.py progress" in md


# ------------------------------------------------------- the steps as files

def test_every_step_the_routine_names_is_a_file_that_compiles():
    import re
    md = (REPO / "docs/superpowers/routines/synthesis-routine.md").read_text(encoding="utf-8")
    named = set(re.findall(r"pulse_driver\.py step ([a-z_]+)", md))
    files = {p.stem for p in PD.STEPS_DIR.glob("*.py")} - {"__init__"}
    assert named and named <= files, named - files
    # fetch_context is run by `start`
    assert files - named == {"fetch_context"} and "pulse_driver.py start" in md
    for p in PD.STEPS_DIR.glob("*.py"):
        src = p.read_text(encoding="utf-8")
        compile(src, str(p), "exec")
        for dead in ("GH_TOKEN", "gh_token", "api.github.com", "/tmp/progress.py"):
            assert dead not in src, (p.name, dead)
    # no step is left inside the markdown for the model to cut out
    assert "PYEOF" not in md and "python3 << " not in md


def test_a_step_runs_on_the_fires_own_files(repos, tmp_path):
    _remote, checkout = repos
    d, work = _driver(tmp_path, checkout, composed=False)
    today = __import__("datetime").datetime.utcnow().strftime("%Y-%m-%d")
    (work / "ctx.json").write_text(json.dumps({"us_market_holiday": "Christmas Day", "today": today}))
    code, out = d.step("holiday_check")
    assert code == 0 and "MARKET HOLIDAY: Christmas Day" in out
    assert (work / "holiday_skip.txt").read_text() == "Christmas Day"
    assert d.gate_holiday() == "SKIP_PULSE"
    assert {"step": "holiday_check", "exit": 0} == {
        k: v for k, v in d.state["history"][0].items() if k != "at"}
    assert d.step("no_such_step")[0] == 2 and d.step("../pulse_driver")[0] == 2


def test_start_gives_a_fresh_trail_and_a_failed_fetch_leaves_a_marker(repos, tmp_path, monkeypatch):
    remote, checkout = repos
    d, work = _driver(tmp_path, checkout)
    d.progress("STEP_FROM_AN_EARLIER_FIRE")
    monkeypatch.setattr(d, "step", lambda name: (0, "pdfs: 12"))
    assert d.start() == "CONTINUE"
    assert "compose" not in d.state["gates"]                       # yesterday's trail is gone
    assert d._ts() != TS and d._ts().endswith("Z")
    assert [e["step"] for e in json.loads((work / "progress.json").read_text())["events"]] == ["STEP_2_DONE"]

    monkeypatch.setattr(d, "step", lambda name: (1, "attempt 3/3: HTTP 404\nFETCH FAILED: HTTPError: 404"))
    assert d.start() == "BLOCK"
    names = _git(remote, "ls-tree", "--name-only", "pulse-data", "pulse-output/qc-reviews/").split()
    marker = _on_branch(remote, names[0].decode()).decode("utf-8")
    assert "FAILED at STEP 2 (fetch context)" in marker and "FETCH FAILED: HTTPError: 404" in marker


def test_the_qc_step_reads_the_previous_pulse_through_git(repos, tmp_path):
    """As a heredoc this step called a function no step defined and stopped
    with a NameError before it wrote its inputs."""
    remote, checkout = repos
    bridge = tmp_path / "bridge"
    _commit_to(remote, bridge, "pulse-output/archive/2026-11-30T14-05-52Z.md",
               b"---\npdf_count: 114\n---\n\n# Rally meets payrolls week\n", "bridge: archive")
    _commit_to(remote, bridge, "pulse-output/qc-reviews/2026-11-30T14-05-52Z.md",
               b"# QC Review\n\nWeek-old research read as new.\n", "routine: QC review")
    _commit_to(remote, bridge, "pulse-output/archive/2026-12-01T18-00-00Z.md",
               b"---\ntarget_channels: test-channel\n---\n\n# A test fire\n", "bridge: archive test")
    d, work = _driver(tmp_path, checkout, composed=False)
    (work / "ctx.json").write_text(json.dumps({"theme_coverage": "fed: 5 banks"}))
    for name in ("draft.md", "stitched.md", "final.md"):
        (work / name).write_text("# Headline\n\n## 1. RECAP\n\nStocks rose 1.2%.\n", encoding="utf-8")
    (work / "lint_report.json").write_text("[]")
    code, out = d.step("qc_inputs")
    assert code == 0, out
    q = json.loads((work / "qc_inputs.json").read_text(encoding="utf-8"))
    # the newest archive that is not a test fire, with its review
    assert q["prev_pulse_ts"] == "2026-11-30T14-05-52Z"
    assert "Rally meets payrolls week" in q["prev_pulse_md"]
    assert "Week-old research read as new" in q["prev_qc_review"]
    assert q["timestamp"] == TS
