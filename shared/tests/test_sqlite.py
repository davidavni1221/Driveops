import sqlite3

import pytest

from shared.sqlite import connect, init_schema, write_transaction


@pytest.fixture
def path(tmp_path):
    p = str(tmp_path / "t.db")
    init_schema(p, "CREATE TABLE IF NOT EXISTS t (x INTEGER PRIMARY KEY);")
    return p


def count(path) -> int:
    return sqlite3.connect(path).execute("SELECT COUNT(*) FROM t").fetchone()[0]


def test_commit_when_the_block_finishes(path):
    conn = connect(path)
    with write_transaction(conn):
        conn.execute("INSERT INTO t VALUES (1)")
    assert count(path) == 1


def test_rollback_when_the_block_raises(path):
    conn = connect(path)
    with pytest.raises(ValueError), write_transaction(conn):
        conn.execute("INSERT INTO t VALUES (1)")
        raise ValueError("stop")
    assert count(path) == 0


def test_wal_mode_and_dict_rows(path):
    conn = connect(path)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    with write_transaction(conn):
        conn.execute("INSERT INTO t VALUES (7)")
    assert conn.execute("SELECT x FROM t").fetchone()["x"] == 7
