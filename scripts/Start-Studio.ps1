param([switch]$CheckOnly, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$appRoot = Split-Path $PSScriptRoot -Parent
$url = 'http://127.0.0.1:8765'
$startMutex = [Threading.Mutex]::new($false, 'Local\LocalAIStudio.GuiStart')
$ownsStartMutex = $false
function Test-Studio {
    try { return (Invoke-RestMethod "$url/health" -TimeoutSec 2 -MaximumRedirection 0).app -eq 'local-ai-studio' }
    catch { return $false }
}
try {
    try { $ownsStartMutex = $startMutex.WaitOne(0) }
    catch [Threading.AbandonedMutexException] { $ownsStartMutex = $true }
    if (!$ownsStartMutex) { throw 'The studio is already starting. No second dashboard started.' }
    foreach ($part in @('.venv\Scripts\python.exe','app.py','config\services.json','config\paths.json','config\prompt_coach.json','config\workflow_registry.json')) {
        if (!(Test-Path -LiteralPath (Join-Path $appRoot $part) -PathType Leaf)) { throw "File missing: $part" }
    }
    if ($CheckOnly) { Write-Host "Paths OK. Dashboard reachable: $(Test-Studio)"; exit 0 }
    if (!(Test-Studio)) {
        $socket = New-Object Net.Sockets.TcpClient
        try { $socket.Connect('127.0.0.1',8765); $occupied=$true } catch { $occupied=$false } finally { $socket.Dispose() }
        if ($occupied) { throw 'Port 8765 in use. No second dashboard started.' }
        $pathConfig = Get-Content -LiteralPath "$appRoot\config\paths.json" -Raw | ConvertFrom-Json
        $workspace = if ($env:LOCAL_AI_WORKSPACE) { [IO.Path]::GetFullPath($env:LOCAL_AI_WORKSPACE).TrimEnd('\') } else { [IO.Path]::GetFullPath((Join-Path $appRoot '..\..')).TrimEnd('\') }
        if ($pathConfig.logs -isnot [string]) { throw 'Log path missing.' }
        $logs = $pathConfig.logs.Replace('{workspace}', $workspace)
        if ($logs -notmatch '^[A-Za-z]:[\\/]') { throw 'Local absolute log path missing.' }
        $logDir = [IO.Path]::GetFullPath($logs)
        if (!$logDir.StartsWith($workspace + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Log path outside the AI workspace.' }
        New-Item -ItemType Directory -Path $logDir -Force | Out-Null
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
        $env:PYTHONUTF8 = '1'
        Start-Process -FilePath "$appRoot\.venv\Scripts\python.exe" -ArgumentList @('-u',"$appRoot\app.py") `
            -WorkingDirectory $appRoot -WindowStyle Hidden `
            -RedirectStandardOutput "$logDir\dashboard-$stamp.stdout.log" `
            -RedirectStandardError "$logDir\dashboard-$stamp.stderr.log"
        $deadline = (Get-Date).AddSeconds(30)
        while (!(Test-Studio) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
        if (!(Test-Studio)) { throw "Dashboard not ready. Logs: $logDir" }
    }
    Write-Host "Local AI Studio ready: $url"
    if (!$NoBrowser) { Start-Process $url }
} catch { Write-Host $_.Exception.Message -ForegroundColor Red; exit 1 }
finally {
    if ($ownsStartMutex) { $startMutex.ReleaseMutex() }
    $startMutex.Dispose()
}
