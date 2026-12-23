# CloudTimeMachine AI

**Does a FastAPI service recover sooner after a pause or a full restart?** CloudTimeMachine AI is a local Docker Compose lab for comparing the two. It records health changes in PostgreSQL, exposes metrics to Prometheus, and saves replay reports that a local Ollama model can explain.

[Preview](#preview-the-dashboard) · [Run the lab](#run-the-lab) · [Replay an outage](#replay-an-outage) · [Results](#recovery-results) · [Local AI](#explain-the-evidence-with-ollama) · [CI runs](https://github.com/VishnuAnam/CloudTimeMachine-AI/actions/workflows/ci.yml)

![Recovery dashboard showing a 12-second planned outage and a 2,013.88 ms gap between the two medians](docs/images/dashboard-overview.webp)

## Preview the dashboard

With Python installed, run these commands in PowerShell. If you already have a checkout, run just the last command from the repository root.

```powershell
git clone https://github.com/VishnuAnam/CloudTimeMachine-AI.git
Set-Location .\CloudTimeMachine-AI
python -m http.server 8502 --bind 127.0.0.1 --directory .\frontend
```

Open [127.0.0.1:8502](http://127.0.0.1:8502/). The dashboard reads [the six recorded runs](frontend/comparison.json) directly, so you can explore it with Docker and Ollama stopped. Press **Ctrl+C** to stop the server.

## Recovery results

The API recovered in **all six local runs**. The stop/start median was **2,013.88 ms higher** than the pause/unpause median, a **14.51%** increase relative to pause/unpause.

| Method | API recovered | Median elapsed time | Database verification |
| --- | ---: | ---: | --- |
| Pause → unpause | 3/3 | 13,881.44 ms | Healthy after each run |
| Stop → wait → start | 3/3 | 15,895.32 ms | Preflight passed before each run. Healthy after the series. |

Both timers ran from the first Docker command to the first successful API health check after resuming or starting the container. That includes the planned **12-second wait**, command overhead, startup time and the health probe. A pause preserves the running process. A restart launches it again. Three runs per method on one machine only tell us how these two scenarios behaved locally.

![Three pause and unpause runs. The API recovered in 13,984.83 ms, 13,881.44 ms and 13,678.97 ms.](docs/images/pause-runs.webp)

<details>
<summary>See the PowerShell result for the second stop/start run</summary>

The stop/start measurements came from a separate manual experiment. This run took 15,312.38 ms. The repository automates the pause/unpause experiment.

![PowerShell output for Compose stop, wait and start. APIRecovered is True and RecoveryMs is 15312.38.](docs/images/stop-start-result.webp)

</details>

## How it works

```mermaid
flowchart TD
    Collector["Health collector"] -->|Health checks and events| API["FastAPI"]
    Sampler["PowerShell sampler"] -->|CPU and memory| API
    Prom["Prometheus"] -->|Scrapes metrics| API
    API -->|Stores and reads events| DB[("PostgreSQL")]
    Replay["Replay script"] -->|Pause and resume| API
    Replay --> Report["Replay JSON"]
    Report --> Analysis["Python analyzers"]
    Sample["Comparison JSON"] --> Analysis
    Sample --> Dashboard["Browser dashboard"]
    Analysis -->|Explain results| Ollama["Local Ollama"]
```

The [collector](monitoring/event_collector.py) waits 10 seconds between checks by default. It checks the database only when the API responds. During an outage it queues events in memory and retries delivery. As a result, the database can record an event after the API has already recovered. Use the replay timestamps to measure elapsed time.

## Run the lab

The development setup uses Windows, PowerShell, and Docker Desktop with Linux containers. The [Compose file](compose.yaml) defines four services in the `cloudtimemachine` project. Run the following commands from the repository root.

### 1. Configure PostgreSQL

For a new installation, create a file named `.env` in the project root. Replace the password placeholder with a private local value. Keep an existing `.env` if you already have a database volume.

```dotenv
POSTGRES_DB=ctm_db
POSTGRES_USER=ctm_user
POSTGRES_PASSWORD=replace-with-a-private-local-password
```

Git ignores `.env`. PostgreSQL applies [the event schema](infrastructure/schema.sql) when it initializes an empty data volume.

### 2. Start and verify the services

```powershell
docker compose -p cloudtimemachine -f compose.yaml up -d --build --wait
docker compose -p cloudtimemachine -f compose.yaml ps
Invoke-RestMethod "http://127.0.0.1:8100/health"
Invoke-RestMethod "http://127.0.0.1:8100/db-health"
```

Both endpoints should return `healthy`. The second one runs `SELECT 1` against PostgreSQL. Open the [interactive API docs](http://127.0.0.1:8100/docs) or [Prometheus](http://127.0.0.1:9091/) to explore the running stack.

### 3. Sample container resources

Run the [sampler](monitoring/resource_sampler.ps1) in a separate PowerShell terminal. Press **Ctrl+C** to stop sampling.

```powershell
.\monitoring\resource_sampler.ps1
```

The sampler reads only this project's containers. It waits 15 seconds between cycles and records an alert when CPU or memory reaches 80% of its limit. The alert clears when both drop below 70%. Prometheus scrapes the API every 15 seconds and retains seven days of samples.

| PromQL expression | What it shows |
| --- | --- |
| `ctm_container_cpu_usage_percent` | CPU as a percentage of each service's configured limit |
| `100 * ctm_container_memory_usage_ratio` | Memory as a percentage of the container limit |
| `time() - ctm_container_resource_sample_timestamp_seconds` | Age of the last resource sample in seconds |

## Replay an outage

> [!WARNING]
> This experiment temporarily interrupts the local API. Use the local lab only and leave the PowerShell session open until the script finishes.

```powershell
.\experiments\replay_api_pause.ps1
```

The [replay script](experiments/replay_api_pause.ps1) verifies the Compose project, the API container and both health checks. It requests a **12-second pause** by default (configurable from 12 to 20 seconds), runs `unpause` in a `finally` block, then checks API recovery and database connectivity. It waits another 12 seconds for the collector to send queued events. That last wait is outside the recovery measurement.

Read recent events and the newest local report after the run.

```powershell
$events = Invoke-RestMethod "http://127.0.0.1:8100/events?service_name=api&limit=10"
$events | Format-Table id,event_type,created_at -AutoSize

$report = Get-ChildItem .\artifacts\replays\api-pause-*.json |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1
Get-Content -LiteralPath $report.FullName -Raw
```

Each report includes a replay ID, UTC timestamps, elapsed milliseconds, database health, outcome and observed transitions. New reports stay under `artifacts/replays/`. The dashboard continues to display the comparison saved in `frontend/comparison.json`.

If the terminal closes mid-replay, check the API state. If it is still paused, run `docker compose -p cloudtimemachine -f compose.yaml unpause api` and repeat the health checks.

## Explain the evidence with Ollama

This optional step uses Python 3.10 and a local Ollama server. Python computes the comparison statistics before asking `llama3.2:3b` to explain them. If the model is already installed, skip the download.

```powershell
ollama pull llama3.2:3b
python .\ai_engine\analyze_comparison.py .\frontend\comparison.json
```

To explain a single replay, run the following in the same PowerShell session where you set `$report`.

```powershell
python .\ai_engine\analyze_replay.py $report.FullName
```

Both [analyzers](ai_engine/) default to `http://127.0.0.1:11434/api/generate`. Check model statements against the JSON, especially claims about causes or which database checks ran.

## Measure endpoint latency

With the API healthy, run the [read-only benchmark](experiments/benchmark_api_latency.ps1).

```powershell
.\experiments\benchmark_api_latency.ps1
```

After 10 warm-up requests per endpoint, the script times 100 sequential requests to each endpoint. The recorded run had zero failures.

| Endpoint | Median | p95 |
| --- | ---: | ---: |
| `GET /health` | 8.25 ms | 10.54 ms |
| `GET /db-health` | 17.98 ms | 31.26 ms |

These are local client timings for individual requests. See [benchmark results](docs/benchmark-results.md) for the full range and measurement limits. New reports go to `artifacts/benchmarks/`.

## API reference

| Route | Purpose |
| --- | --- |
| `GET /` | Service information |
| `GET /health` · `GET /db-health` | Check the API process and database connection separately |
| `GET /events` | List events newest first. Filter by `service_name`, `event_type` or `severity` and paginate with `limit` and `offset`. |
| `POST /events` | Record an infrastructure event in PostgreSQL |
| `POST /resource-metrics` | Update CPU and memory gauges for a service |
| `GET /metrics/` | Read Prometheus metrics |

## Tests and shutdown

For a new development checkout, create a virtual environment and install the [test dependencies](requirements-dev.txt). The [CI workflow](.github/workflows/ci.yml) runs pytest on pushes and pull requests targeting `main`.

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

Stop any host-side sampler or dashboard with **Ctrl+C**. Stop this project's containers while preserving the PostgreSQL and Prometheus volumes.

```powershell
docker compose -p cloudtimemachine -f compose.yaml stop
```
