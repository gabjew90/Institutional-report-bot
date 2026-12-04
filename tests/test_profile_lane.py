"""Member profiles by Claude, measured beside Gemini (scripts/profile_lane.py,
2026-11-29). No member data here: the tests use invented rows."""
import gzip
import json
import subprocess
import sys
from pathlib import Path

import yaml

from scripts import profile_lane as P


def test_members_are_drawn_reproducibly_from_the_eligible():
    counts = {1: 5, 2: 40, 3: 31, 4: 300, 5: 29, 6: 90}
    a = P.sample_members(counts, 3, 7, 30)
    assert a == P.sample_members(counts, 3, 7, 30) and len(a) == 3
    assert set(a) <= {2, 3, 4, 6}
    assert P.sample_members(counts, 10, 7, 30) == [2, 3, 4, 6]


def test_the_json_object_is_read_out_of_a_reply():
    assert P.json_object('```json\n{"profile_text": "x"}\n```') == '{"profile_text": "x"}'
    assert P.json_object('Here: {"a": {"b": 1}} done') == '{"a": {"b": 1}}'
    assert P.json_object("no object") == ""


def test_review_packets_hide_which_writer_is_which():
    rows = [{"user_id": i, "display_name": f"m{i}", "messages_block": "MESSAGES ...",
             "gemini_final": f"g{i}", "claude_final": f"c{i}"} for i in range(8)]
    pk, key = P.packets(rows, 1)
    assert len(pk) == 8 and set(key) == {str(i) for i in range(8)}
    for p in pk:
        k = key[str(p["user_id"])]
        assert {k["A"], k["B"]} == {"gemini", "claude"}
        assert p[k["A"] == "gemini" and "A" or "B"] == f"g{p['user_id']}"
        assert "gemini" not in json.dumps(p) and "claude" not in json.dumps(p)
    # both orders occur
    assert {key[str(i)]["A"] for i in range(8)} == {"gemini", "claude"}


def test_the_messages_block_is_cut_from_the_prompt():
    prompt = "rules...\n\nMESSAGES (oldest first, most recent last):\n[m1] hi\n"
    assert P.messages_block(prompt).startswith("MESSAGES (oldest first")


def test_a_claude_call_has_no_tools_and_asks_for_json(tmp_path, monkeypatch):
    seen = {}

    class _Proc:
        stdout = json.dumps({"result": '{"profile_text": "p", "chatter_base": 10}',
                             "usage": {"input_tokens": 9000, "output_tokens": 800}}).encode()

    def fake_run(cmd, **kw):
        seen.update(cmd=cmd, **kw)
        return _Proc()
    monkeypatch.setattr(subprocess, "run", fake_run)
    res = P.claude_call("the prompt", str(tmp_path))
    assert res["text"] == '{"profile_text": "p", "chatter_base": 10}' and res["in"] == 9000
    assert seen["cmd"][:4] == ["claude", "-p", "--model", P.MODEL]
    assert seen["cmd"][seen["cmd"].index("--tools") + 1] == ""
    assert seen["input"].decode().startswith("the prompt") and b"ONE JSON object" in seen["input"]
    assert seen["cwd"] == str(tmp_path)


def test_the_runner_writes_results_beside_the_bundle_and_prints_counts_only(tmp_path, monkeypatch, capsys):
    b = tmp_path / "bundles"
    b.mkdir()
    rows = [{"user_id": 1, "prompt": "SECRET MEMBER TEXT one"}, {"user_id": 2, "prompt": "SECRET two"}]
    (b / "20261129T100000Z.jsonl.gz").write_bytes(
        gzip.compress("\n".join(json.dumps(r) for r in rows).encode()))
    monkeypatch.setattr(P, "claude_call", lambda prompt, cwd: {"text": '{"profile_text": "p"}', "in": 1,
                                                              "out": 1, "secs": 2.0})
    assert P.claude(str(tmp_path), "bundles/20261129T100000Z.jsonl.gz", workers=2) == 0
    out = tmp_path / "results" / "20261129T100000Z.claude.jsonl.gz"
    got = [json.loads(x) for x in gzip.decompress(out.read_bytes()).decode().splitlines()]
    assert [g["user_id"] for g in got] == [1, 2]
    printed = capsys.readouterr().out
    assert "SECRET" not in printed and "2 of 2 written" in printed
    assert P.claude(str(tmp_path), "../etc/passwd", workers=1) == 2


_SEPS = ("one" + chr(0x2028) + "two" + chr(0x2029) + "three" + chr(0x85) + "four" + chr(0x0b) + "five"
         + chr(0x1c) + "six" + chr(13) + chr(10) + "seven")


def test_a_line_separator_in_a_message_does_not_split_a_row():
    """2026-12-04: nine U+2028 in members' messages cut the nightly bundle's
    19 rows into 28 pieces, the runner failed reading it and every profile
    went to Gemini."""
    rows = [{"user_id": 1, "prompt": _SEPS}, {"user_id": 2, "prompt": "plain"}]
    data = P._jsonl_gz(rows)
    assert P._read_jsonl_gz(data) == rows
    # a reader from before the change (splitlines) reads the new file too
    old = [json.loads(x) for x in gzip.decompress(data).decode("utf-8").splitlines() if x.strip()]
    assert old == rows
    # and this reader reads a file written before the change
    before = gzip.compress("\n".join(json.dumps(r, ensure_ascii=False) for r in rows).encode("utf-8"))
    assert P._read_jsonl_gz(before) == rows
    assert P._read_jsonl_gz(P._jsonl_gz([])) == []


def test_a_bundle_that_cannot_be_read_leaves_empty_results(tmp_path, capsys):
    """The run died before it wrote a results file, the push step had
    nothing to commit, and the refresh waited out its 40 minutes."""
    b = tmp_path / "nightly"
    b.mkdir()
    (b / "20261204T020030Z.jsonl.gz").write_bytes(gzip.compress(b'{"user_id": 1, "prompt": "cut'))
    assert P.claude(str(tmp_path), "nightly/20261204T020030Z.jsonl.gz", workers=1) == 1
    out = tmp_path / "results" / "20261204T020030Z.claude.jsonl.gz"
    assert P._read_jsonl_gz(out.read_bytes()) == []
    assert "could not be read" in capsys.readouterr().out


def test_the_workflow_keeps_member_data_out_of_this_repository():
    doc = yaml.safe_load(Path(".github/workflows/profile-lane.yml").read_text(encoding="utf-8"))
    on = doc.get("on") or doc.get(True)
    assert set(on) == {"workflow_dispatch"}               # no schedule, no push
    steps = {s["name"]: s for s in doc["jobs"]["claude"]["steps"]}
    co = steps["Check out the private repository"]["with"]
    assert co["repository"] == "gabjew90/institutional-report-bot-private"
    assert co["token"] == "${{ secrets.PRIVATE_DATA_TOKEN }}"
    for s in steps.values():
        assert "${{" not in (s.get("run") or "")          # inputs only through the environment
    assert "cd private" in steps["Push the results to the private repository"]["run"]


# ------------------------------------------------- the nightly refresh lane

def test_nightly_bundles_are_accepted_and_results_land_in_results():
    assert P._BUNDLE_RE.match("nightly/20261130T020100Z.jsonl.gz")
    assert P._BUNDLE_RE.match("bundles/20261129T110318Z.jsonl.gz")
    assert not P._BUNDLE_RE.match("nightly/../x.jsonl.gz")
    assert P.results_path("nightly/20261130T020100Z.jsonl.gz") == "results/20261130T020100Z.claude.jsonl.gz"
    assert P.results_path("bundles/20261129T110318Z.jsonl.gz") == "results/20261129T110318Z.claude.jsonl.gz"


def _clock(step):
    t = {"now": 0.0}

    def clock():
        t["now"] += step
        return t["now"]
    return clock


def test_the_nightly_fetch_pushes_dispatches_and_reads_the_drafts(monkeypatch):
    import urllib.error
    pushed, dispatched, reads = {}, {}, {"n": 0}

    def put(path, data, message, token):
        pushed.update(path=path, rows=P._read_jsonl_gz(data))
    monkeypatch.setattr(P, "put_file", put)

    def get(path, token):
        reads["n"] += 1
        if reads["n"] < 3:
            raise urllib.error.HTTPError(path, 404, "nf", {}, None)
        assert path == P.results_path(pushed["path"])
        return P._jsonl_gz([{"user_id": 1, "text": '{"profile_text": "p"}'}, {"user_id": 2, "err": "timeout"}])
    monkeypatch.setattr(P, "get_file", get)

    def dispatch(wf, inputs=None):
        dispatched.update(wf=wf, inputs=inputs)
        return 204
    rows = [{"user_id": 1, "prompt": "a"}, {"user_id": 2, "prompt": "b"}]
    out, note = P.fetch_nightly(rows, "tok", deadline_s=600, poll_s=60, dispatch=dispatch,
                                sleep=lambda s: None, clock=_clock(60))
    assert out == {1: '{"profile_text": "p"}'} and note == "1 of 2 drafts"
    assert pushed["path"].startswith("nightly/") and pushed["rows"] == rows
    assert dispatched == {"wf": "profile-lane.yml", "inputs": {"bundle": pushed["path"]}}


def test_the_nightly_fetch_gives_up_cleanly(monkeypatch):
    import urllib.error
    monkeypatch.setattr(P, "put_file", lambda *a: None)

    def never(path, token):
        raise urllib.error.HTTPError(path, 404, "nf", {}, None)
    monkeypatch.setattr(P, "get_file", never)
    rows = [{"user_id": 1, "prompt": "a"}]
    out, note = P.fetch_nightly(rows, "tok", deadline_s=300, dispatch=lambda wf, inputs=None: 204,
                                sleep=lambda s: None, clock=_clock(60))
    assert out == {} and "no results after 5 minutes" in note
    out, note = P.fetch_nightly(rows, "tok", dispatch=lambda wf, inputs=None: 0,
                                sleep=lambda s: None, clock=_clock(60))
    assert out == {} and "dispatch answered 0" in note
    assert P.fetch_nightly([], "tok") == ({}, "no prompts")
    assert P.fetch_nightly(rows, "") == ({}, "GITHUB_TOKEN not set")


_DRAFT_CODE = r'''
import sys
sys.path.insert(0, '.')
from scripts import backfill_user_profiles as B
ok = B._claude_draft('{"profile_text": "text", "chatter_base": 70, "trader_rationale": "r",'
                     ' "racial_humor_score": 5, "racism_rationale": "x"}', "m")
assert ok == ("text", 50, "r", 5, "x"), ok
assert B._claude_draft("", "m") is None
assert B._claude_draft('{"profile_text": ""}', "m") is None
assert B._claude_draft("not json", "m") is None
assert B._lint_retry_wanted(True, ["hard"], []) and not B._lint_retry_wanted(True, [], ["soft"])
assert B._lint_retry_wanted(False, [], ["soft"]) and B._lint_retry_wanted(False, ["hard"], [])
assert not B._lint_retry_wanted(False, [], [])
print("OK")
'''


def test_a_claude_draft_is_used_only_when_it_carries_a_profile_and_retried_only_on_a_hard_failure():
    # a subprocess: importing the profile script rebinds stdout (see test_profile_quote_drop)
    p = subprocess.run([sys.executable, "-c", _DRAFT_CODE], capture_output=True, text=True, timeout=120)
    assert p.returncode == 0 and "OK" in p.stdout, p.stderr[-2000:]
