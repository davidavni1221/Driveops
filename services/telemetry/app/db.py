"""Telemetry's database: its schema and stations. Generic helpers live in shared.sqlite.

"with write_transaction(conn):" is what makes the outbox pattern work: event, run
update and outbox row commit together or not at all.
"""

from pathlib import Path

# Re-exported, so the rest of the service keeps using db.connect, db.Clock, ...
from shared.sqlite import Clock as Clock
from shared.sqlite import connect as connect
from shared.sqlite import connection as connection
from shared.sqlite import init_schema
from shared.sqlite import utc_now as utc_now
from shared.sqlite import write_transaction as write_transaction

SCHEMA = (Path(__file__).parent / "schema.sql").read_text()

# The three simulated stations (spec §2).
STATIONS = [("S1", "Station 1"), ("S2", "Station 2"), ("S3", "Station 3")]


def init_db(db_path: str) -> None:
    init_schema(db_path, SCHEMA)
    conn = connect(db_path)
    try:
        with conn:
            conn.executemany("INSERT OR IGNORE INTO stations VALUES (?, ?)", STATIONS)
    finally:
        conn.close()
