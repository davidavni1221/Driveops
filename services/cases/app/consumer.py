"""SQS consumer: turns alerts from Telemetry into cases (spec §5, FR2).

Idempotent consumer. For each message:
  1. in ONE transaction: skip if its message_id was already processed; otherwise
     open / reopen / update the case AND record the message_id as processed;
  2. only after the commit: delete the message from SQS.
SQS Standard may deliver a message twice or out of order. If we crash between 1 and
2, the message comes back, step 1 sees it was processed, and step 2 deletes it.
A message that can't be processed (bad JSON, wrong shape) is never deleted:
after 5 receives SQS moves it to the dead-letter queue for inspection.

Alert → case:
  no case for this run + stage + code  → open a new ALERT case
  the case is RESOLVED                  → reopen it (OPEN, unassigned again)
  the case is still open                → add the repeat to its history
"""

import asyncio
import json
import logging
import sqlite3
from dataclasses import dataclass
from typing import Protocol

from app import db
from app.cases import add_action, create_case
from app.config import Settings
from app.models import AlertMessage

logger = logging.getLogger(__name__)


@dataclass
class Message:
    receipt_handle: str  # SQS's handle for deleting this delivery
    body: str


class Receiver(Protocol):
    def receive(self) -> list[Message]: ...
    def delete(self, receipt_handle: str) -> None: ...


class SqsReceiver:
    def __init__(self, queue_url: str, region: str | None, wait_seconds: int, client=None):
        if client is None:
            import boto3
            from botocore.config import Config

            # read_timeout must be longer than the long-poll wait.
            config = Config(connect_timeout=3, read_timeout=wait_seconds + 5)
            client = boto3.client("sqs", region_name=region, config=config)
        self.client = client
        self.queue_url = queue_url
        self.wait_seconds = wait_seconds

    def receive(self) -> list[Message]:
        response = self.client.receive_message(
            QueueUrl=self.queue_url,
            MaxNumberOfMessages=10,
            WaitTimeSeconds=self.wait_seconds,  # long polling: fewer empty calls
        )
        return [Message(m["ReceiptHandle"], m["Body"]) for m in response.get("Messages", [])]

    def delete(self, receipt_handle: str) -> None:
        self.client.delete_message(QueueUrl=self.queue_url, ReceiptHandle=receipt_handle)


def handle_alert(conn: sqlite3.Connection, alert: AlertMessage, now: str) -> str:
    """Apply one alert. Returns what happened: opened, reopened, repeated or duplicate."""
    with db.write_transaction(conn):
        seen = conn.execute(
            "SELECT 1 FROM processed_messages WHERE message_id = ?", (alert.message_id,)
        ).fetchone()
        if seen:
            return "duplicate"

        case = conn.execute(
            "SELECT case_id, status, owner_team FROM cases WHERE type = 'ALERT'"
            " AND run_id = ? AND stage = ? AND error_code = ?",
            (alert.run_id, alert.stage, alert.alert_code),
        ).fetchone()

        if case is None:
            outcome = "opened"
            case_id = create_case(
                conn,
                user="system",
                now=now,
                type="ALERT",
                disk_id=alert.disk_id,
                run_id=alert.run_id,
                station_id=alert.station_id,
                stage=alert.stage,
                error_code=alert.alert_code,
                description=alert.message,
                details=alert.details,
            )
        elif case["status"] == "RESOLVED":
            outcome = "reopened"
            case_id = case["case_id"]
            conn.execute(
                "UPDATE cases SET status = 'OPEN', owner_team = NULL, details = ?,"
                " updated_at = ? WHERE case_id = ?",
                (json.dumps(alert.details), now, case_id),
            )
            add_action(
                conn,
                case_id,
                "REOPENED",
                "system",
                now,
                from_status="RESOLVED",
                to_status="OPEN",
                note=f"alert recurred: {alert.message}"
                + (f" (was owned by {case['owner_team']})" if case["owner_team"] else ""),
            )
        else:
            outcome = "repeated"
            case_id = case["case_id"]
            conn.execute(
                "UPDATE cases SET details = ?, updated_at = ? WHERE case_id = ?",
                (json.dumps(alert.details), now, case_id),
            )
            add_action(conn, case_id, "ALERT_REPEATED", "system", now, note=alert.message)

        conn.execute(
            "INSERT INTO processed_messages (message_id, case_id, processed_at) VALUES (?, ?, ?)",
            (alert.message_id, case_id, now),
        )
    return outcome


def process_batch(settings: Settings, clock: db.Clock, receiver: Receiver) -> int:
    """Receive once and handle each message. Returns how many were deleted."""
    deleted = 0
    conn = db.connect(settings.db_path)
    try:
        for message in receiver.receive():
            try:
                alert = AlertMessage.model_validate_json(message.body)
                outcome = handle_alert(conn, alert, clock())
            except Exception:
                # Not deleted: SQS will deliver it again, and after 5 tries to the DLQ.
                logger.exception("alert message failed; left in the queue")
                continue
            logger.info("alert handled", extra={"message_id": alert.message_id, "outcome": outcome})
            try:
                receiver.delete(message.receipt_handle)
                deleted += 1
            except Exception:
                # Already committed. It will come back and be seen as a duplicate.
                logger.exception("delete failed; the message will return as a duplicate")
    finally:
        conn.close()
    return deleted


async def consumer_loop(settings: Settings, clock: db.Clock, receiver: Receiver) -> None:
    """Runs for the life of the service. An error is logged, never fatal."""
    while True:
        try:
            await asyncio.to_thread(process_batch, settings, clock, receiver)
        except Exception:
            logger.exception("consumer round failed")
            await asyncio.sleep(5)  # e.g. SQS unreachable: don't spin
