[CmdletBinding()]
param(
    [ValidateRange(1, 3600)]
    [int]$SampleIntervalSeconds = 15,

    [ValidateRange(1, 100)]
    [double]$CpuThresholdPercent = 80,

    [ValidateRange(1, 100)]
    [double]$MemoryThresholdPercent = 80
)

$ErrorActionPreference = "Stop"
$culture = [System.Globalization.CultureInfo]::InvariantCulture
$projectRoot = Split-Path -Parent $PSScriptRoot
$composeFile = Join-Path $projectRoot "compose.yaml"
$apiBaseUrl = "http://127.0.0.1:8100"

# Keep these aligned with the CPU limits in compose.yaml.
$cpuLimitCores = @{
    "api" = 1.0
    "database" = 1.0
    "event-collector" = 0.25
    "prometheus" = 0.5
}
$alertState = @{}
$cpuClearThreshold = [math]::Max(0, $CpuThresholdPercent - 10)
$memoryClearThreshold = [math]::Max(0, $MemoryThresholdPercent - 10)

function ConvertTo-ByteValue {
    param([string]$Value)

    if ($Value -notmatch '^\s*(?<amount>\d+(?:\.\d+)?)\s*(?<unit>[A-Za-z]+)\s*$') {
        throw "Unrecognized Docker memory value: $Value"
    }

    $amount = [double]::Parse($Matches["amount"], $culture)
    $multiplier = switch ($Matches["unit"].ToUpperInvariant()) {
        "B"   { 1 }
        "KB"  { 1000 }
        "KIB" { 1024 }
        "MB"  { 1000000 }
        "MIB" { 1048576 }
        "GB"  { 1000000000 }
        "GIB" { 1073741824 }
        "TB"  { 1000000000000 }
        "TIB" { 1099511627776 }
        default { throw "Unsupported Docker memory unit: $($Matches['unit'])" }
    }

    return [long][math]::Round($amount * $multiplier)
}

function Send-ApiJson {
    param(
        [string]$Uri,
        [hashtable]$Body
    )

    $json = $Body | ConvertTo-Json -Compress
    Invoke-RestMethod -Uri $Uri -Method Post -ContentType "application/json" -Body $json -TimeoutSec 3 | Out-Null
}

Push-Location $projectRoot
try {
    Write-Host "Sampling only containers in Compose project cloudtimemachine. Press Ctrl+C to stop."

    while ($true) {
        try {
            $containerIds = @(& docker compose -p cloudtimemachine -f $composeFile ps -q)
            if ($LASTEXITCODE -ne 0) {
                throw "docker compose ps failed."
            }

            $containerIds = @($containerIds | ForEach-Object { $_.Trim() } | Where-Object { $_ })

            if ($containerIds.Count -eq 0) {
                Write-Warning "No running CloudTimeMachine containers were found."
                Start-Sleep -Seconds $SampleIntervalSeconds
                continue
            }

            $statsLines = @(& docker stats --no-stream --format '{{json .}}' @containerIds)
            if ($LASTEXITCODE -ne 0) {
                throw "docker stats failed for CloudTimeMachine containers."
            }

            foreach ($line in $statsLines) {
                if (-not $line) {
                    continue
                }

                $stats = ConvertFrom-Json -InputObject $line
                if ($stats.Name -notmatch '^cloudtimemachine-(?<service>.+)-\d+$') {
                    continue
                }

                $service = $Matches["service"]
                if (-not $cpuLimitCores.ContainsKey($service)) {
                    continue
                }

                $rawCpuPercent = [double]::Parse($stats.CPUPerc.TrimEnd("%"), $culture)
                $cpuPercentOfLimit = [math]::Round($rawCpuPercent / $cpuLimitCores[$service], 2)

                $memoryParts = $stats.MemUsage -split '\s*/\s*', 2
                if ($memoryParts.Count -ne 2) {
                    throw "Unrecognized Docker memory usage: $($stats.MemUsage)"
                }

                $memoryUsageBytes = ConvertTo-ByteValue $memoryParts[0]
                $memoryLimitBytes = ConvertTo-ByteValue $memoryParts[1]
                $memoryPercent = [double]::Parse($stats.MemPerc.TrimEnd("%"), $culture)

                Send-ApiJson -Uri "$apiBaseUrl/resource-metrics" -Body @{
                    service_name = $service
                    cpu_percent = $cpuPercentOfLimit
                    memory_usage_bytes = $memoryUsageBytes
                    memory_limit_bytes = $memoryLimitBytes
                }

                $wasHigh = $alertState.ContainsKey($service) -and [bool]$alertState[$service]
                $isHigh = ($cpuPercentOfLimit -ge $CpuThresholdPercent -or $memoryPercent -ge $MemoryThresholdPercent)
                $isClear = ($cpuPercentOfLimit -lt $cpuClearThreshold -and $memoryPercent -lt $memoryClearThreshold)

                if (-not $wasHigh -and $isHigh) {
                    Send-ApiJson -Uri "$apiBaseUrl/events" -Body @{
                        service_name = $service
                        event_type = "resource_threshold_exceeded"
                        severity = "warning"
                        description = ("Resource threshold exceeded: CPU {0:N2}% of limit, memory {1:N2}% of limit. Thresholds: CPU {2:N2}%, memory {3:N2}%." -f $cpuPercentOfLimit, $memoryPercent, $CpuThresholdPercent, $MemoryThresholdPercent)
                    }
                    $alertState[$service] = $true
                    Write-Warning "$service crossed a resource threshold."
                }
                elseif ($wasHigh -and $isClear) {
                    Send-ApiJson -Uri "$apiBaseUrl/events" -Body @{
                        service_name = $service
                        event_type = "resource_threshold_cleared"
                        severity = "info"
                        description = ("Resource usage returned below the clear threshold: CPU {0:N2}% of limit, memory {1:N2}% of limit." -f $cpuPercentOfLimit, $memoryPercent)
                    }
                    $alertState[$service] = $false
                    Write-Host "$service resource alert cleared."
                }
                else {
                    $alertState[$service] = $wasHigh
                }

                Write-Host ("{0}: CPU {1:N2}% of limit, memory {2:N2}% ({3:N2} MiB / {4:N2} MiB)" -f $service, $cpuPercentOfLimit, $memoryPercent, ($memoryUsageBytes / 1MB), ($memoryLimitBytes / 1MB))
            }
        }
        catch {
            Write-Warning "Resource sampling failed: $($_.Exception.Message)"
        }

        Start-Sleep -Seconds $SampleIntervalSeconds
    }
}
finally {
    Pop-Location
}
