from fastapi.testclient import TestClient
from pymongo.errors import PyMongoError

from backend.app.database.mongodb import is_local_mongodb_uri
from backend.app.main import app


def test_local_mongodb_uri_guard_rejects_remote_and_multi_host_uris() -> None:
    assert is_local_mongodb_uri("mongodb://localhost:27017")
    assert is_local_mongodb_uri("mongodb://127.0.0.1:27017")
    assert is_local_mongodb_uri("mongodb://[::1]:27017")
    assert not is_local_mongodb_uri("mongodb://db.example.com:27017")
    assert not is_local_mongodb_uri(
        "mongodb://127.0.0.1:27017,db.example.com:27017/?replicaSet=rs0"
    )
    assert not is_local_mongodb_uri("mongodb+srv://cluster.example.com")


def test_health_endpoint() -> None:
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_cpu_run_desk_is_served() -> None:
    with TestClient(app) as client:
        response = client.get("/ui/")

    assert response.status_code == 200
    assert "<title>CPU Run Desk</title>" in response.text
    assert "Add new test" in response.text


def test_database_health_endpoint_pings_mongodb(monkeypatch) -> None:
    ping_calls = []
    monkeypatch.setattr(
        "backend.app.main.ping_database",
        lambda: ping_calls.append(True),
    )

    with TestClient(app) as client:
        response = client.get("/health/db")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}
    assert ping_calls == [True]


def test_database_health_endpoint_reports_unavailable(monkeypatch) -> None:
    def fail_to_ping() -> None:
        raise PyMongoError("MongoDB is unavailable")

    monkeypatch.setattr("backend.app.main.ping_database", fail_to_ping)

    with TestClient(app) as client:
        response = client.get("/health/db")

    assert response.status_code == 503
    assert response.json() == {"detail": "MongoDB is unavailable"}
