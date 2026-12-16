from datetime import datetime, timezone

from fastapi.testclient import TestClient

from backend import main


class FakeCursor:
    def __init__(self):
        self.query = ""
        self.params = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query, params=None):
        self.query = query
        self.params = params

    def fetchone(self):
        return (101, datetime(2026, 12, 16, tzinfo=timezone.utc))

    def fetchall(self):
        return [
            (
                101,
                "api",
                "test_event",
                "info",
                "Created by an automated test.",
                datetime(2026, 12, 16, tzinfo=timezone.utc),
            )
        ]


class FakeConnection:
    def __init__(self):
        self.fake_cursor = FakeCursor()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def cursor(self):
        return self.fake_cursor


client = TestClient(main.app)


def test_create_event_returns_created_event(monkeypatch):
    fake_connection = FakeConnection()
    monkeypatch.setattr(
        main,
        "get_database_connection",
        lambda: fake_connection,
    )

    response = client.post(
        "/events",
        json={
            "service_name": "api",
            "event_type": "test_event",
            "severity": "info",
            "description": "Created by an automated test.",
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["id"] == 101
    assert body["service_name"] == "api"
    assert body["event_type"] == "test_event"
    assert body["severity"] == "info"


def test_list_events_returns_saved_events(monkeypatch):
    fake_connection = FakeConnection()
    monkeypatch.setattr(
        main,
        "get_database_connection",
        lambda: fake_connection,
    )

    response = client.get("/events")

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["id"] == 101
    assert body[0]["event_type"] == "test_event"


def test_create_event_rejects_empty_service_name():
    response = client.post(
        "/events",
        json={
            "service_name": "",
            "event_type": "test_event",
            "severity": "info",
            "description": "Invalid event.",
        },
    )

    assert response.status_code == 422