param([Parameter(Mandatory=$true)][ValidateSet('comfyui','triposg','ollama','open_webui','dashboard')][string]$ServiceId,
      [switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
try {
    $appRoot = Split-Path $PSScriptRoot -Parent
    if ($ServiceId -eq 'dashboard') {
        $service = @{ port=8765; command=@("$appRoot\.venv\Scripts\python.exe", "$appRoot\app.py") }
    } else {
        $config = Get-Content -LiteralPath "$appRoot\config\services.json" -Raw | ConvertFrom-Json
        $service = $config.services | Where-Object id -eq $ServiceId
        if (!$service -or $service.enabled -ne $true) { throw 'Service is disabled or not configured. No process access.' }
        # Same placeholders as studio_paths.expand() in Python.
        $workspace = if ($env:LOCAL_AI_WORKSPACE) { [IO.Path]::GetFullPath($env:LOCAL_AI_WORKSPACE).TrimEnd('\') } else { [IO.Path]::GetFullPath((Join-Path $appRoot '..\..')).TrimEnd('\') }
        $localAppData = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { Join-Path $HOME 'AppData\Local' }
        function Expand-Placeholder([string]$value) { $value.Replace('{workspace}', $workspace).Replace('{localappdata}', $localAppData) }
        $service.command = @($service.command | ForEach-Object { Expand-Placeholder $_ })
        if ($service.env -and $service.env.OLLAMA_MODELS) { $service.env.OLLAMA_MODELS = Expand-Placeholder $service.env.OLLAMA_MODELS }
    }
    $expectedExe = [IO.Path]::GetFullPath($service.command[0])
    $expectedEntry = if ($ServiceId -eq 'dashboard') { "$appRoot/app.py" } elseif ($ServiceId -in 'comfyui','triposg') { $service.command[2] } else { 'serve' }
    $entryPattern = '(?i)(?:^|[\s"])' + [regex]::Escape($expectedEntry.Replace('\','/')) + '(?:[\s"]|$)'
    function Test-Command([string]$command) {
        $cmd = $command.Replace('\','/')
        if ($cmd -notmatch $entryPattern) { return $false }
        if ($ServiceId -in 'comfyui','triposg') {
            $portPattern = '(?i)(?:^|[\s"])--port(?:[=\s"]+)' + $service.port + '(?:[\s"]|$)'
            $hasPort = $cmd -match '(?i)(?:^|[\s"])--port(?:[=\s"]|$)'
            return ($cmd -match $portPattern) -or (!$hasPort -and $service.port -eq 8188)
        }
        return $true
    }
    $all = @(Get-CimInstance Win32_Process)
    $byId = @{}
    foreach ($proc in $all) { $byId[[int]$proc.ProcessId] = $proc }
    $listeners = @(Get-NetTCPConnection -State Listen -ErrorAction Stop | Where-Object LocalPort -eq $service.port)
    $targets = @{}
    foreach ($listener in $listeners) {
        $cursor = [int]$listener.OwningProcess
        $chain = @()
        $matched = $false
        for ($depth=0; $depth -lt 5; $depth++) {
            $proc = $byId[$cursor]
            if (!$proc) { break }
            $chain += $proc
            if ($proc.ExecutablePath -and [IO.Path]::GetFullPath($proc.ExecutablePath) -eq $expectedExe) {
                $cmd = ([string]$proc.CommandLine).Replace('\','/')
                $validCommand = Test-Command $cmd
                if (!$validCommand) { throw 'Matching Python file, but unexpected process command. Stop refused.' }
                $matched = $true
                break
            }
            # Only follow interpreter/console wrappers, never a random process on the port.
            if ($proc.Name -notmatch '^(python(?:w)?|open-webui)\.exe$') { break }
            $cursor = [int]$proc.ParentProcessId
        }
        if (!$matched) { throw "Port $($service.port) does not belong to a verified $ServiceId process. Stop refused." }
        foreach ($proc in $chain) { $targets[[int]$proc.ProcessId] = $proc }
    }
    if (!$listeners.Count) {
        # A starting wrapper without a listener can be stopped only by its exact
        # configured executable AND expected entrypoint. No all-python matching.
        foreach ($proc in $all) {
            if ($proc.ExecutablePath -and [IO.Path]::GetFullPath($proc.ExecutablePath) -eq $expectedExe) {
                if (Test-Command ([string]$proc.CommandLine)) {
                    $targets[[int]$proc.ProcessId] = $proc
                    foreach ($child in $all) {
                        if ($child.ParentProcessId -eq $proc.ProcessId -and $child.Name -match '^python(?:w)?\.exe$') {
                            $targets[[int]$child.ProcessId] = $child
                        }
                    }
                }
            }
        }
    }
    $ollamaServers = @()
    if ($ServiceId -eq 'ollama') {
        # The model runner survives a forced server stop on Windows. Include only
        # direct children of verified serve processes, with the installed runner
        # executable and a blob in this service's explicitly configured store.
        $ollamaServers = @($targets.Values | ForEach-Object { [int]$_.ProcessId })
        $runnerExe = [IO.Path]::GetFullPath((Join-Path (Split-Path $expectedExe -Parent) 'lib\ollama\llama-server.exe'))
        $blobPrefix = ([IO.Path]::GetFullPath($service.env.OLLAMA_MODELS).TrimEnd('\','/') + '/blobs/sha256-').Replace('\','/')
        $modelPattern = '(?i)(?:^|[\s"])--model\s+"?' + [regex]::Escape($blobPrefix) + '[a-f0-9]{64}(?:[\s"]|$)'
        foreach ($child in $all) {
            $parent = $byId[[int]$child.ParentProcessId]
            if ($child.ParentProcessId -in $ollamaServers -and $child.ExecutablePath -and
                $parent -and $child.CreationDate -ge $parent.CreationDate -and
                [IO.Path]::GetFullPath($child.ExecutablePath) -eq $runnerExe -and
                ([string]$child.CommandLine).Replace('\','/') -match $modelPattern) {
                $targets[[int]$child.ProcessId] = $child
            }
        }
    }
    if ($CheckOnly) {
        @($targets.Values | Select-Object ProcessId,ExecutablePath,CommandLine) | ConvertTo-Json -Depth 3
        exit 0
    }
    # A starting process may bind its port during identification. Never carry a
    # no-listener decision into a ready service, or adopt a different listener.
    $currentListeners = @(Get-NetTCPConnection -State Listen -ErrorAction Stop | Where-Object LocalPort -eq $service.port)
    $initialOwners = (@($listeners | ForEach-Object { [int]$_.OwningProcess } | Sort-Object -Unique) -join ',')
    $currentOwners = (@($currentListeners | ForEach-Object { [int]$_.OwningProcess } | Sort-Object -Unique) -join ',')
    if ($initialOwners -ne $currentOwners) {
        throw 'Port owner changed. Stop cancelled; refresh the status and try again.'
    }
    # Recheck the queue after identifying a stable listener, before termination.
    if ($listeners.Count -and $ServiceId -in 'comfyui','triposg') {
        $queue = Invoke-RestMethod "http://127.0.0.1:$($service.port)/queue" -TimeoutSec 3 -MaximumRedirection 0
        if ($queue.queue_running -isnot [Array] -or $queue.queue_pending -isnot [Array]) {
            throw 'Queue status cannot be verified. No forced stop.'
        }
        if ($queue.queue_running.Count -or $queue.queue_pending.Count) { throw 'Queue is not empty. No forced stop.' }
    }
    # Stop the verified runner before its parent so no GPU process is orphaned.
    foreach ($target in ($targets.Values | Sort-Object @{Expression={if ($ServiceId -eq 'ollama' -and $_.ParentProcessId -in $ollamaServers) {0} else {1}}})) {
        $current = Get-CimInstance Win32_Process -Filter "ProcessId = $($target.ProcessId)"
        if (!$current) { continue }
        if ($current.CreationDate -ne $target.CreationDate -or $current.ExecutablePath -ne $target.ExecutablePath -or $current.CommandLine -ne $target.CommandLine) {
            throw 'Process identity changed. Stop cancelled.'
        }
        Stop-Process -Id $target.ProcessId -Force
    }
    Write-Output "Known processes stopped for ${ServiceId}: $($targets.Count)"
} catch {
    Write-Output $_.Exception.Message
    exit 1
}
