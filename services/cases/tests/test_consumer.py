import json
import time

import boto3
import pytest
from botocore.stub import Stubber
from fastapi.testclient import TestClient

from app import db
from app.config import Settings
from app.consumer import Message, SqsReceiver, handle_alert, process_batch
from app.main import create_app
from app.models import AlertMessage


def alert(message_id="run-1-0007", code="COPY_DEVICE_REMOVED", **changes) -> dict:
    body = {
        "message_id": message_id,
        "type": "ALERT",
        "alert_code": code,
        "run_id": "run-1",
        "station_id": "S2",
        "disk_id": "D-5003",
        "stage": "COPY",
        "message": "read failed errno=ENODEV",
        "detected_at": "2026-12-12T10:00:00.000+00:00",
        "details": {},
    }
    return body | changes


class FakeReceiver:
    """Behaves like an SQS queue: a message stays until it is deleted."""

    def __init__(self, *bodies: str):
        self.messages = {f"rh-{i}": body for i, body in enumerate(bodies)}
        self.deleted: list[str] = []
        self.delete_fails = False

    def receive(self) -> list[Message]:
        return [Message(handle, body) for handle, body in self.messages.items()]

    def delete(self, receipt_handle: str) -> None:
        if self.delete_fails:
            raise ConnectionError("SQS unreachable")
        del self.messages[receipt_handle]
        self.deleted.append(receipt_handle)


@pytest.fixture
def handle(client, clock):
    def apply(body: dict) -> str:
        conn = db.connect(client.app.state.settings.db_path)
        try:
            return handle_alert(conn, AlertMessage.model_validate(body), clock())
        finally:
            conn.close()

    return apply


@pytest.fixture
def batch(client, clock):
    return lambda receiver: process_batch(client.app.state.settings, clock, receiver)


def all_cases(client) -> list[dict]:
    conn = db.connect(client.app.state.settings.db_path)
    ids = [r[0] for r in conn.execute("SELECT case_id FROM cases ORDER BY case_id")]
    conn.close()
    return [client.get(f"/cases/{i}").json() for i in ids]


# --- alert → case --------------------------------------------------------------


def test_new_alert_opens_an_unassigned_case(client, handle):
    assert handle(alert(details={"bytes_done": 10})) == "opened"
    [case] = all_cases(client)
    assert (case["type"], case["status"], case["owner_team"]) == ("ALERT", "OPEN", None)
    assert (case["run_id"], case["stage"], case["error_code"]) == (
        "run-1",
        "COPY",
        "COPY_DEVICE_REMOVED",
    )
    assert case["description"] == "read failed errno=ENODEV"
    assert case["details"] == {"bytes_done": 10}
    assert case["actions"][0]["user"] == "system"


def test_same_message_twice_changes_nothing(client, handle):
    handle(alert())
    before = all_cases(client)
    assert handle(alert()) == "duplicate"
    assert all_cases(client) == before


def test_repeat_while_open_is_added_to_history(client, handle):
    handle(alert())
    assert handle(alert(message_id="stall-run-1-9")) == "repeated"
    [case] = all_cases(client)  # still one case (FR2)
    assert [a["type"] for a in case["actions"]] == ["OPENED", "ALERT_REPEATED"]


def test_recurrence_reopens_a_resolved_case(client, handle):
    handle(alert())
    case_id = all_cases(client)[0]["case_id"]
    headers = {"X-Demo-User": "dana"}
    client.patch(f"/cases/{case_id}", json={"status": "INVESTIGATING"}, headers=headers)
    client.patch(
        f"/cases/{case_id}",
        json={"status": "ASSIGNED", "owner_team": "Station Support"},
        headers=headers,
    )
    client.patch(
        f"/cases/{case_id}", json={"status": "RESOLVED", "note": "reseated"}, headers=headers
    )

    assert handle(alert(message_id="run-1-0099")) == "reopened"
    [case] = all_cases(client)
    assert (case["status"], case["owner_team"]) == ("OPEN", None)
    reopened = case["actions"][-1]
    assert (reopened["type"], reopened["from_status"], reopened["to_status"]) == (
        "REOPENED",
        "RESOLVED",
        "OPEN",
    )
    assert "was owned by Station Support" in reopened["note"]


def test_other_code_on_the_same_run_is_another_case(client, handle):
    handle(alert())
    handle(alert(message_id="x", code="UPLOAD_NO_PROGRESS", stage="UPLOAD"))
    assert len(all_cases(client)) == 2


# --- receive → handle → delete -------------------------------------------------


def test_message_is_deleted_after_it_is_saved(client, batch):
    receiver = FakeReceiver(json.dumps(alert()))
    assert batch(receiver) == 1
    assert receiver.messages == {}
    assert len(all_cases(client)) == 1


def test_bad_message_stays_in_the_queue_and_others_go_on(client, batch):
    receiver = FakeReceiver("not json", json.dumps({"type": "ALERT"}), json.dumps(alert()))
    assert batch(receiver) == 1
    assert sorted(receiver.messages) == ["rh-0", "rh-1"]  # left for retry → DLQ
    assert len(all_cases(client)) == 1


def test_failed_delete_means_a_duplicate_later_not_a_second_case(client, batch):
    receiver = FakeReceiver(json.dumps(alert()))
    receiver.delete_fails = True
    assert batch(receiver) == 0  # saved, but still in the queue

    receiver.delete_fails = False
    assert batch(receiver) == 1  # comes back, seen as duplicate, deleted
    [case] = all_cases(client)
    assert [a["type"] for a in case["actions"]] == ["OPENED"]


# --- the real SQS client, without network --------------------------------------


def test_sqs_receiver_long_polls_and_deletes():
    client = boto3.client("sqs", region_name="eu-west-1")
    url = "https://sqs.eu-west-1.amazonaws.com/123456789012/alerts"
    with Stubber(client) as stub:
        stub.add_response(
            "receive_message",
            {"Messages": [{"ReceiptHandle": "rh-1", "Body": "{}"}]},
            {"QueueUrl": url, "MaxNumberOfMessages": 10, "WaitTimeSeconds": 10},
        )
        stub.add_response("delete_message", {}, {"QueueUrl": url, "ReceiptHandle": "rh-1"})
        receiver = SqsReceiver(url, "eu-west-1", 10, client=client)
        [message] = receiver.receive()
        receiver.delete(message.receipt_handle)
        stub.assert_no_pending_responses()


# --- the background loop -------------------------------------------------------


def test_background_loop_turns_messages_into_cases(tmp_path, clock, telemetry):
    settings = Settings(db_path=str(tmp_path / "c.db"))
    receiver = FakeReceiver(json.dumps(alert()))
    app = create_app(settings, clock=clock, telemetry=telemetry.client(), receiver=receiver)
    with TestClient(app):
        deadline = time.monotonic() + 3
        while receiver.messages and time.monotonic() < deadline:
            time.sleep(0.05)
        assert receiver.messages == {}
