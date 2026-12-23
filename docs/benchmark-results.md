# Benchmark results

These are local observations from the CloudTimeMachine AI development machine, not service-level guarantees.

## API recovery strategy comparison

Three runs were recorded for each strategy with a planned 12-second API outage. Recovery duration includes that planned outage and local command, startup and health-probe timing.

| Strategy | Runs | Median recovery | Outcome |
| --- | ---: | ---: | --- |
| Pause / unpause | 3 | 13,881.44 ms | API recovered in 3/3 runs; database healthy after each run |
| Compose stop / wait / start | 3 | 15,895.32 ms | API recovered in 3/3 runs; database preflight passed each run and was healthy after the series |

In this sample, the stop/wait/start median was 2,013.88 ms higher than the pause/unpause median (14.51% relative to pause/unpause). Three runs do not establish that either strategy will always be faster.

The dashboard uses `frontend/comparison.json`. Source replay reports remain local under `artifacts/replays`.

## Read-only API latency benchmark

The benchmark performed 10 warm-up requests, followed by 100 sequential measured requests to each endpoint. All requests succeeded in this run.

| Endpoint | Success / failure | Minimum | Median | p95 | Maximum |
| --- | ---: | ---: | ---: | ---: | ---: |
| `/health` | 100 / 0 | 6.76 ms | 8.25 ms | 10.54 ms | 17.09 ms |
| `/db-health` | 100 / 0 | 13.99 ms | 17.98 ms | 31.26 ms | 46.79 ms |

The report was saved locally as `artifacts/benchmarks/api-latency-20261223T173134Z.json`. This is one sequential local run; it does not measure concurrent throughput or guarantee performance elsewhere.

## Reproducing the endpoint measurement

With Docker Desktop running and the Compose stack healthy:

```powershell
.\experiments\benchmark_api_latency.ps1
```

Optional parameters:

```powershell
.\experiments\benchmark_api_latency.ps1 -RequestCount 100 -WarmupCount 10 -TimeoutSeconds 5
```

Each invocation creates a timestamped JSON report under `artifacts/benchmarks`.
