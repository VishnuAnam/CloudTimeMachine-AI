import os
import time
from datetime import datetime, timezone

import psycopg
from fastapi import FastAPI, HTTPException, Query, Request
from prometheus_client import Counter, Gauge, Histogram, make_asgi_app
from pydantic import BaseModel, Field
from typing import Literal

app = FastAPI(
    title="CloudTimeMachine AI",
    description="Infrastructure replay and recovery simulation platform",
    version="0.1.0",
)

app.mount("/metrics", make_asgi_app())

HTTP_REQUESTS = Counter(
    "ctm_http_requests_total",
    "Total HTTP requests handled by the API.",
    ["method", "route", "status_code"],
)

HTTP_REQUEST_DURATION = Histogram(
    "ctm_http_request_duration_seconds",
    "HTTP request duration in seconds.",
    ["method", "route"],
)

DATABASE_UP = Gauge(
    "ctm_database_up",
    "Database health status: 1 means healthy, 0 means unhealthy.",
)

INFRA_EVENTS_CREATED = Counter(
    "ctm_infrastructure_events_created_total",
    "Total infrastructure events successfully stored.",
)

CONTAINER_CPU_USAGE = Gauge(
    "ctm_container_cpu_usage_percent",
    "Container CPU usage as a percentage of its Compose CPU limit.",
    ["service"],
)

CONTAINER_MEMORY_USAGE = Gauge(
    "ctm_container_memory_usage_bytes",
    "Container memory usage in bytes.",
    ["service"],
)

CONTAINER_MEMORY_LIMIT = Gauge(
    "ctm_container_memory_limit_bytes",
    "Container memory limit in bytes.",
    ["service"],
)

CONTAINER_MEMORY_RATIO = Gauge(
    "ctm_container_memory_usage_ratio",
    "Container memory usage divided by its memory limit.",
    ["service"],
)

CONTAINER_RESOURCE_SAMPLE_TIME = Gauge(
    "ctm_container_resource_sample_timestamp_seconds",
    "Unix timestamp of the latest container resource sample.",
    ["service"],
)


@app.middleware("http")
async def record_http_metrics(request: Request, call_next):
    start_time = time.perf_counter()
    status_code = "500"

    try:
        response = await call_next(request)
        status_code = str(response.status_code)
        return response
    finally:
        route = request.scope.get("route")
        route_path = getattr(route, "path", "unmatched")
        labels = (request.method, route_path)

        HTTP_REQUESTS.labels(*labels, status_code).inc()
        HTTP_REQUEST_DURATION.labels(*labels).observe(
            time.perf_counter() - start_time
        )


class InfrastructureEvent(BaseModel):
    service_name: str = Field(min_length=1, max_length=100)
    event_type: str = Field(min_length=1, max_length=100)
    severity: str = Field(min_length=1, max_length=20)
    description: str = Field(min_length=1)


class ResourceSample(BaseModel):
    service_name: Literal["api", "database", "event-collector", "prometheus"]
    cpu_percent: float = Field(ge=0)
    memory_usage_bytes: int = Field(ge=0)
    memory_limit_bytes: int = Field(gt=0)


@app.get("/")
def home():
    return {
        "project": "CloudTimeMachine AI",
        "message": "Infrastructure simulation API is running",
        "status": "healthy",
    }


@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": "cloudtimemachine-api",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/db-health")
def database_health_check():
    try:
        with psycopg.connect(
            host=os.environ["POSTGRES_HOST"],
            port=int(os.environ.get("POSTGRES_PORT", "5432")),
            dbname=os.environ["POSTGRES_DB"],
            user=os.environ["POSTGRES_USER"],
            password=os.environ["POSTGRES_PASSWORD"],
            connect_timeout=5,
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1;")
                result = cursor.fetchone()

        if result is None or result[0] != 1:
            raise RuntimeError("Database health query failed")

        DATABASE_UP.set(1)

        return {
            "status": "healthy",
            "database": "connected",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    except (psycopg.Error, OSError, KeyError, ValueError, RuntimeError):
        DATABASE_UP.set(0)
        raise HTTPException(
            status_code=503,
            detail="Database connection unavailable",
        )


def get_database_connection():
    return psycopg.connect(
        host=os.environ["POSTGRES_HOST"],
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        connect_timeout=5,
    )


@app.post("/events", status_code=201)
def create_event(event: InfrastructureEvent):
    try:
        with get_database_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO infrastructure_events
                    (service_name, event_type, severity, description)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id, created_at;
                    """,
                    (
                        event.service_name,
                        event.event_type,
                        event.severity,
                        event.description,
                    ),
                )
                event_id, created_at = cursor.fetchone()

        INFRA_EVENTS_CREATED.inc()

        return {
            "id": event_id,
            **event.model_dump(),
            "created_at": created_at,
        }

    except (psycopg.Error, OSError, KeyError, ValueError):
        raise HTTPException(
            status_code=503,
            detail="Unable to save infrastructure event",
        )


@app.post("/resource-metrics", status_code=202)
def record_resource_sample(sample: ResourceSample):
    service = sample.service_name
    memory_ratio = sample.memory_usage_bytes / sample.memory_limit_bytes

    CONTAINER_CPU_USAGE.labels(service).set(sample.cpu_percent)
    CONTAINER_MEMORY_USAGE.labels(service).set(sample.memory_usage_bytes)
    CONTAINER_MEMORY_LIMIT.labels(service).set(sample.memory_limit_bytes)
    CONTAINER_MEMORY_RATIO.labels(service).set(memory_ratio)
    CONTAINER_RESOURCE_SAMPLE_TIME.labels(service).set(time.time())

    return {
        "status": "accepted",
        "service_name": service,
        "memory_usage_ratio": memory_ratio,
    }


@app.get("/events")
def list_events(
    service_name: str | None = None,
    event_type: str | None = None,
    severity: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    try:
        filters = []
        params = []

        for column, value in (
            ("service_name", service_name),
            ("event_type", event_type),
            ("severity", severity),
        ):
            if value is not None:
                filters.append(f"{column} = %s")
                params.append(value)

        where_clause = (
            f"WHERE {' AND '.join(filters)}" if filters else ""
        )
        query = f"""
            SELECT id, service_name, event_type,
                   severity, description, created_at
            FROM infrastructure_events
            {where_clause}
            ORDER BY created_at DESC, id DESC
            LIMIT %s OFFSET %s;
        """
        params.extend((limit, offset))

        with get_database_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(query, tuple(params))
                rows = cursor.fetchall()

        return [
            {
                "id": row[0],
                "service_name": row[1],
                "event_type": row[2],
                "severity": row[3],
                "description": row[4],
                "created_at": row[5],
            }
            for row in rows
        ]

    except (psycopg.Error, OSError, KeyError, ValueError):
        raise HTTPException(
            status_code=503,
            detail="Unable to retrieve infrastructure events",
        )