"""SQLite helpers used by every service: plain SQL with the standard library.

One connection per request. Writes go through write_transaction(), which takes the
write lock before the first read, so two requests can't both read old state and
overwrite each other.
"""

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

# Returns the current server time as an ISO string. Tests replace it with a fake clock.
Clock = Callable[[], str]


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def connect(db_path: str) -> sqlite3.Connection:
    # check_same_thread=False: FastAPI may open the connection in one worker thread
    # and use it in another. Safe here, because one request uses it at a time.
    conn = sqlite3.connect(db_path, timeout=5, check_same_thread=False)
    conn.row_factory = sqlite3.Row  # rows behave like dicts: row["run_id"]
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(db_path: str, schema: str) -> None:
    """Create tables (CREATE TABLE IF NOT EXISTS ...) and switch to WAL mode."""
    conn = connect(db_path)
    try:
        # WAL: readers don't block the writer (API + background workers share the file).
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(schema)
    finally:
        conn.close()


def connection(db_path: str) -> Iterator[sqlite3.Connection]:
    """FastAPI dependency body: open a connection for one request, close it after."""
    conn = connect(db_path)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def write_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """A transaction that takes the write lock at the start, before any read.

    Commit if the block finishes, rollback if it raises.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
