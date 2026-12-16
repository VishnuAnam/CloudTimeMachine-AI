

import os
from datetime import datetime, timezone

import psycopg
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(
    title="CloudTimeMachine AI",
    description="Infrastructure replay and recovery simulation platform",
    version="0.1.0"
)

class InfrastructureEvent(BaseModel):
    service_name: str = Field(min_length=1, max_length=100)
    event_type: str = Field(min_length=1, max_length=100)
    severity: str = Field(min_length=1, max_length=20)
    description: str = Field(min_length=1)


@app.get("/")
def home():
    return {
        "project": "CloudTimeMachine AI",
        "message": "Infrastructure simulation API is running",
        "status": "healthy"
    }


@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": "cloudtimemachine-api",
        "timestamp": datetime.now(timezone.utc).isoformat()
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
            connect_timeout=5
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1;")
                result = cursor.fetchone()

        if result is None or result[0] != 1:
            raise RuntimeError("Database health query failed")

        return {
            "status": "healthy",
            "database": "connected",
            "timestamp": datetime.now(timezone.utc).isoformat()
        }

    except (psycopg.Error, OSError, KeyError, ValueError, RuntimeError):
        raise HTTPException(
            status_code=503,
            detail="Database connection unavailable"
        )
def get_database_connection():
    return psycopg.connect(
        host=os.environ["POSTGRES_HOST"],
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        connect_timeout=5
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
                        event.description
                    )
                )
                event_id, created_at = cursor.fetchone()

        return {
            "id": event_id,
            **event.model_dump(),
            "created_at": created_at
        }

    except (psycopg.Error, OSError, KeyError, ValueError):
        raise HTTPException(
            status_code=503,
            detail="Unable to save infrastructure event"
        )


@app.get("/events")
def list_events():
    try:
        with get_database_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, service_name, event_type,
                           severity, description, created_at
                    FROM infrastructure_events
                    ORDER BY created_at DESC, id DESC
                    LIMIT 100;
                    """
                )
                rows = cursor.fetchall()

        return [
            {
                "id": row[0],
                "service_name": row[1],
                "event_type": row[2],
                "severity": row[3],
                "description": row[4],
                "created_at": row[5]
            }
            for row in rows
        ]

    except (psycopg.Error, OSError, KeyError, ValueError):
        raise HTTPException(
            status_code=503,
            detail="Unable to retrieve infrastructure events"
        )
