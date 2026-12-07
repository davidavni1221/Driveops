"""Outbox publisher: sends waiting alerts from the outbox table to SQS (spec §5).

Order of operations, per row:
  1. read the row (no transaction held while talking to the network)
  2. send it to SQS
  3. only after SQS accepted it: mark published_at
If the service dies between 2 and 3, the row is sent again next round. So delivery
is "at least once", and Cases drops duplicates by message_id (milestone 4).
If SQS fails, the row stays pending with attempts+1 and last_error, and the round
stops: the next round retries from the oldest row, so alerts keep their order.
"""

import asyncio
import logging
import sqlite3
from typing import Protocol

from app import db
from app.config import Settings

logger = logging.getLogger(__name__)


class Queue(Protocol):
    """Anything that can send one message. SqsQueue in production, a fake in tests."""

    def send(self, message_id: str, body: str) -> None:
        """Raise on failure."""


class SqsQueue:
    def __init__(self, queue_url: str, region: str | None = None, client=None):
        if client is None:
            import boto3
            from botocore.config import Config

            # Short timeouts (spec §5): a slow SQS must not block the loop for long.
            config = Config(connect_timeout=3, read_timeout=3, retries={"max_attempts": 2})
            # No keys here: on EC2 boto3 takes credentials from the IAM role (spec §8).
            client = boto3.client("sqs", region_name=region, config=config)
        self.client = client
        self.queue_url = queue_url

    def send(self, message_id: str, body: str) -> None:
        self.client.send_message(
            QueueUrl=self.queue_url,
            MessageBody=body,
            MessageAttributes={"message_id": {"DataType": "String", "StringValue": message_id}},
        )


def publish_pending(conn: sqlite3.Connection, queue: Queue, now: str, batch: int = 10) -> int:
    """Send up to `batch` waiting rows, oldest first. Returns how many were sent."""
    rows = conn.execute(
        "SELECT id, message_id, payload FROM outbox WHERE published_at IS NULL ORDER BY id LIMIT ?",
        (batch,),
    ).fetchall()

    sent = 0
    for row in rows:
        try:
            queue.send(row["message_id"], row["payload"])
        except Exception as exc:
            with db.write_transaction(conn):
                conn.execute(
                    "UPDATE outbox SET attempts = attempts + 1, last_error = ? WHERE id = ?",
                    (f"{type(exc).__name__}: {exc}"[:500], row["id"]),
                )
            logger.warning(
                "outbox send failed; will retry",
                extra={"message_id": row["message_id"], "error": str(exc)[:200]},
            )
            break  # keep the order: don't send newer alerts past a failed one
        with db.write_transaction(conn):
            conn.execute(
                "UPDATE outbox SET published_at = ?, attempts = attempts + 1, last_error = NULL"
                " WHERE id = ?",
                (now, row["id"]),
            )
        sent += 1
        logger.info("alert published", extra={"message_id": row["message_id"]})
    return sent


def _publish_once(settings: Settings, clock: db.Clock, queue: Queue) -> int:
    conn = db.connect(settings.db_path)
    try:
        return publish_pending(conn, queue, clock())
    finally:
        conn.close()


async def publisher_loop(settings: Settings, clock: db.Clock, queue: Queue) -> None:
    """Runs for the life of the service. An error is logged, never fatal."""
    while True:
        try:
            await asyncio.to_thread(_publish_once, settings, clock, queue)
        except Exception:
            logger.exception("outbox publish round failed")
        await asyncio.sleep(settings.publish_seconds)
