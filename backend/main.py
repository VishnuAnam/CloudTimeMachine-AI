
from fastapi import FastAPI
from datetime import datetime, timezone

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
