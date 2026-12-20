param([switch]$Stop, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$runtimePath = Join-Path $projectRoot '.runtime'
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$runnerPath = Join-Path $PSScriptRoot 'ic_preview_server.py'
$pidPath = Join-Path $runtimePath 'ic-preview.pid'
$baseUrl = 'http://127.0.0.1:8001'

if ($Stop) {
    if (-not (Test-Path -LiteralPath $pidPath)) { Write-Host 'No recorded IC preview process.'; exit 0 }
    $previewProcessId = [int](Get-Content -LiteralPath $pidPath -Raw)
    $previewProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $previewProcessId"
    if ($previewProcess) {
        if (-not $previewProcess.CommandLine -or $previewProcess.CommandLine.IndexOf($runnerPath, [StringComparison]::OrdinalIgnoreCase) -lt 0) {
            throw 'Recorded PID belongs to another process; it was not stopped.'
        }
        Stop-Process -Id $previewProcessId -ErrorAction Stop
    }
    if (Test-Path -LiteralPath $pidPath) { Remove-Item -LiteralPath $pidPath }
    Write-Host 'IC preview stopped.'
    exit 0
}

function Test-ICReady {
    try {
        $standards = Invoke-RestMethod "$baseUrl/api/standards" -TimeoutSec 3
        $analysis = Invoke-RestMethod "$baseUrl/api/analysis/options" -TimeoutSec 3
        return [bool]($standards.families -and $analysis.tracks -and $analysis.today)
    } catch { return $false }
}

function Assert-ICPreviewIdle {
    $runs = Invoke-RestMethod "$baseUrl/api/analysis/runs" -TimeoutSec 5
    $collection = Invoke-RestMethod "$baseUrl/api/discovery/collection" -TimeoutSec 5
    if (($runs | Where-Object { $_.status -eq 'running' }) -or $collection.job.status -eq 'running') {
        throw 'The IC workbench is running an analysis or collection. Run the launcher again when the job finishes.'
    }
}

if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'web\dist\index.html'))) {
    throw 'Build the frontend first: npm.cmd run build in web.'
}
$ready = Test-ICReady
$listener = Get-NetTCPConnection -State Listen -LocalAddress '127.0.0.1' -LocalPort 8001 -ErrorAction SilentlyContinue
if ($listener) {
    # A separate development server may have left a stale PID. Only adopt the
    # exact Python runner from this checkout on the designated loopback port.
    $recordedId = $listener.OwningProcess
    $existing = Get-CimInstance Win32_Process -Filter "ProcessId = $recordedId"
    $runnerPattern = '^(?:"[^"]+"|\S+)\s+(?:-u\s+)?"?' + [regex]::Escape($runnerPath) + '"?\s*$'
    $owned = $existing.Name -eq 'python.exe' -and $existing.CommandLine -match $runnerPattern

    if ($owned) {
        Set-Content -LiteralPath $pidPath -Value $recordedId -Encoding Ascii
        $started = $existing.CreationDate.ToUniversalTime()
        $backendSources = @(Get-ChildItem -LiteralPath (Join-Path $projectRoot 'src') -File -Recurse -Filter '*.py')
        $backendSources += Get-Item -LiteralPath $runnerPath
        $changed = $backendSources | Where-Object { $_.LastWriteTimeUtc -gt $started } | Select-Object -First 1
        if (-not $ready -or $changed) {
            Assert-ICPreviewIdle
            Write-Host 'Restarting IC workbench to load the current backend.'
            Stop-Process -Id $recordedId -ErrorAction Stop
            if (Get-Process -Id $recordedId -ErrorAction SilentlyContinue) {
                Wait-Process -Id $recordedId -Timeout 5 -ErrorAction SilentlyContinue
            }
            $ready = $false
        }
    } elseif (-not $ready) {
        throw 'Port 8001 is already in use by a process that does not belong to this IC workbench.'
    }
}

if (-not $ready) {
    if (Get-NetTCPConnection -State Listen -LocalPort 8001 -ErrorAction SilentlyContinue) {
        throw 'Port 8001 is already in use.'
    }
    New-Item -ItemType Directory -Force -Path (Join-Path $runtimePath 'logs') | Out-Null
    $startOptions = @{
        FilePath = $pythonPath
        ArgumentList = @('-u', ('"{0}"' -f $runnerPath))
        WorkingDirectory = $projectRoot
        WindowStyle = 'Hidden'
        RedirectStandardOutput = (Join-Path $runtimePath 'logs\ic-preview-out.log')
        RedirectStandardError = (Join-Path $runtimePath 'logs\ic-preview-error.log')
        PassThru = $true
    }
    $startedProcess = Start-Process @startOptions
    $ready = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        if (Test-ICReady) { $ready = $true; break }
        $startedProcess.Refresh()
        if ($startedProcess.HasExited) { break }
        Start-Sleep -Milliseconds 250
    }
    if (-not $ready) { throw 'IC preview did not start; check .runtime/logs/ic-preview-error.log.' }
}
Write-Host "IC workbench: $baseUrl/"
if (-not $NoBrowser) { Start-Process "$baseUrl/" }
