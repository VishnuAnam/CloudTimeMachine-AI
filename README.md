# CloudTimeMachine AI

A local prototype for observing a small containerized service, recording infrastructure events and resource metrics, replaying a bounded API outage, and comparing recovery measurements with local AI assistance.

## Current scope

The project runs locally with Docker Compose. It includes a FastAPI service, PostgreSQL event storage, Prometheus metrics collection, and a health event collector. PowerShell tools sample container resources, replay a bounded API pause, and measure read-only API latency. Optional analysis uses a local Ollama model.

## Architecture

```mermaid
flowchart TB
  Sampler["PowerShell resource sampler"] -->|resource metrics and events| API["FastAPI"]
  Collector["Health event collector"] -->|health checks and events| API
  API --> DB["PostgreSQL"]
  Prom["Prometheus"] -->|scrapes /metrics| API
  Replay["Bounded API replay"] -->|pauses API and records outcome| API
  Replay --> Reports["Local JSON reports"]
  Benchmark["API latency benchmark"] --> API
  Benchmark --> Reports
  Reports --> Ollama["Local Ollama analysis"]
```

## Requirements

- Windows with Docker Desktop using the Linux engine
- Docker Compose
- Python 3.10 and the project virtual environment for the PowerShell and AI tools
- Ollama and `llama3.2:3b` for local AI analysis

## Local configuration

Create a root `.env` file with the database settings required by Compose:

```dotenv
POSTGRES_DB=ctm_db
POSTGRES_USER=ctm_user
POSTGRES_PASSWORD=replace-with-a-local-password
```

Keep `.env` private and out of Git. The database and Prometheus use named Docker volumes so their data survives container restarts.

## Start and check the stack

From the repository root:

```powershell
docker compose -p cloudtimemachine -f compose.yaml up -d --build
docker compose -p cloudtimemachine -f compose.yaml ps
Invoke-RestMethod "http://127.0.0.1:8100/health"
Invoke-RestMethod "http://127.0.0.1:8100/db-health"
```

Local endpoints:

- API and OpenAPI docs: `http://127.0.0.1:8100/docs`
- Prometheus: `http://127.0.0.1:9091`

Stop containers while preserving named volumes:

```powershell
docker compose -p cloudtimemachine -f compose.yaml stop
```

## API

- `GET /` — service information
- `GET /health` — API health
- `GET /db-health` — database connectivity
- `GET /events` — list recorded infrastructure events
- `POST /events` — record an event
- `POST /resource-metrics` — submit container CPU and memory metrics
- `GET /metrics` — Prometheus scrape endpoint

The schema in `infrastructure/schema.sql` is mounted into PostgreSQL’s initialization directory. PostgreSQL applies it when initializing a fresh data volume.

## Resource monitoring

```powershell
.\monitoring\resource_sampler.ps1
```

It samples only containers in the `cloudtimemachine` Compose project, posts measurements to the API, and records threshold transitions. Defaults are a 15-second sample interval and 80% CPU and memory thresholds. Prometheus scrapes the API every 15 seconds and retains data for seven days.

## Bounded failure replay

With the stack healthy:

```powershell
.\experiments\replay_api_pause.ps1
```

The script pauses only the API for a bounded interval, unpauses it in a `finally` block, checks recovery and database health, and saves a JSON report under `artifacts\replays`.

## API latency benchmark

```powershell
.\experiments\benchmark_api_latency.ps1
```

By default, it performs 10 warm-up and 100 measured sequential requests to `/health` and `/db-health`. It reports minimum, median, p95 and maximum latency, plus success and failure counts. Its JSON report is saved under `artifacts\benchmarks`. This measures local sequential latency, not concurrent throughput.

## Local AI analysis

Ensure Ollama is running and the model is available:

```powershell
ollama list
```

Analyze a replay report:

```powershell
python .\ai_engine\analyze_replay.py .\artifacts\replays\api-pause-<replay-id>.json
```

Analyze the recovery comparison:

```powershell
python .\ai_engine\analyze_comparison.py .\artifacts\replays\api-recovery-comparison-2026-12-20.json
```

Both tools use local Ollama by default and need no paid AI API.

## Dashboard

The dashboard reads `frontend\comparison.json`. From the repository root:

```powershell
python -m http.server 8502 --bind 127.0.0.1 --directory .\frontend
```

Open `http://127.0.0.1:8502/`. Stop the server with Ctrl+C.

## Tests and CI

```powershell
python -m pytest -q
```

GitHub Actions runs this command on pushes and pull requests targeting `main`, using Python 3.10 and `requirements-dev.txt`.

## Measurement notes

The API recovery comparison and endpoint latency benchmark are separate experiments. Results are local observations, not guarantees for other machines or workloads. See [benchmark results](docs/benchmark-results.md) for measurements and limits.
