

import os
from datetime import datetime, timezone

import psycopg
from fastapi import FastAPI, HTTPException

app = FastAPI(
    title="CloudTimeMachine AI",
    description="Infrastructure replay and recovery simulation platform",
    version="0.1.0"
)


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
