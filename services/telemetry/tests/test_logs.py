import pytest

RUN = {"run_id": "run-1", "station_id": "S2", "disk_id": "D-1042"}


@pytest.fixture(autouse=True)
def run(client):
    client.post("/runs", json=RUN)


def line(n: int, text: str = "chunk ok", level: str = "DEBUG", comp: str = "upload") -> str:
    return f"2026-12-12T08:{n // 60 % 60:02d}:{n % 60:02d}.000Z {level} [{comp}] {text} n={n}"


def lines(first: int, last: int, **kw) -> list[str]:
    return [line(n, **kw) for n in range(first, last + 1)]


def send(client, first: int, batch: list[str], stage: str = "UPLOAD"):
    return client.post(
        "/runs/run-1/logs", json={"stage": stage, "first_line": first, "lines": batch}
    )


def read(client, stage="UPLOAD", **params):
    return client.get("/runs/run-1/logs", params={"stage": stage} | params)


# --- ingestion -----------------------------------------------------------------


def test_store_and_read_a_batch(client):
    response = send(client, 1, lines(1, 3))
    assert response.status_code == 201
    assert response.json() == {
        "stage": "UPLOAD",
        "first_line": 1,
        "received": 3,
        "stored": 3,
        "duplicate": False,
        "total_lines": 3,
    }
    page = read(client).json()
    assert [entry["line_no"] for entry in page["lines"]] == [1, 2, 3]
    first = page["lines"][0]
    assert first["text"] == line(1)
    assert (first["level"], first["component"], first["ts"]) == (
        "DEBUG",
        "upload",
        "2026-12-12T08:00:01.000Z",
    )


def test_retried_batch_stores_nothing(client, sql):
    send(client, 1, lines(1, 3))
    response = send(client, 1, lines(1, 3))
    assert response.status_code == 200
    assert response.json()["duplicate"] is True
    assert len(sql("SELECT * FROM log_lines")) == 3


def test_overlapping_batch_adds_only_new_lines(client):
    send(client, 1, lines(1, 3))
    response = send(client, 2, lines(2, 5))  # 2-3 already stored, 4-5 are new
    assert response.json()["stored"] == 2
    assert response.json()["total_lines"] == 5


def test_same_line_number_with_other_text_is_a_conflict(client, sql):
    send(client, 1, lines(1, 3))
    changed = lines(3, 5)
    changed[0] = line(3, text="something else")
    response = send(client, 3, changed)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "LOG_CONFLICT"
    assert len(sql("SELECT * FROM log_lines")) == 3  # lines 4-5 were not stored either


def test_gap_in_numbering_is_rejected(client):
    send(client, 1, lines(1, 3))
    response = send(client, 10, lines(10, 12))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "LOG_GAP"


def test_one_bad_line_rejects_the_whole_batch(client, sql):
    batch = lines(1, 3)
    batch[1] = "not a log line"
    response = send(client, 1, batch)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "INVALID_LOG_LINE"
    assert "line 2" in error["message"]
    assert sql("SELECT * FROM log_lines") == []


def test_stages_are_numbered_separately(client):
    send(client, 1, lines(1, 3))
    response = send(client, 1, lines(1, 2, comp="pipeline"), stage="PIPELINE")
    assert response.json()["total_lines"] == 2


def test_batch_size_limit(client):
    assert send(client, 1, lines(1, 1001)).status_code == 422
    assert send(client, 1, []).status_code == 422


def test_logs_of_unknown_run_is_404(client):
    response = client.post(
        "/runs/nope/logs", json={"stage": "UPLOAD", "first_line": 1, "lines": [line(1)]}
    )
    assert response.status_code == 404


# --- reading -------------------------------------------------------------------


def test_full_size_log_in_batches_and_a_range_from_the_middle(client):
    for first in (1, 1001, 2001):
        assert send(client, first, lines(first, first + 999)).status_code == 201
    page = read(client, **{"from": 1500, "to": 1510}).json()
    assert page["total_lines"] == 3000
    assert [entry["line_no"] for entry in page["lines"]] == list(range(1500, 1511))
    assert page["lines"][0]["text"] == line(1500)


def test_range_past_the_end_returns_what_exists(client):
    send(client, 1, lines(1, 5))
    page = read(client, **{"from": 4, "to": 100}).json()
    assert [entry["line_no"] for entry in page["lines"]] == [4, 5]
    assert page["to_line"] == 5


def test_default_range_is_500_lines(client):
    send(client, 1, lines(1, 600))
    assert len(read(client).json()["lines"]) == 500


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"from": 10, "to": 5}, "INVALID_RANGE"),
        ({"from": 1, "to": 2001}, "RANGE_TOO_LARGE"),
        ({"from": 0}, "VALIDATION_ERROR"),
    ],
)
def test_invalid_ranges(client, params, code):
    response = read(client, **params)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == code


def test_stage_is_required(client):
    assert client.get("/runs/run-1/logs").status_code == 422


# --- search ----------------------------------------------------------------------


def noisy_log(client) -> None:
    """100 DEBUG lines with a WARN at 20, an ERROR at 50 and a WARN at 80."""
    batch = lines(1, 100)
    batch[19] = line(20, "connection reset by peer chunk=18/90", level="WARN", comp="upload")
    batch[49] = line(50, "Checksum MISMATCH expected=ab12", level="ERROR", comp="upload")
    batch[79] = line(80, "retry 3/5 after timeout", level="WARN", comp="upload")
    send(client, 1, batch)


def numbers(response) -> list[int]:
    assert response.status_code == 200, response.text
    return [entry["line_no"] for entry in response.json()["lines"]]


def test_filter_by_level_keeps_the_original_line_numbers(client):
    noisy_log(client)
    response = read(client, level="WARN,ERROR")
    assert numbers(response) == [20, 50, 80]
    page = response.json()
    assert (page["matched_total"], page["matched_before"], page["next_from"]) == (3, 0, None)
    assert page["total_lines"] == 100
    assert numbers(read(client, level="error")) == [50]


def test_text_search_ignores_case(client):
    noisy_log(client)
    assert numbers(read(client, q="checksum mismatch")) == [50]
    assert numbers(read(client, q="RESET BY")) == [20]
    assert numbers(read(client, q="no such words")) == []


def test_level_and_text_together(client):
    noisy_log(client)
    # "chunk" is in every noise line ("chunk ok") and in the WARN at 20 ("chunk=18/90").
    assert numbers(read(client, q="chunk")) == [n for n in range(1, 101) if n not in (50, 80)]
    assert numbers(read(client, q="chunk", level="WARN")) == [20]


def test_percent_and_underscore_are_plain_text(client):
    send(
        client,
        1,
        [line(1, "disk 100% full"), line(2, "disk 100 full"), line(3, "a_b"), line(4, "axb")],
    )
    assert numbers(read(client, q="100%")) == [1]
    assert numbers(read(client, q="a_b")) == [3]
    assert numbers(read(client, q="\\")) == []


def test_search_pages_through_the_matches(client):
    noisy_log(client)
    first = read(client, level="WARN,ERROR", limit=2)
    assert numbers(first) == [20, 50]
    assert first.json()["next_from"] == 51
    second = read(client, level="WARN,ERROR", limit=2, **{"from": 51})
    assert numbers(second) == [80]
    page = second.json()
    assert (page["matched_total"], page["matched_before"], page["next_from"]) == (3, 2, None)


def test_search_respects_to(client):
    noisy_log(client)
    assert numbers(read(client, level="WARN", **{"from": 10, "to": 79})) == [20]


def test_plain_reading_has_no_search_fields(client):
    noisy_log(client)
    page = read(client, **{"from": 1, "to": 3}).json()
    assert page["matched_total"] is None and page["next_from"] is None


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"level": "FATAL"}, "INVALID_LEVEL"),
        ({"level": "WARN,LOUD"}, "INVALID_LEVEL"),
        ({"level": ","}, "INVALID_LEVEL"),
        ({"q": ""}, "VALIDATION_ERROR"),
        ({"q": "x" * 201}, "VALIDATION_ERROR"),
        ({"q": "x", "limit": 0}, "VALIDATION_ERROR"),
        ({"q": "x", "limit": 2001}, "VALIDATION_ERROR"),
        ({"q": "x", "from": 10, "to": 5}, "INVALID_RANGE"),
    ],
)
def test_invalid_searches(client, params, code):
    noisy_log(client)
    response = read(client, **params)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == code


def test_search_of_unknown_run_is_404(client):
    response = client.get("/runs/nope/logs", params={"stage": "UPLOAD", "q": "x"})
    assert response.status_code == 404


# --- context -------------------------------------------------------------------


def test_context_has_run_events_and_log_counts(client):
    for seq, status in [(2, "IN_PROGRESS"), (1, "STARTED")]:  # sent out of order
        client.post(
            "/runs/run-1/events",
            json={
                "event_id": f"e-{seq}",
                "run_id": "run-1",
                "station_id": "S2",
                "seq": seq,
                "stage": "UPLOAD",
                "status": status,
                "progress": {"bytes_done": seq * 10, "bytes_total": 100},
                "ts": "2026-12-12T08:00:00Z",
            },
        )
    send(client, 1, lines(1, 4))

    context = client.get("/runs/run-1/context").json()
    assert context["run"]["run_id"] == "run-1"
    assert [e["seq"] for e in context["events"]] == [1, 2]  # ordered by seq
    assert context["logs"]["UPLOAD"] == {"total_lines": 4, "last_ts": "2026-12-12T08:00:04.000Z"}
    assert context["logs"]["PIPELINE"] == {"total_lines": 0, "last_ts": None}


def test_context_of_unknown_run_is_404(client):
    assert client.get("/runs/nope/context").status_code == 404
