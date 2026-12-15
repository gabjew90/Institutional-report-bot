"""The nightly database backup (scripts/db_backup.py, 2026-12-15): what is
stored is a consistent snapshot that restores, a public destination is
refused, and retention removes old files and nothing else."""
import gzip
import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pytest

from scripts import db_backup as B


class Store:
    """A release in memory, with the faults a real one can have."""

    def __init__(self, private=True):
        self.files, self.private, self.on_store = {}, private, lambda n, b: b

    def is_private(self):
        return self.private

    def list(self):
        return [{"id": n, "name": n, "size": len(b), "state": "uploaded"} for n, b in self.files.items()]

    def upload(self, path, name):
        self.files[name] = self.on_store(name, open(path, "rb").read())

    def download(self, name, dest):
        open(dest, "wb").write(self.files[name])

    def delete(self, asset):
        del self.files[asset["name"]]


@pytest.fixture
def live(tmp_path):
    path = str(tmp_path / "reports.db")
    c = sqlite3.connect(path)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE a (id INTEGER PRIMARY KEY, v TEXT)")
    c.execute("CREATE TABLE pair (id INTEGER PRIMARY KEY, v TEXT)")
    c.executemany("INSERT INTO a (v) VALUES (?)", [("x" * 50,)] * 500)
    c.executemany("INSERT INTO pair (v) VALUES (?)", [("x" * 50,)] * 500)
    c.commit()
    yield path, c
    c.close()


def test_a_backup_restores_to_the_snapshot_not_to_the_live_file(live, tmp_path):
    path, conn = live
    store = Store()

    def grow(name, data):           # the worker keeps writing while the file is being stored
        conn.execute("INSERT INTO a (v) VALUES ('later')")
        conn.commit()
        return data
    store.on_store = grow
    marker = B.run(path, store)
    assert marker["tables"] == 2 and marker["rows"] == 1000
    assert conn.execute("SELECT COUNT(*) FROM a").fetchone()[0] > 500
    man = json.loads(store.files[marker["name"] + ".manifest.json"])
    assert man["rows"] == {"a": 500, "pair": 500}
    gz = tmp_path / "copy.gz"
    gz.write_bytes(store.files[marker["name"] + ".db.gz"])
    assert B.check_restored(str(gz), str(tmp_path / "out.db"), man) == {"tables": 2, "rows": 1000}
    assert B.stale_reason(path) == ""


def test_a_snapshot_taken_during_writes_is_one_moment(live, tmp_path):
    """Two tables always written in one transaction hold the same count in
    the copy, whenever it was taken."""
    path, _ = live
    stop = threading.Event()

    def writer():
        c = sqlite3.connect(path, timeout=30)
        while not stop.is_set():
            with c:
                c.execute("INSERT INTO a (v) VALUES ('w')")
                c.execute("INSERT INTO pair (v) VALUES ('w')")
        c.close()
    t = threading.Thread(target=writer)
    t.start()
    try:
        for i in range(5):
            dest = str(tmp_path / f"s{i}.db")
            B.snapshot(path, dest)
            rows = B.describe(dest)["rows"]
            assert rows["a"] == rows["pair"]
    finally:
        stop.set()
        t.join()


def test_a_destination_that_is_not_private_gets_nothing(live):
    path, _ = live
    store = Store(private=False)
    with pytest.raises(B.BackupError, match="not private"):
        B.run(path, store)
    assert store.files == {} and B.stale_reason(path)


@pytest.mark.parametrize("damage", [
    lambda n, b: b[:-10] if n.endswith(".gz") else b,
    lambda n, b: gzip.compress(b"not a database") if n.endswith(".gz") else b,
    lambda n, b: b.replace(b'"a": 500', b'"a": 499'),
])
def test_a_copy_that_cannot_be_proven_is_a_failure_and_deletes_nothing(live, damage):
    path, _ = live
    store = Store()
    old = [f"reports-202601{d:02d}T000000Z.db.gz" for d in range(1, 21)]
    store.files.update({n: b"old" for n in old})
    store.on_store = damage
    with pytest.raises(B.BackupError):
        B.run(path, store)
    assert set(old) == set(store.files), "older copies stay, and the unproven one takes no place"
    assert B.stale_reason(path)


def test_retention_is_bounded_and_touches_only_its_own_files(live):
    path, _ = live
    store = Store()
    store.files["notes.txt"] = b"someone else's"
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    for d in range(20):
        B.run(path, store, now=start + timedelta(days=d))
    ours = sorted(n for n in store.files if n.startswith("reports-"))
    assert len(ours) == 2 * B.KEEP and "notes.txt" in store.files
    assert ours[0].startswith("reports-20261207") and ours[-1].startswith("reports-20261220")


def test_the_watchdog_speaks_when_no_recent_copy_is_proven(live):
    path, _ = live
    assert "ever" in B.stale_reason(path)
    B.run(path, Store())
    now = datetime.now(timezone.utc)
    assert B.stale_reason(path, now + timedelta(hours=30)) == ""
    assert "hours old" in B.stale_reason(path, now + timedelta(hours=40))


def test_a_corrupt_database_is_never_called_a_backup(tmp_path):
    p = tmp_path / "x.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE t (v TEXT)")
    c.execute("CREATE INDEX i ON t (v)")
    c.executemany("INSERT INTO t VALUES (?)", [(str(i) * 40,) for i in range(3000)])
    c.commit()
    c.close()
    raw = bytearray(p.read_bytes())
    raw[len(raw) // 2: len(raw) // 2 + 4096] = os.urandom(4096)
    p.write_bytes(raw)
    with pytest.raises((B.BackupError, sqlite3.DatabaseError)):
        B.describe(str(p))


def test_the_token_is_not_sent_to_the_storage_host():
    import urllib.request
    req = urllib.request.Request("https://api.github.com/x", headers={"Authorization": "Bearer s"})
    h = B._DropAuthOnRedirect()
    assert h.redirect_request(req, None, 302, "", {}, "https://blob.example.net/y").get_header("Authorization") is None
    assert h.redirect_request(req, None, 302, "", {}, "https://api.github.com/z").get_header("Authorization")
