"""Member profiles by Claude, measured beside Gemini (scripts/profile_lane.py,
2026-11-29). No member data here: the tests use invented rows."""
import gzip
import json
import subprocess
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
