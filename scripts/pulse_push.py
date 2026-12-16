#!/usr/bin/env python3
"""Commit files to the pulse-data branch with git, in code (2026-12-02).

WHY THIS EXISTS
===============
The synthesis routine had no write path of its own. Its heredocs PUT to
api.github.com, which the routine's environment has refused since
2026-06-30, so the routine's model was told to pass each file through a
GitHub tool call instead. Two failures came out of that:

- the model retyped the files it pushed. Replaying 56 pulses found 5 with
  no gate trail and at least 10 trails rewritten on the way
  (scripts/pulse_seal.py exists to catch the pulse text changing).
- the tool went away. From 2026-11-30 the routine's sessions carry no
  GitHub tools at all. That morning the model pushed with git and the
  pulse shipped. On 2026-12-01 it wrote its own script around `gh api`,
  the session's permission check refused it, and no pulse was published:
  the worker's backup pulse covered the day at 10:45 ET.

Measured over the 64 market days from 09-01 to 12-01: the routine's pulse
posted on 60, and the full set of artifacts reached the branch on 8.

`git push` is the one write that works from the routine's session (the
checkout's `origin` remote, the session's own credential). `push` below
does it with plumbing commands and a temporary index, so nothing is
checked out, the bytes written are the bytes in the source file, and a
push that loses a race with the bridge (which commits to this branch
every few minutes) is rebuilt on the new head and sent again.

CLI:  python3 scripts/pulse_push.py -m "message" dest/path=/tmp/src [...]
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:      # run as a file, not as a module
    sys.path.insert(0, str(REPO_ROOT))
BRANCH = "pulse-data"
REMOTE = "origin"
# A ref of our own for the fetched head: FETCH_HEAD is shared with every
# other fetch in the checkout.
BASE_REF = "refs/pulse-push/base"
AUTHOR = ("pulse-routine", "pulse-routine@users.noreply.github.com")
ATTEMPTS = 5
# git's words for "the branch moved, fetch and try again"
_RACE = ("fetch first", "non-fast-forward", "[rejected]", "cannot lock ref",
         "failed to update ref", "reference already exists", "stale info")


class PushError(RuntimeError):
    """The files did not reach the branch. The message carries git's own."""


def _git(args: list[str], repo: Path, *, env: dict | None = None,
         data: bytes | None = None, timeout: int = 120) -> tuple[int, str, str]:
    full = {**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})}
    try:
        p = subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True,
                           env=full, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "", f"git {args[0]} timed out after {timeout}s"
    return (p.returncode, p.stdout.decode("utf-8", "replace").strip(),
            p.stderr.decode("utf-8", "replace").strip())


def _must(args: list[str], repo: Path, **kw) -> str:
    rc, out, err = _git(args, repo, **kw)
    if rc != 0:
        raise PushError(f"git {' '.join(args[:3])} failed ({rc}): {err or out}"[:600])
    return out


def _repo(repo) -> Path:
    """The checkout to work in: the caller's, else PULSE_REPO (tests and
    the driver's step runner set it), else this repository."""
    return Path(repo or os.environ.get("PULSE_REPO") or REPO_ROOT)


def home(path: str, *, repo=None) -> Path:
    """The checkout whose remote holds `path` (scripts/pilot_config.py).

    The pulse's input and working files are in the private repository. The
    routine's session has a checkout of it beside this one, since the
    routine lists both as its sources. PULSE_PRIVATE_REPO names another."""
    from scripts.pilot_config import PRIVATE_REPO, is_private
    if not is_private(path):
        return _repo(repo)
    given = os.environ.get("PULSE_PRIVATE_REPO")
    name = PRIVATE_REPO.split("/")[1]
    places = [Path(given)] if given else [_repo(repo).resolve().parent / name, Path.home() / name]
    for p in places:
        if (p / ".git").exists():
            return p
    raise PushError(f"{path} is in {PRIVATE_REPO} and this session has no checkout of it "
                    f"(looked in {', '.join(map(str, places))})")


def fetch_file(path: str, *, branch: str = BRANCH, repo=None) -> bytes | None:
    """The newest bytes of `path`, from the repository that holds it."""
    place = home(path, repo=repo)
    return read_file(fetch_head(branch, repo=place), path, repo=place)


def fetch_head(branch: str = BRANCH, *, repo=None, remote: str = REMOTE) -> str:
    """Fetch the branch's newest commit (depth 1) and return its sha."""
    repo = _repo(repo)
    rc, out, err = _git(["fetch", "--quiet", "--depth", "1", remote,
                         f"+refs/heads/{branch}:{BASE_REF}-{branch}"], repo, timeout=180)
    if rc != 0:
        raise PushError(f"fetch failed ({rc}): {err or out}"[:600])
    return _must(["rev-parse", f"{BASE_REF}-{branch}"], repo)


def list_dir(commit: str, path: str, *, repo=None) -> list[str]:
    """File names directly under `path` at `commit`."""
    out = _must(["ls-tree", "--name-only", commit, path.rstrip("/") + "/"], _repo(repo))
    return [ln.rsplit("/", 1)[-1] for ln in out.splitlines() if ln.strip()]


def read_file(commit: str, path: str, *, repo=None) -> bytes | None:
    """The file's bytes at `commit`, or None when it is not there."""
    p = subprocess.run(["git", "-C", str(_repo(repo)), "cat-file", "blob", f"{commit}:{path}"],
                       capture_output=True)
    return p.stdout if p.returncode == 0 else None


def _build(files: dict[str, bytes], message: str, repo: Path, base: str) -> str | None:
    """A commit on top of `base` holding `files`. None when the branch
    already has exactly these bytes at these paths."""
    fd, index = tempfile.mkstemp(prefix="pulse-push-index-")
    os.close(fd)
    os.unlink(index)  # git wants to create it
    env = {"GIT_INDEX_FILE": index,
           "GIT_AUTHOR_NAME": AUTHOR[0], "GIT_AUTHOR_EMAIL": AUTHOR[1],
           "GIT_COMMITTER_NAME": AUTHOR[0], "GIT_COMMITTER_EMAIL": AUTHOR[1]}
    try:
        _must(["read-tree", base], repo, env=env)
        for path, content in files.items():
            # --no-filters: no line-ending or other conversion, on any host
            blob = _must(["hash-object", "-w", "--no-filters", "--stdin"], repo, data=content)
            _must(["update-index", "--add", "--cacheinfo", f"100644,{blob},{path}"], repo, env=env)
        tree = _must(["write-tree"], repo, env=env)
        if tree == _must(["rev-parse", f"{base}^{{tree}}"], repo):
            return None
        return _must(["commit-tree", tree, "-p", base, "-m", message], repo, env=env)
    finally:
        try:
            os.unlink(index)
        except OSError:
            pass


def push(files: dict[str, bytes], message: str, *, repo: Path | str | None = None,
         branch: str = BRANCH, remote: str = REMOTE, attempts: int = ATTEMPTS,
         sleep=time.sleep) -> dict:
    """Commit `files` ({path on the branch: bytes}) to `branch` and push.

    Returns {"sha", "attempts", "paths", "unchanged"}. Raises PushError
    when the push is refused for a reason other than the branch having
    moved, or when it loses the race `attempts` times. The files go to the
    repository that holds their paths, and one push is one repository."""
    if not files:
        raise PushError("nothing to push")
    for path, content in files.items():
        if not isinstance(content, (bytes, bytearray)):
            raise PushError(f"{path}: content must be bytes")
        if path.startswith("/") or ".." in Path(path).parts or "\\" in path:
            raise PushError(f"{path}: not a path inside the branch")
    homes = {home(p, repo=repo) for p in files}
    if len(homes) != 1:
        raise PushError("these files belong to two repositories: push them apart")
    repo = homes.pop()
    last = ""
    for n in range(1, attempts + 1):
        # depth 1: the branch's history is every context dump since May
        try:
            base = fetch_head(branch, repo=repo, remote=remote)
        except PushError as e:
            last = str(e)
            sleep(min(2 * n, 10))
            continue
        commit = _build(files, message, repo, base)
        if commit is None:
            return {"sha": base, "attempts": n, "paths": sorted(files), "unchanged": True}
        rc, out, err = _git(["push", "--quiet", remote, f"{commit}:refs/heads/{branch}"],
                            repo, timeout=180)
        if rc == 0:
            for path, content in files.items():
                got = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", f"{commit}:{path}"],
                                     capture_output=True).stdout
                if got != bytes(content):
                    raise PushError(f"{path}: the committed bytes differ from the source")
            return {"sha": commit, "attempts": n, "paths": sorted(files), "unchanged": False}
        last = f"push failed ({rc}): {err or out}"
        if not any(w in last.lower() for w in _RACE):
            raise PushError(last[:600])
        sleep(min(2 * n, 10))
    raise PushError(f"gave up after {attempts} attempts: {last}"[:600])


def main(argv: list[str]) -> int:
    message, pairs = "", []
    it = iter(argv)
    for a in it:
        if a in ("-m", "--message"):
            message = next(it, "")
        elif "=" in a:
            pairs.append(a.split("=", 1))
        else:
            print(__doc__)
            return 2
    if not message or not pairs:
        print(__doc__)
        return 2
    try:
        files = {dest: Path(src).read_bytes() for dest, src in pairs}
        res = push(files, message)
    except (OSError, PushError) as e:
        print(f"pulse_push: FAILED -- {e}")
        return 3
    print(f"pulse_push: {'unchanged' if res['unchanged'] else 'pushed'} {res['sha'][:12]} "
          f"({len(res['paths'])} file(s), attempt {res['attempts']})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
