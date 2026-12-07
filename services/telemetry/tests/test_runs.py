RUN = {"run_id": "run-1", "station_id": "S2", "disk_id": "D-1042"}


def create(client, **changes):
    return client.post("/runs", json=RUN | changes)


def test_create_run(client):
    response = create(client)
    assert response.status_code == 201
    run = response.json()
    assert run["run_id"] == "run-1"
    assert run["status"] == "IN_PROGRESS"
    assert run["stage"] is None
    assert run["last_seq"] == 0


def test_same_run_twice_is_idempotent(client):
    first = create(client).json()
    second = create(client)
    assert second.status_code == 200
    assert second.json() == first
    assert len(client.get("/runs").json()) == 1


def test_same_id_with_other_details_is_a_conflict(client):
    create(client)
    response = create(client, disk_id="D-9999")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "RUN_CONFLICT"


def test_unknown_station_is_rejected(client):
    response = create(client, station_id="S9")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "UNKNOWN_STATION"


def test_bad_input_is_rejected(client):
    assert create(client, run_id="has spaces").status_code == 422
    assert client.post("/runs", json={"run_id": "x"}).status_code == 422
    assert create(client, extra_field=1).status_code == 422


def test_get_run(client):
    create(client)
    assert client.get("/runs/run-1").json()["disk_id"] == "D-1042"


def test_missing_run_is_404(client):
    response = client.get("/runs/nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "RUN_NOT_FOUND"


def test_find_runs_by_disk(client):
    create(client)
    create(client, run_id="run-2")  # a retry of the same disk is a new run
    create(client, run_id="run-3", disk_id="D-2077")
    runs = client.get("/runs", params={"disk_id": "D-1042"}).json()
    assert {r["run_id"] for r in runs} == {"run-1", "run-2"}
    assert client.get("/runs", params={"disk_id": "D-0000"}).json() == []


def test_data_survives_a_restart(tmp_path):
    """The database is a file: a new app on the same file sees the old runs."""
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    settings = Settings(db_path=str(tmp_path / "t.db"), run_workers=False, station_token="t")
    auth = {"Authorization": "Bearer t"}
    with TestClient(create_app(settings), headers=auth) as c:
        create(c)
    with TestClient(create_app(settings), headers=auth) as c:
        assert c.get("/runs/run-1").status_code == 200
