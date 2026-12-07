"""SQLite access with the standard library: plain SQL, no ORM.

One connection per request. "with conn:" wraps a block in a transaction:
commit if it finishes, rollback if it raises. That is what makes the outbox
pattern work later: event, run update and outbox row commit together or not at all.
"""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = (Path(__file__).parent / "schema.sql").read_text()

# The three simulated stations (spec §2).
STATIONS = [("S1", "Station 1"), ("S2", "Station 2"), ("S3", "Station 3")]


def connect(db_path: str) -> sqlite3.Connection:
    # check_same_thread=False: FastAPI may open the connection in one worker thread
    # and use it in another. Safe here, because one request uses it at a time.
    conn = sqlite3.connect(db_path, timeout=5, check_same_thread=False)
    conn.row_factory = sqlite3.Row  # rows behave like dicts: row["run_id"]
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: str) -> None:
    conn = connect(db_path)
    try:
        # WAL: readers don't block the writer (API + background workers share the file).
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        with conn:
            conn.executemany("INSERT OR IGNORE INTO stations VALUES (?, ?)", STATIONS)
    finally:
        conn.close()


def connection(db_path: str) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path)
    try:
        yield conn
    finally:
        conn.close()


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")
