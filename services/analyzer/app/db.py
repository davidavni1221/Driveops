"""Analyzer's database. Generic helpers live in shared.sqlite."""

from pathlib import Path

from shared.sqlite import Clock as Clock
from shared.sqlite import connect as connect
from shared.sqlite import connection as connection
from shared.sqlite import init_schema
from shared.sqlite import utc_now as utc_now
from shared.sqlite import write_transaction as write_transaction

SCHEMA = (Path(__file__).parent / "schema.sql").read_text()


def init_db(db_path: str) -> None:
    init_schema(db_path, SCHEMA)
