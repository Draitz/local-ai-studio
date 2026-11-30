$ErrorActionPreference = 'Stop'
$appRoot = Split-Path $PSScriptRoot -Parent
$url = 'http://127.0.0.1:8765'
try {
    $running = $false
    try { $running = (Invoke-RestMethod "$url/health" -TimeoutSec 3 -MaximumRedirection 0).app -eq 'local-ai-studio' }
    catch { $running = $false }
    if ($running) {
        $page = Invoke-WebRequest "$url/" -UseBasicParsing -TimeoutSec 5 -MaximumRedirection 0
        $tokenMatch = [regex]::Match($page.Content, 'name="studio-token" content="([^"]+)"')
        if (!$tokenMatch.Success) { throw 'Studio token missing. No stop action performed.' }
        $headers = @{ Origin=$url; 'X-Studio-Token'=$tokenMatch.Groups[1].Value }
        $result = Invoke-RestMethod "$url/api/dashboard/stop" -Method Post -Headers $headers -TimeoutSec 5 -MaximumRedirection 0
        if (!$result.ok) { throw 'Dashboard could not be stopped.' }
        # Wait for the existing graceful dashboard shutdown to release its port.
        $deadline = (Get-Date).AddSeconds(8)
        do {
            Start-Sleep -Milliseconds 300
            try { $running = (Invoke-RestMethod "$url/health" -TimeoutSec 1 -MaximumRedirection 0).app -eq 'local-ai-studio' }
            catch { $running = $false }
        } while ($running -and (Get-Date) -lt $deadline)
        if ($running) { throw 'The dashboard is still responding. Running services are untouched; please check again.' }
    } else {
        Write-Host 'Dashboard not reachable. No process or service action performed.'
    }
    Write-Host 'Studio stopped. Other services and jobs are untouched.'
} catch {
    if ($_.ErrorDetails.Message) { Write-Host $_.ErrorDetails.Message -ForegroundColor Red }
    else { Write-Host $_.Exception.Message -ForegroundColor Red }
    exit 1
}
