"""The weekly VACUUM must not leave a database-sized -wal file behind
(2026-12-30): Railway bills its cached copy as memory until a restart."""
import sqlite3

import pytest

import db
from db_parts import summaries


@pytest.fixture
def live(tmp_path, monkeypatch):
    """A WAL database with a second connection open, as the batch process has."""
    path = tmp_path / "reports.db"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, x BLOB)")
    conn.executemany("INSERT INTO t (x) VALUES (?)", [(bytes(4000),)] * 500)
    conn.execute("DELETE FROM t WHERE id % 5 = 0")
    conn.commit()
    other = sqlite3.connect(path)
    other.execute("SELECT COUNT(*) FROM t").fetchone()
    monkeypatch.setattr(db, "get_connection", lambda: conn)
    monkeypatch.setattr(summaries, "WAL_TRUNCATE_WAIT_MS", 50)
    yield conn, other, tmp_path / "reports.db-wal"
    other.close()
    conn.close()


def test_the_wal_file_is_emptied_and_the_rows_stay(live):
    conn, other, wal = live
    res = db.vacuum_db()
    assert wal.stat().st_size == 0
    assert res["wal_busy"] == 0
    assert res["pages_after"] < res["pages_before"]
    assert other.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 400
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 30000


def test_an_open_reader_leaves_the_file_and_breaks_nothing(live):
    conn, other, wal = live
    cur = other.execute("SELECT * FROM t")
    cur.fetchone()
    res = db.vacuum_db()
    assert res["wal_busy"] == 1
    assert wal.stat().st_size > 0
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 30000
    cur.close()
    conn.execute("INSERT INTO t (x) VALUES (?)", (b"after",))
    conn.commit()
    assert other.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 401
