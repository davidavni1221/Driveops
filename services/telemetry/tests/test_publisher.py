import json
import sqlite3
import time

import boto3
import pytest
from botocore.stub import Stubber
from fastapi.testclient import TestClient

from app import db
from app.config import Settings
from app.main import create_app
from app.publisher import SqsQueue, publish_pending


class FakeQueue:
    """Stands in for SQS. Can be told to fail."""

    def __init__(self):
        self.sent: list[tuple[str, dict]] = []
        self.down = False

    def send(self, message_id: str, body: str) -> None:
        if self.down:
            raise ConnectionError("SQS unreachable")
        self.sent.append((message_id, json.loads(body)))


@pytest.fixture
def queue():
    return FakeQueue()


@pytest.fixture
def add_rows(client):
    def add(*message_ids: str) -> None:
        conn = sqlite3.connect(client.app.state.settings.db_path)
        with conn:
            conn.executemany(
                "INSERT INTO outbox (message_id, payload, created_at) VALUES (?, ?, 'x')",
                [(m, json.dumps({"message_id": m})) for m in message_ids],
            )
        conn.close()

    return add


@pytest.fixture
def publish(client, clock, queue):
    def run(batch: int = 10) -> int:
        conn = db.connect(client.app.state.settings.db_path)
        try:
            return publish_pending(conn, queue, clock(), batch)
        finally:
            conn.close()

    return run


def test_sends_pending_rows_in_order_and_marks_them(add_rows, publish, queue, sql, clock):
    add_rows("a", "b", "c")
    assert publish() == 3
    assert [m for m, _ in queue.sent] == ["a", "b", "c"]
    rows = sql("SELECT published_at, attempts, last_error FROM outbox")
    assert all(tuple(r) == (clock(), 1, None) for r in rows)


def test_published_rows_are_not_sent_again(add_rows, publish, queue):
    add_rows("a")
    publish()
    assert publish() == 0
    assert len(queue.sent) == 1


def test_failure_keeps_the_row_pending_and_stops_the_round(add_rows, publish, queue, sql):
    add_rows("a", "b")
    queue.down = True
    assert publish() == 0
    a, b = sql("SELECT published_at, attempts, last_error FROM outbox ORDER BY id")
    assert a["published_at"] is None
    assert a["attempts"] == 1
    assert a["last_error"] == "ConnectionError: SQS unreachable"
    assert b["attempts"] == 0  # not tried: order is kept

    queue.down = False  # SQS is back
    assert publish() == 2
    assert [m for m, _ in queue.sent] == ["a", "b"]
    assert sql("SELECT last_error FROM outbox WHERE message_id = 'a'")[0][0] is None


def test_batch_size(add_rows, publish):
    add_rows(*[f"m{i}" for i in range(15)])
    assert publish(batch=10) == 10
    assert publish(batch=10) == 5


def test_failed_event_reaches_the_queue(client, publish, queue):
    """Whole path inside Telemetry: event → outbox (same transaction) → queue."""
    client.post("/runs", json={"run_id": "run-1", "station_id": "S2", "disk_id": "D-5003"})
    client.post(
        "/runs/run-1/events",
        json={
            "event_id": "run-1-0007",
            "run_id": "run-1",
            "station_id": "S2",
            "seq": 7,
            "stage": "UPLOAD",
            "status": "FAILED",
            "progress": {"bytes_done": 10, "bytes_total": 100},
            "error_code": "UPLOAD_DISK_REMOVED",
            "message": "read failed errno=ENODEV",
            "ts": "2026-12-12T08:00:00Z",
        },
    )
    publish()
    [(message_id, alert)] = queue.sent
    assert message_id == "run-1-0007"
    assert alert["alert_code"] == "UPLOAD_DISK_REMOVED"
    assert alert["disk_id"] == "D-5003"


# --- the real SQS client, without network --------------------------------------


def test_sqs_queue_calls_send_message():
    """botocore's Stubber checks the exact request instead of calling AWS."""
    client = boto3.client("sqs", region_name="eu-west-1")
    url = "https://sqs.eu-west-1.amazonaws.com/123456789012/alerts"
    with Stubber(client) as stub:
        stub.add_response(
            "send_message",
            {"MessageId": "sqs-1", "MD5OfMessageBody": "x"},
            {
                "QueueUrl": url,
                "MessageBody": '{"a": 1}',
                "MessageAttributes": {"message_id": {"DataType": "String", "StringValue": "m1"}},
            },
        )
        SqsQueue(url, client=client).send("m1", '{"a": 1}')
        stub.assert_no_pending_responses()


def test_sqs_error_is_raised():
    client = boto3.client("sqs", region_name="eu-west-1")
    with Stubber(client) as stub:
        stub.add_client_error("send_message", service_error_code="AccessDenied")
        with pytest.raises(Exception, match="AccessDenied"):
            SqsQueue("https://example/q", client=client).send("m1", "{}")


# --- the background loop -------------------------------------------------------


def wait_for(predicate, seconds: float = 3) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def test_background_loop_publishes(tmp_path, clock, queue):
    settings = Settings(db_path=str(tmp_path / "t.db"), publish_seconds=0.05)
    with TestClient(create_app(settings, clock=clock, queue=queue)) as client:
        conn = sqlite3.connect(settings.db_path)
        with conn:
            conn.execute(
                "INSERT INTO outbox (message_id, payload, created_at) VALUES ('a', '{}', 'x')"
            )
        conn.close()
        assert wait_for(lambda: queue.sent)
        assert client.get("/health").status_code == 200


def test_without_queue_url_alerts_wait_in_the_outbox(tmp_path, clock):
    settings = Settings(db_path=str(tmp_path / "t.db"), publish_seconds=0.05)
    with TestClient(create_app(settings, clock=clock)):
        conn = sqlite3.connect(settings.db_path)
        with conn:
            conn.execute(
                "INSERT INTO outbox (message_id, payload, created_at) VALUES ('a', '{}', 'x')"
            )
        time.sleep(0.3)
        assert conn.execute("SELECT published_at FROM outbox").fetchone() == (None,)
        conn.close()
