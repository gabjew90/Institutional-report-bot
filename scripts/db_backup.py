"""Nightly backup of the production database, stored outside Railway
(2026-12-15, owner approved).

The database lived in one file on one Railway volume with no copy anywhere.
Railway's own backups need the Pro plan, keep a daily copy for six days and
are deleted with the volume. This stores a compressed snapshot as a RELEASE
ASSET of the owner's private repository: an asset is not in Git history, so
deleting one removes it, and the file limit is 2 GiB against about 105 MB.

One run, in this order. Any failure raises, and the job pages ops:

1. `VACUUM INTO` writes a consistent copy from one read transaction while
   the worker keeps writing.
2. The copy must pass `integrity_check`. The manifest (row count of every
   table, sizes, hashes) is taken from the copy, never from the live file.
3. The destination must answer that it is private. A public repository is
   refused before a byte is sent.
4. Upload, then download what was stored, unpack it and check it against
   the manifest: hash, integrity and every row count. Every night is a
   restore test.
5. Only then are copies past the newest KEEP deleted, and the marker file
   `db-backup.json` beside the database is written. `stale_reason` reads
   the marker from the other process, so a job that never ran is noticed.

By hand, on a machine where `gh` is signed in (nothing is overwritten):

    py -3.12 scripts/db_backup.py list
    py -3.12 scripts/db_backup.py restore --out restored.db [--name reports-...]

To put a restored file into production see OPERATIONS.md.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

REPO = "gabjew90/institutional-report-bot-private"
TAG = "db-backups"
KEEP = 14
STALE_AFTER = timedelta(hours=36)
MARKER = "db-backup.json"
_NAME_RE = re.compile(r"^reports-(\d{8}T\d{6}Z)\.(db\.gz|manifest\.json)$")
_CHUNK = 1 << 20


class BackupError(RuntimeError):
    """The backup was not made or could not be proven."""


# ------------------------------------------------------------- the snapshot

def snapshot(src: str, dest: str) -> None:
    """A consistent copy of the live database. VACUUM INTO reads inside one
    transaction, so concurrent writers neither block it nor leak into it."""
    if os.path.exists(dest):
        raise BackupError(f"refusing to write over {dest}")
    conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=30)
    try:
        conn.execute("VACUUM INTO ?", (dest,))
    finally:
        conn.close()


def describe(path: str) -> dict:
    """Integrity and the row count of every table of one database file."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    try:
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            raise BackupError(f"integrity_check: {str(ok)[:200]}")
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        rows = {n: conn.execute('SELECT COUNT(*) FROM "{}"'.format(n.replace('"', '""'))).fetchone()[0]
                for n in names}
    finally:
        conn.close()
    if not rows:
        raise BackupError("the snapshot has no tables")
    return {"integrity": "ok", "rows": rows}


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(_CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def check_restored(gz_path: str, out_path: str, manifest: dict) -> dict:
    """Unpack a stored copy and prove it is the snapshot the manifest
    describes. Returns what was checked."""
    if sha256(gz_path) != manifest["gz_sha256"]:
        raise BackupError("the stored file is not the file that was uploaded")
    with gzip.open(gz_path, "rb") as src, open(out_path, "wb") as dst:
        shutil.copyfileobj(src, dst, _CHUNK)
    if sha256(out_path) != manifest["db_sha256"]:
        raise BackupError("the unpacked database does not match the snapshot")
    found = describe(out_path)["rows"]
    if found != manifest["rows"]:
        wrong = sorted(k for k in set(found) | set(manifest["rows"]) if found.get(k) != manifest["rows"].get(k))
        raise BackupError(f"row counts differ in {wrong[:5]}")
    return {"tables": len(found), "rows": sum(found.values())}


# ------------------------------------------------------------- the storage

class ReleaseStore:
    """Assets of one release in a private GitHub repository."""

    def __init__(self, token: str, repo: str = REPO, tag: str = TAG):
        if not token:
            raise BackupError("no GitHub token")
        self.token, self.repo, self.tag = token, repo, tag

    def _open(self, method: str, url: str, *, data=None, headers: dict | None = None, timeout: int = 60):
        h = {"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
             "User-Agent": "db-backup"}
        h.update(headers or {})
        req = urllib.request.Request(url, data=data, headers=h, method=method)
        return urllib.request.build_opener(_DropAuthOnRedirect).open(req, timeout=timeout)

    def _json(self, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        with self._open(method, f"https://api.github.com/repos/{self.repo}{path}", data=data) as r:
            raw = r.read()
        return json.loads(raw) if raw else None

    def is_private(self) -> bool:
        info = self._json("GET", "")
        return info.get("private") is True and info.get("visibility") == "private"

    def _release_id(self) -> int:
        try:
            return self._json("GET", f"/releases/tags/{self.tag}")["id"]
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
        return self._json("POST", "/releases", {
            "tag_name": self.tag, "name": "Database backups", "prerelease": True,
            "body": "Written by scripts/db_backup.py. The newest copies are kept, older ones are deleted."})["id"]

    def list(self) -> list[dict]:
        rid, out, page = self._release_id(), [], 1
        while True:
            got = self._json("GET", f"/releases/{rid}/assets?per_page=100&page={page}")
            out += [{"id": a["id"], "name": a["name"], "size": a["size"], "state": a.get("state")} for a in got]
            if len(got) < 100:
                return out
            page += 1

    def upload(self, path: str, name: str) -> None:
        url = (f"https://uploads.github.com/repos/{self.repo}/releases/{self._release_id()}/assets?name="
               + urllib.parse.quote(name))
        with open(path, "rb") as fh:
            with self._open("POST", url, data=fh, timeout=900,
                            headers={"Content-Type": "application/octet-stream",
                                     "Content-Length": str(os.path.getsize(path))}) as r:
                got = json.loads(r.read())
        if got.get("state") != "uploaded" or got.get("size") != os.path.getsize(path):
            raise BackupError(f"{name} was not stored whole")

    def download(self, name: str, dest: str) -> None:
        asset = next((a for a in self.list() if a["name"] == name), None)
        if asset is None:
            raise BackupError(f"{name} is not stored")
        with self._open("GET", f"https://api.github.com/repos/{self.repo}/releases/assets/{asset['id']}",
                        headers={"Accept": "application/octet-stream"}, timeout=900) as r, open(dest, "wb") as fh:
            shutil.copyfileobj(r, fh, _CHUNK)

    def delete(self, asset: dict) -> None:
        self._json("DELETE", f"/releases/assets/{asset['id']}")


class _DropAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """An asset download redirects to a signed storage address, which must
    not be sent the GitHub token."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname:
            new.remove_header("Authorization")
        return new


def expired(assets: list[dict], keep: int = KEEP) -> list[dict]:
    """The stored files retention removes: every copy past the newest
    `keep`. Files this module did not name are never touched."""
    stamps = sorted({m.group(1) for a in assets if (m := _NAME_RE.match(a["name"]))}, reverse=True)
    old = set(stamps[keep:])
    return [a for a in assets if (m := _NAME_RE.match(a["name"])) and m.group(1) in old]


# ------------------------------------------------------------- one run

def run(db_path: str, store, *, keep: int = KEEP, now: datetime | None = None, work_dir: str | None = None) -> dict:
    """Make, store, prove and rotate one backup. Returns the marker."""
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    with tempfile.TemporaryDirectory(prefix="db-backup-", dir=work_dir) as tmp:
        snap, gz = os.path.join(tmp, "snapshot.db"), os.path.join(tmp, "snapshot.db.gz")
        if shutil.disk_usage(tmp).free < 3 * os.path.getsize(db_path):
            raise BackupError("not enough free disk for a snapshot")
        snapshot(db_path, snap)
        manifest = {"taken_at": stamp, **describe(snap), "db_bytes": os.path.getsize(snap), "db_sha256": sha256(snap)}
        with open(snap, "rb") as src, gzip.open(gz, "wb", compresslevel=6) as dst:
            shutil.copyfileobj(src, dst, _CHUNK)
        os.unlink(snap)
        manifest.update(gz_bytes=os.path.getsize(gz), gz_sha256=sha256(gz))
        man = os.path.join(tmp, "manifest.json")
        with open(man, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=1)

        if not store.is_private():
            raise BackupError("the backup repository is not private: nothing was uploaded")
        name = f"reports-{stamp}"
        try:
            store.upload(gz, f"{name}.db.gz")
            store.upload(man, f"{name}.manifest.json")
            os.unlink(gz)
            back, out, man_back = (os.path.join(tmp, n) for n in ("back.gz", "restored.db", "back.json"))
            store.download(f"{name}.manifest.json", man_back)
            store.download(f"{name}.db.gz", back)
            with open(man_back, encoding="utf-8") as fh:
                stored = json.load(fh)
            if stored != manifest:
                raise BackupError("the stored manifest differs from the one written")
            proven = check_restored(back, out, stored)
        except Exception:
            # an unproven copy must not hold a place a proven one needs
            _discard(store, name)
            raise

    gone = expired(store.list(), keep)
    for a in gone:
        store.delete(a)
    marker = {"name": name, "verified_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "gz_bytes": manifest["gz_bytes"], "deleted": [a["name"] for a in gone], **proven}
    path = os.path.join(os.path.dirname(os.path.abspath(db_path)), MARKER)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(marker, fh)
    os.replace(path + ".tmp", path)
    return marker


def _discard(store, name: str) -> None:
    try:
        for a in store.list():
            if a["name"].startswith(name + "."):
                store.delete(a)
    except Exception as e:
        log.warning(f"could not remove the unproven copy {name}: {type(e).__name__}: {e}")


def stale_reason(db_path: str, now: datetime | None = None) -> str:
    """Why the newest proven backup is too old, or "" when it is not."""
    path = os.path.join(os.path.dirname(os.path.abspath(db_path)), MARKER)
    try:
        with open(path, encoding="utf-8") as fh:
            at = datetime.fromisoformat(json.load(fh)["verified_at"])
    except FileNotFoundError:
        return "no database backup has ever been proven"
    except (ValueError, KeyError, OSError) as e:
        return f"the backup marker cannot be read ({type(e).__name__})"
    age = (now or datetime.now(timezone.utc)) - at
    if age > STALE_AFTER:
        return f"the newest proven database backup is {age.total_seconds() / 3600:.0f} hours old"
    return ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    b = sub.add_parser("run", help="on the worker: make, store and prove a backup now")
    b.add_argument("--db", default="/data/reports.db")
    r = sub.add_parser("restore")
    r.add_argument("--out", required=True)
    r.add_argument("--name", help="reports-<stamp>; the newest when omitted")
    a = ap.parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN") or subprocess.run(
        ["gh", "auth", "token"], capture_output=True, text=True).stdout.strip()
    store = ReleaseStore(token)
    if a.cmd == "run":
        print(json.dumps(run(a.db, store)))
        return 0
    assets = sorted((x for x in store.list() if _NAME_RE.match(x["name"])), key=lambda x: x["name"])
    if a.cmd == "list":
        for x in assets:
            print(f"{x['name']:44} {x['size'] / 1e6:9.1f} MB")
        return 0
    if os.path.exists(a.out):
        print(f"{a.out} exists: choose another name", file=sys.stderr)
        return 1
    names = [x["name"][:-len(".db.gz")] for x in assets if x["name"].endswith(".db.gz")]
    name = a.name or (names[-1] if names else None)
    if not name:
        print("no backup is stored", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="db-restore-") as tmp:
        gz, man = os.path.join(tmp, "b.gz"), os.path.join(tmp, "m.json")
        store.download(f"{name}.manifest.json", man)
        store.download(f"{name}.db.gz", gz)
        with open(man, encoding="utf-8") as fh:
            manifest = json.load(fh)
        try:
            proven = check_restored(gz, a.out, manifest)
        except Exception:
            if os.path.exists(a.out):
                os.unlink(a.out)
            raise
    print(f"{name} restored to {a.out}: {proven['tables']} tables, {proven['rows']} rows, integrity ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
