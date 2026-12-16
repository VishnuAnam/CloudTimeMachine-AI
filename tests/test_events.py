from datetime import datetime, timezone

import pytest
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


@pytest.mark.parametrize(
    ("filters", "expected_params", "expected_clause"),
    [
        ({"service_name": "api"}, ("api", 50, 0), "service_name = %s"),
        (
            {"event_type": "high_cpu_usage"},
            ("high_cpu_usage", 50, 0),
            "event_type = %s",
        ),
        ({"severity": "warning"}, ("warning", 50, 0), "severity = %s"),
    ],
)
def test_list_events_applies_individual_filters(
    monkeypatch, filters, expected_params, expected_clause
):
    fake_connection = FakeConnection()
    monkeypatch.setattr(
        main,
        "get_database_connection",
        lambda: fake_connection,
    )

    response = client.get("/events", params=filters)

    assert response.status_code == 200
    assert fake_connection.fake_cursor.params == expected_params
    assert expected_clause in fake_connection.fake_cursor.query


def test_list_events_applies_combined_filters_and_pagination(monkeypatch):
    fake_connection = FakeConnection()
    monkeypatch.setattr(
        main,
        "get_database_connection",
        lambda: fake_connection,
    )

    response = client.get(
        "/events",
        params={
            "service_name": "api",
            "event_type": "high_cpu_usage",
            "severity": "warning",
            "limit": 10,
            "offset": 5,
        },
    )

    assert response.status_code == 200
    assert fake_connection.fake_cursor.params == (
        "api",
        "high_cpu_usage",
        "warning",
        10,
        5,
    )
    assert "service_name = %s" in fake_connection.fake_cursor.query
    assert "event_type = %s" in fake_connection.fake_cursor.query
    assert "severity = %s" in fake_connection.fake_cursor.query


@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"limit": 101}, {"offset": -1}],
)
def test_list_events_rejects_invalid_pagination(params):
    response = client.get("/events", params=params)

    assert response.status_code == 422


def test_metrics_endpoint_exposes_prometheus_metrics():
    response = client.get("/metrics")

    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]
    assert "python_info" in response.text


def test_metrics_record_request_count_and_duration():
    client.get("/health")
    response = client.get("/metrics")

    assert response.status_code == 200
    assert (
        'ctm_http_requests_total{method="GET",route="/health",status_code="200"}'
        in response.text
    )
    assert (
        'ctm_http_request_duration_seconds_count{method="GET",route="/health"}'
        in response.text
    )


@pytest.mark.parametrize(
    ("healthy", "expected_status", "expected_metric"),
    [
        (True, 200, "ctm_database_up 1.0"),
        (False, 503, "ctm_database_up 0.0"),
    ],
)
def test_database_health_metric_tracks_health(
    monkeypatch, healthy, expected_status, expected_metric
):
    monkeypatch.setenv("POSTGRES_HOST", "database")
    monkeypatch.setenv("POSTGRES_PORT", "5432")
    monkeypatch.setenv("POSTGRES_DB", "test_db")
    monkeypatch.setenv("POSTGRES_USER", "test_user")
    monkeypatch.setenv("POSTGRES_PASSWORD", "test_password")

    if healthy:
        fake_connection = FakeConnection()
        fake_connection.fake_cursor.fetchone = lambda: (1,)
        monkeypatch.setattr(
            main.psycopg,
            "connect",
            lambda **kwargs: fake_connection,
        )
    else:

        def fail_connection(**kwargs):
            raise RuntimeError("Database unavailable")

        monkeypatch.setattr(main.psycopg, "connect", fail_connection)

    response = client.get("/db-health")
    metrics = client.get("/metrics")

    assert response.status_code == expected_status
    assert expected_metric in metrics.text


def test_event_counter_increments_when_event_is_saved(monkeypatch):
    def read_event_counter():
        metrics = client.get("/metrics").text
        line = next(
            line
            for line in metrics.splitlines()
            if line.startswith("ctm_infrastructure_events_created_total ")
        )
        return float(line.split()[-1])

    before = read_event_counter()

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
            "description": "Created by a metrics test.",
        },
    )

    after = read_event_counter()

    assert response.status_code == 201
    assert after == before + 1