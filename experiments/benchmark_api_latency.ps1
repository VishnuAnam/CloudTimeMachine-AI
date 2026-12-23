[CmdletBinding()]
param(
    [ValidateRange(1, 1000)]
    [int]$RequestCount = 100,

    [ValidateRange(0, 50)]
    [int]$WarmupCount = 10,

    [ValidateRange(1, 30)]
    [int]$TimeoutSeconds = 5
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$baseUrl = "http://127.0.0.1:8100"
$endpoints = @(
    @{ name = "api_health"; path = "/health" },
    @{ name = "database_health"; path = "/db-health" }
)

function Invoke-TimedRequest {
    param([string]$Uri)

    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        Invoke-RestMethod -Uri $Uri -TimeoutSec $TimeoutSeconds | Out-Null
        $watch.Stop()
        return [pscustomobject]@{
            success = $true
            latency_ms = [math]::Round($watch.Elapsed.TotalMilliseconds, 2)
            error = $null
        }
    }
    catch {
        $watch.Stop()
        return [pscustomobject]@{
            success = $false
            latency_ms = [math]::Round($watch.Elapsed.TotalMilliseconds, 2)
            error = $_.Exception.Message
        }
    }
}

$results = [System.Collections.Generic.List[object]]::new()

foreach ($endpoint in $endpoints) {
    $uri = "$baseUrl$($endpoint.path)"

    $preflight = Invoke-TimedRequest -Uri $uri
    if (-not $preflight.success) {
        throw "Preflight failed for $($endpoint.path): $($preflight.error)"
    }

    for ($i = 0; $i -lt $WarmupCount; $i++) {
        $warmup = Invoke-TimedRequest -Uri $uri
        if (-not $warmup.success) {
            throw "Warm-up failed for $($endpoint.path): $($warmup.error)"
        }
    }

    $latencies = [System.Collections.Generic.List[double]]::new()
    $errors = [System.Collections.Generic.List[string]]::new()

    for ($i = 0; $i -lt $RequestCount; $i++) {
        $sample = Invoke-TimedRequest -Uri $uri
        if ($sample.success) {
            $latencies.Add([double]$sample.latency_ms)
        }
        else {
            $errors.Add($sample.error)
        }
    }

    $sorted = @($latencies.ToArray() | Sort-Object)
    $median = $null
    $p95 = $null
    $minimum = $null
    $maximum = $null

    if ($sorted.Count -gt 0) {
        $middle = [int][math]::Floor($sorted.Count / 2)
        if ($sorted.Count % 2 -eq 0) {
            $median = [math]::Round(($sorted[$middle - 1] + $sorted[$middle]) / 2, 2)
        }
        else {
            $median = [math]::Round($sorted[$middle], 2)
        }

        $p95Index = [int][math]::Ceiling(0.95 * $sorted.Count) - 1
        $minimum = [math]::Round($sorted[0], 2)
        $maximum = [math]::Round($sorted[-1], 2)
        $p95 = [math]::Round($sorted[$p95Index], 2)
    }

    $results.Add([pscustomobject]@{
        endpoint = $endpoint.path
        requested_count = $RequestCount
        successful_count = $latencies.Count
        failed_count = $errors.Count
        minimum_ms = $minimum
        median_ms = $median
        p95_ms = $p95
        maximum_ms = $maximum
        first_errors = @($errors | Select-Object -First 5)
    })
}

$timestamp = [DateTimeOffset]::UtcNow.ToString("yyyyMMddTHHmmssZ")
$resultsDirectory = Join-Path $projectRoot "artifacts\benchmarks"
New-Item -ItemType Directory -Path $resultsDirectory -Force | Out-Null
$reportPath = Join-Path $resultsDirectory "api-latency-$timestamp.json"

$report = [pscustomobject]@{
    benchmark_id = [guid]::NewGuid().ToString()
    benchmark_type = "sequential_read_only_api_latency"
    measured_at_utc = [DateTimeOffset]::UtcNow.ToString("o")
    base_url = $baseUrl
    warmup_count_per_endpoint = $WarmupCount
    request_count_per_endpoint = $RequestCount
    measurement_note = "Sequential local client timings include HTTP request and response overhead. This benchmark does not measure concurrent throughput."
    endpoints = $results.ToArray()
}

$report | ConvertTo-Json -Depth 6 | Set-Content -Path $reportPath -Encoding utf8
$results | Format-Table endpoint, successful_count, failed_count, minimum_ms, median_ms, p95_ms, maximum_ms -AutoSize
Write-Host "Local report: $reportPath"
