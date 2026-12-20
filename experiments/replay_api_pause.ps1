[CmdletBinding()]
param(
    [ValidateRange(12, 20)]
    [int]$PauseSeconds = 12,

    [ValidateRange(20, 60)]
    [int]$RecoveryTimeoutSeconds = 30
)

$ErrorActionPreference = "Stop"
$ProjectName = "cloudtimemachine"
$ComposeFile = Join-Path (Split-Path -Parent $PSScriptRoot) "compose.yaml"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$ApiBaseUrl = "http://127.0.0.1:8100"
$ResultsDirectory = Join-Path $ProjectRoot "artifacts\replays"
$ReplayId = [guid]::NewGuid().ToString()
$PauseAttempted = $false
$FaultStartedAt = $null
$FaultReleasedAt = $null

function Send-CtmEvent {
    param([hashtable]$Event)

    $json = $Event | ConvertTo-Json -Compress
    Invoke-RestMethod -Uri "$ApiBaseUrl/events" -Method Post -ContentType "application/json" -Body $json -TimeoutSec 5
}

$apiContainerIds = @(& docker compose -p $ProjectName -f $ComposeFile ps -q api)
if ($LASTEXITCODE -ne 0) {
    throw "Could not inspect the CloudTimeMachine API container."
}
$apiContainerIds = @($apiContainerIds | ForEach-Object { $_.Trim() } | Where-Object { $_ })
if ($apiContainerIds.Count -ne 1) {
    throw "Expected exactly one running CloudTimeMachine API container; found $($apiContainerIds.Count)."
}
$apiContainerId = $apiContainerIds[0]

$projectLabel = & docker inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' $apiContainerId
if ($LASTEXITCODE -ne 0 -or $projectLabel.Trim() -ne $ProjectName) {
    throw "The selected API container does not belong to Compose project cloudtimemachine."
}
$serviceLabel = & docker inspect --format '{{ index .Config.Labels "com.docker.compose.service" }}' $apiContainerId
if ($LASTEXITCODE -ne 0 -or $serviceLabel.Trim() -ne "api") {
    throw "The selected container is not the CloudTimeMachine api service."
}
$containerState = & docker inspect --format '{{.State.Status}}' $apiContainerId
$containerPaused = & docker inspect --format '{{.State.Paused}}' $apiContainerId
if ($LASTEXITCODE -ne 0 -or $containerState.Trim() -ne "running" -or $containerPaused.Trim() -ne "false") {
    throw "The CloudTimeMachine API must be running and unpaused before the replay."
}

$apiHealth = Invoke-RestMethod -Uri "$ApiBaseUrl/health" -TimeoutSec 3
$dbHealth = Invoke-RestMethod -Uri "$ApiBaseUrl/db-health" -TimeoutSec 5
if ($apiHealth.status -ne "healthy" -or $dbHealth.status -ne "healthy") {
    throw "Preflight failed: API and database must both be healthy."
}

$startDescription = @{
    replay_id = $ReplayId
    scenario = "bounded_api_pause"
    requested_pause_seconds = $PauseSeconds
} | ConvertTo-Json -Compress
$null = Send-CtmEvent @{
    service_name = "api"
    event_type = "bounded_replay_started"
    severity = "info"
    description = $startDescription
}

try {
    $FaultStartedAt = [DateTimeOffset]::UtcNow
    $PauseAttempted = $true
    & docker compose -p $ProjectName -f $ComposeFile pause api
    if ($LASTEXITCODE -ne 0) {
        throw "Docker Compose could not pause only the CloudTimeMachine API."
    }

    Write-Host "Paused only the CloudTimeMachine API for $PauseSeconds seconds."
    Start-Sleep -Seconds $PauseSeconds
}
finally {
    if ($PauseAttempted) {
        & docker compose -p $ProjectName -f $ComposeFile unpause api
        if ($LASTEXITCODE -ne 0) {
            throw "API unpause failed. Run: docker compose -p cloudtimemachine -f compose.yaml unpause api"
        }
        $FaultReleasedAt = [DateTimeOffset]::UtcNow
    }
}

$deadline = [DateTimeOffset]::UtcNow.AddSeconds($RecoveryTimeoutSeconds)
$apiRecovered = $false
$RecoveredAt = $null
while ([DateTimeOffset]::UtcNow -lt $deadline) {
    try {
        $health = Invoke-RestMethod -Uri "$ApiBaseUrl/health" -TimeoutSec 2
        if ($health.status -eq "healthy") {
            $apiRecovered = $true
            $RecoveredAt = [DateTimeOffset]::UtcNow
            break
        }
    }
    catch {
        Start-Sleep -Milliseconds 500
    }
}

$databaseHealthyAfter = $false
if ($apiRecovered) {
    try {
        $databaseAfter = Invoke-RestMethod -Uri "$ApiBaseUrl/db-health" -TimeoutSec 5
        $databaseHealthyAfter = $databaseAfter.status -eq "healthy"
    }
    catch {
        $databaseHealthyAfter = $false
    }
}

# The existing collector polls every 10 seconds. This bounded wait lets it
# observe the API recovery and flush its queued transition events.
Start-Sleep -Seconds 12
$healthTransitions = @()
if ($apiRecovered) {
    $recentEvents = @(Invoke-RestMethod -Uri "$ApiBaseUrl/events?service_name=api&limit=50" -TimeoutSec 5)
    $healthTransitions = @(
        foreach ($event in $recentEvents) {
            if (
                $event.event_type -in @("health_check_unavailable", "health_check_recovered") -and
                [DateTimeOffset]::Parse($event.created_at).ToUniversalTime() -ge $FaultStartedAt
            ) {
                [pscustomobject]@{
                    event_id = $event.id
                    event_type = $event.event_type
                    created_at = $event.created_at
                }
            }
        }
    )
}

$recoveryDurationMs = $null
if ($apiRecovered) {
    $recoveryDurationMs = [math]::Round(($RecoveredAt - $FaultStartedAt).TotalMilliseconds, 2)
}
$outcome = if ($apiRecovered -and $databaseHealthyAfter) { "recovered" } else { "recovery_timeout_or_database_unhealthy" }
$result = [pscustomobject]@{
    replay_id = $ReplayId
    scenario = "bounded_api_pause"
    target_project = $ProjectName
    target_service = "api"
    requested_pause_seconds = $PauseSeconds
    fault_started_at_utc = $FaultStartedAt.ToString("o")
    fault_released_at_utc = $FaultReleasedAt.ToString("o")
    api_recovered_at_utc = if ($RecoveredAt) { $RecoveredAt.ToString("o") } else { $null }
    recovery_duration_ms = $recoveryDurationMs
    database_healthy_after = $databaseHealthyAfter
    outcome = $outcome
    health_transition_events = $healthTransitions
}

New-Item -ItemType Directory -Path $ResultsDirectory -Force | Out-Null
$resultPath = Join-Path $ResultsDirectory "api-pause-$ReplayId.json"
$result | ConvertTo-Json -Depth 6 | Set-Content -Path $resultPath -Encoding utf8

if ($apiRecovered) {
    $severity = if ($databaseHealthyAfter) { "info" } else { "warning" }
    $completionDescription = $result | ConvertTo-Json -Compress -Depth 6
    $null = Send-CtmEvent @{
        service_name = "api"
        event_type = "bounded_replay_completed"
        severity = $severity
        description = $completionDescription
    }
}

Write-Host "Replay ID: $ReplayId"
Write-Host "API recovered: $apiRecovered"
Write-Host "Database healthy after replay: $databaseHealthyAfter"
Write-Host "Recovery time (including the planned pause): $recoveryDurationMs ms"
Write-Host "Health transition events found: $($healthTransitions.Count)"
Write-Host "Local report: $resultPath"

if (-not $apiRecovered -or -not $databaseHealthyAfter) {
    throw "Replay did not finish healthy. The API was unpaused by the script; inspect Compose status and the saved report."
}
