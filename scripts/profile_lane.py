"""Member profiles written by Claude, measured beside Gemini before any
switch (2026-11-29, owner: "member profile refresh should go onto Claude as
well"). Member messages travel only through the private repository
gabjew90/institutional-report-bot-private (owner's pick the same day): the
public repository's workflow reads and writes it with PRIVATE_DATA_TOKEN and
prints counts only, never a message or a profile.

  bundle   on the worker, read-only: draw members at random (seeded), build
           each one's writer prompt exactly as the nightly refresh would
           (scripts/backfill_user_profiles.build_profile_prompt, cold-start
           mode over profile_window_days), have Gemini write it the
           production way, and push prompts and Gemini's profiles to the
           private repo as bundles/<stamp>.jsonl.gz
  claude   on a GitHub runner: the same prompts through the Claude CLI the
           way the analysis lane calls it (no tools, no project context, a
           working directory outside the checkout), results to
           results/<stamp>.claude.jsonl.gz in the private repo
  compare  on the worker, read-only: both writers' profiles through the
           nightly checks (claim check, lint, quote drop, guards, Recent
           trades from the log), counts per member printed, and blind
           review packets (A and B shuffled, the key apart) pushed to
           review/<stamp>/ in the private repo

The nightly refresh uses the same runner (fetch_nightly, PROFILE_BACKEND=
claude_lane): it pushes nightly/<stamp>.jsonl.gz with each eligible
member's prompt, dispatches the workflow on it and reads the drafts back.

The worker's own token (GITHUB_TOKEN, fine-grained, Contents read and write
on the private repo) does the pushes from the worker.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import json
import os
import random
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PRIVATE_REPO = "gabjew90/institutional-report-bot-private"
MODEL = "claude-sonnet-5-5"
# the analysis lane's flags: no tools, no MCP, no skills, no saved session
CLI_FLAGS = ["--output-format", "json", "--tools", "", "--strict-mcp-config",
             "--disable-slash-commands", "--no-session-persistence", "--max-turns", "1"]
LIMIT_MARKERS = ("usage limit", "rate limit exceeded", "you've hit your", "credit balance is too low")
JSON_TAIL = ("\n\n---\nReply with ONE JSON object and nothing else, with exactly these keys: "
             "profile_text (string), chatter_base (integer 0 to 50), trader_rationale (string), "
             "racial_humor_score (integer 0 to 100), racism_rationale (string). No code fence.")


# ----------------------------------------------------------------- pure

def sample_members(counts: dict[int, int], n: int, seed: int, min_msgs: int) -> list[int]:
    """`n` members with at least `min_msgs` messages, drawn with `seed`."""
    eligible = sorted(uid for uid, c in counts.items() if c >= min_msgs)
    rng = random.Random(seed)
    return sorted(rng.sample(eligible, min(n, len(eligible))))


def json_object(text: str) -> str:
    """The JSON object in a model reply: a code fence or prose around it is
    dropped. '' when there is none."""
    t = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if m:
        return m.group(1)
    i, j = t.find("{"), t.rfind("}")
    return t[i:j + 1] if 0 <= i < j else ""


def packets(rows: list[dict], seed: int) -> tuple[list[dict], dict]:
    """Blind review packets, A and B shuffled per member, and the key."""
    rng = random.Random(seed)
    out, key = [], {}
    for r in rows:
        pair = [("gemini", r["gemini_final"]), ("claude", r["claude_final"])]
        rng.shuffle(pair)
        key[str(r["user_id"])] = {"A": pair[0][0], "B": pair[1][0]}
        out.append({"user_id": r["user_id"], "display_name": r["display_name"],
                    "messages": r["messages_block"], "A": pair[0][1], "B": pair[1][1]})
    return out, key


_BUNDLE_RE = re.compile(r"^(bundles|nightly)/\d{8}T\d{6}Z\.jsonl\.gz$")
WORKFLOW = "profile-lane.yml"


def results_path(bundle_path: str) -> str:
    """Where the runner writes a bundle's drafts: results/<stamp>.claude.jsonl.gz."""
    stamp = bundle_path.rsplit("/", 1)[-1][: -len(".jsonl.gz")]
    return f"results/{stamp}.claude.jsonl.gz"


def messages_block(prompt: str) -> str:
    """The member's messages out of a writer prompt, for a reviewer."""
    i = prompt.find("MESSAGES (oldest first")
    return prompt[i:i + 60000] if i >= 0 else prompt[-60000:]


# ----------------------------------------------------------- private repo

def _gh(method: str, path: str, token: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"https://api.github.com/repos/{PRIVATE_REPO}/contents/{path}", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "token " + token, "User-Agent": "profile-lane",
                 "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


def put_file(path: str, data: bytes, message: str, token: str) -> None:
    sha = None
    try:
        sha = _gh("GET", path, token).get("sha")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
    body = {"message": message, "content": base64.b64encode(data).decode()}
    if sha:
        body["sha"] = sha
    _gh("PUT", path, token, body)


def get_file(path: str, token: str) -> bytes:
    req = urllib.request.Request(
        f"https://api.github.com/repos/{PRIVATE_REPO}/contents/{path}",
        headers={"Authorization": "token " + token, "User-Agent": "profile-lane",
                 "Accept": "application/vnd.github.raw"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


# Characters json.dumps(ensure_ascii=False) leaves as they are and
# str.splitlines() treats as the end of a line. On 2026-12-04 nine U+2028 in
# members' messages cut the nightly bundle's 19 rows into 28 pieces and the
# run failed reading it. A row is written with them escaped and rows are
# split on "\n" alone, so either side reads a file the other wrote before
# this change.
_LINE_ENDS = {chr(0x2028): "\\u2028", chr(0x2029): "\\u2029", chr(0x85): "\\u0085"}


def _row(r: dict) -> str:
    s = json.dumps(r, ensure_ascii=False)
    for ch, esc in _LINE_ENDS.items():
        s = s.replace(ch, esc)
    return s


def _jsonl_gz(rows: list[dict]) -> bytes:
    return gzip.compress("\n".join(_row(r) for r in rows).encode("utf-8"))


def _read_jsonl_gz(data: bytes) -> list[dict]:
    return [json.loads(line) for line in gzip.decompress(data).decode("utf-8").split("\n") if line.strip()]


# ------------------------------------------------------------ the worker

def _readonly_db():
    """Point the project's db module at a read-only connection, and turn the
    writes the writer path makes into no-ops (the Gemini call ledger)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import runtime_env  # noqa: F401  (thread caps before numpy)
    import db
    from config import settings
    conn = sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True, timeout=5,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    db.get_connection = lambda: conn
    db.record_gemini_call = lambda **kw: None
    return db, settings


def bundle(n: int, seed: int) -> str:
    import asyncio
    db, settings = _readonly_db()
    import backfill_user_profiles as B
    from ai_analysis.usage_ledger import make_client
    by_user, meta, *_ = B._load_user_data_from_store(None, settings.profile_window_days)
    uids = sample_members({u: len(m) for u, m in by_user.items()}, n, seed, settings.profile_min_messages)
    client = make_client("profile_lane_test")
    rows = []

    async def one(uid):
        m = meta.get(uid) or {}
        name, user = m.get("display_name") or str(uid), m.get("username") or ""
        prompt = B.build_profile_prompt(name, by_user[uid], username=user, user_id=uid)
        if not prompt:
            return None
        g = await B._generate_profile(client, name, by_user[uid], username=user, user_id=uid)
        return {"user_id": uid, "display_name": name, "username": user, "n_msgs": len(by_user[uid]),
                "prompt": prompt,
                "gemini": dict(zip(("profile_text", "chatter_base", "trader_rationale",
                                    "racial_humor_score", "racism_rationale"), g))}

    async def all_():
        out = []
        for uid in uids:
            try:
                r = await one(uid)
            except Exception as e:
                print(f"bundle: member skipped ({type(e).__name__})")
                r = None
            if r:
                out.append(r)
        return out

    rows = asyncio.run(all_())
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    path = f"bundles/{stamp}.jsonl.gz"
    put_file(path, _jsonl_gz(rows), f"profile lane: bundle of {len(rows)}", os.environ["GITHUB_TOKEN"])
    print(f"bundle: {len(rows)} members, Gemini wrote {sum(bool(r['gemini']['profile_text']) for r in rows)}, "
          f"pushed {path}")
    return path


def fetch_nightly(rows: list[dict], token: str, *, deadline_s: float = 2400, poll_s: float = 60,
                  dispatch=None, sleep=time.sleep, clock=time.monotonic) -> tuple[dict[int, str], str]:
    """The nightly refresh's Claude drafts (PROFILE_BACKEND=claude_lane).

    `rows` are {user_id, prompt}. They go to the private repo as
    nightly/<stamp>.jsonl.gz, the profile-lane workflow is dispatched on it,
    and the drafts are read back from results/ until `deadline_s` passes.
    Returns {user_id: reply text} for every member Claude wrote, and a note
    for the log. Blocking: the refresh calls it in a thread. Never raises on
    a missing result: an empty dict sends every member to Gemini."""
    if not rows:
        return {}, "no prompts"
    if not token:
        return {}, "GITHUB_TOKEN not set"
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    path = f"nightly/{stamp}.jsonl.gz"
    put_file(path, _jsonl_gz(rows), f"profile refresh: {len(rows)} prompts", token)
    if dispatch is None:
        from github_bridge.workflow_dispatch import dispatch
    status = dispatch(WORKFLOW, inputs={"bundle": path})
    if status != 204:
        return {}, f"dispatch answered {status}"
    res, t0 = results_path(path), clock()
    while clock() - t0 < deadline_s:
        sleep(poll_s)
        try:
            data = get_file(res, token)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue
            return {}, f"results read answered HTTP {e.code}"
        except Exception as e:  # a network blip: try again next poll
            print(f"profile lane: results read failed ({type(e).__name__}), retrying")
            continue
        out = {}
        for r in _read_jsonl_gz(data):
            if r.get("text"):
                out[int(r["user_id"])] = r["text"]
        return out, f"{len(out)} of {len(rows)} drafts"
    return {}, f"no results after {int(deadline_s // 60)} minutes"


# ------------------------------------------------------------ the runner

def claude_call(prompt: str, cwd: str, timeout_s: int = 600) -> dict:
    t0 = time.monotonic()
    try:
        p = subprocess.run(["claude", "-p", "--model", MODEL, *CLI_FLAGS],
                           input=(prompt + JSON_TAIL).encode("utf-8"), capture_output=True,
                           timeout=timeout_s, cwd=cwd)
        raw = p.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return {"err": "timeout"}
    except OSError as e:
        return {"err": f"claude CLI did not start: {type(e).__name__}"}
    try:
        d = json.loads(raw)
    except ValueError:
        d = None
    if not isinstance(d, dict) or "result" not in d:
        return {"limit": True} if any(m in raw.lower() for m in LIMIT_MARKERS) else {"err": "no CLI result"}
    u = d.get("usage") or {}
    return {"text": json_object(str(d.get("result") or "")),
            "in": int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0)
            + int(u.get("cache_creation_input_tokens") or 0),
            "out": int(u.get("output_tokens") or 0), "secs": round(time.monotonic() - t0, 1)}


def claude(checkout: str, bundle_path: str, workers: int = 3) -> int:
    if not _BUNDLE_RE.match(bundle_path or ""):
        print("claude: the bundle path is not bundles/ or nightly/<stamp>.jsonl.gz")
        return 2
    dest = Path(checkout, results_path(bundle_path))
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        rows = _read_jsonl_gz(Path(checkout, bundle_path).read_bytes())
    except Exception as e:  # missing, cut short (EOFError), not gzip, not JSON
        # an empty results file, so the waiting refresh hands its members to
        # Gemini at the next poll and does not sit out the deadline
        dest.write_bytes(_jsonl_gz([]))
        print(f"claude: the bundle could not be read ({type(e).__name__}), empty results written")
        return 1
    cwd = tempfile.mkdtemp(prefix="profile-lane-")
    stop = {"limit": False}

    def run(r):
        if stop["limit"]:
            return {"user_id": r["user_id"], "err": "skipped after a usage limit"}
        res = claude_call(r["prompt"], cwd)
        if res.get("limit"):
            stop["limit"] = True
        return {"user_id": r["user_id"], **res}

    with ThreadPoolExecutor(max_workers=workers) as ex:
        out = list(ex.map(run, rows))
    dest.write_bytes(_jsonl_gz(out))
    ok = [o for o in out if o.get("text")]
    print(f"claude: {len(ok)} of {len(rows)} written, {sum(1 for o in out if o.get('err'))} failed, "
          f"usage limit: {stop['limit']}, input tokens {sum(o.get('in', 0) for o in ok)}, "
          f"output tokens {sum(o.get('out', 0) for o in ok)}, "
          f"median seconds {sorted(o['secs'] for o in ok)[len(ok) // 2] if ok else 0}")
    return 0 if ok else 1


# ------------------------------------------------------------ the compare

def _final(B, profile_guards, profile_trades, text: str, uid: int, username: str, n_msgs: int) -> dict:
    """One profile through the nightly checks, read-only. Counts and the
    text that would be stored."""
    if not text:
        return {"ok": False}
    claim = B._verify_profile_claims(text, None, username, author_id=uid)
    hard, soft = B._lint_profile(text, n_msgs, claim)
    t, dq = B._drop_unverified_quote_lines(text, claim.get("unverified_quotes") or [])
    t, pgd = profile_guards.apply(t, uid, claim.get("verified_quotes") or [], sources_out={})
    t = profile_guards.strip_citations(t)
    try:
        t = profile_trades.write_recent_trades(t, profile_trades.member_trades(uid))
    except Exception:
        pass
    bullets = len(re.findall(r"(?m)^\s*[-*•]\s", t))
    return {"ok": True, "lint_hard": len(hard), "lint_soft": len(soft),
            "unverified_quotes": len(claim.get("unverified_quotes") or []),
            "verified_quotes": len(claim.get("verified_quotes") or []),
            "guard_drops": len(pgd), "quote_drops": len(dq), "bullets": bullets,
            "chars": len(t), "text": t}


def compare(bundle_path: str, seed: int) -> None:
    db, settings = _readonly_db()
    import backfill_user_profiles as B
    import profile_guards
    import profile_trades
    token = os.environ["GITHUB_TOKEN"]
    rows = _read_jsonl_gz(get_file(bundle_path, token))
    res_path = results_path(bundle_path)
    claude_by = {r["user_id"]: r for r in _read_jsonl_gz(get_file(res_path, token))}
    table, review = [], []
    for r in rows:
        uid, user = r["user_id"], r["username"]
        cl = claude_by.get(uid) or {}
        parsed = B.parse_profile_response(cl.get("text") or "", r["display_name"]) if cl.get("text") else (None,) * 5
        g = _final(B, profile_guards, profile_trades, r["gemini"].get("profile_text") or "", uid, user, r["n_msgs"])
        c = _final(B, profile_guards, profile_trades, parsed[0] or "", uid, user, r["n_msgs"])
        table.append({"user_id": uid, "gemini": {k: v for k, v in g.items() if k != "text"},
                      "claude": {k: v for k, v in c.items() if k != "text"}})
        if g.get("ok") and c.get("ok"):
            review.append({"user_id": uid, "display_name": r["display_name"],
                           "messages_block": messages_block(r["prompt"]),
                           "gemini_final": g["text"], "claude_final": c["text"]})
    keys = ("lint_hard", "lint_soft", "unverified_quotes", "verified_quotes", "guard_drops", "bullets", "chars")
    print("member | writer | " + " | ".join(keys))
    for t in table:
        for w in ("gemini", "claude"):
            d = t[w]
            print(f"{t['user_id']} | {w} | " + (" | ".join(str(d.get(k, "-")) for k in keys) if d.get("ok")
                                                 else "no profile"))
    for w in ("gemini", "claude"):
        ok = [t[w] for t in table if t[w].get("ok")]
        print(f"TOTAL {w}: {len(ok)} profiles | " + " | ".join(f"{k} {sum(d[k] for d in ok)}" for k in keys))
    pk, key = packets(review, seed)
    stamp = bundle_path.split("/")[-1].split(".")[0]
    put_file(f"review/{stamp}/packets.json", json.dumps(pk, ensure_ascii=False, indent=1).encode("utf-8"),
             "profile lane: review packets", token)
    put_file(f"review/{stamp}/key.json", json.dumps(key, indent=1).encode("utf-8"), "profile lane: key", token)
    put_file(f"review/{stamp}/counts.json", json.dumps(table, indent=1).encode("utf-8"),
             "profile lane: counts", token)
    print(f"compare: {len(review)} review packets pushed to review/{stamp}/")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bundle")
    b.add_argument("--n", type=int, default=20)
    b.add_argument("--seed", type=int, default=20261129)
    c = sub.add_parser("claude")
    c.add_argument("--checkout", required=True)
    c.add_argument("--bundle", required=True)
    c.add_argument("--workers", type=int, default=3)
    m = sub.add_parser("compare")
    m.add_argument("--bundle", required=True)
    m.add_argument("--seed", type=int, default=20261129)
    a = ap.parse_args(argv)
    if a.cmd == "bundle":
        bundle(a.n, a.seed)
        return 0
    if a.cmd == "claude":
        return claude(a.checkout, a.bundle, a.workers)
    compare(a.bundle, a.seed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
