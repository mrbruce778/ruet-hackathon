# Night Watch: push latest code and verify a deployed service end to end.
# Usage (from D:\RUET_hackathon):
#   powershell -ExecutionPolicy Bypass -File tools\deploy_check.ps1 -Url https://YOUR-SERVICE.onrender.com
#   add -Push to commit and push any local changes first (Render redeploys from GitHub automatically)
param(
    [Parameter(Mandatory = $true)][string]$Url,
    [switch]$Push,
    [int]$HealthWaitSeconds = 180
)
$ErrorActionPreference = "Stop"
$Url = $Url.TrimEnd("/")
$py = Join-Path $PSScriptRoot "..\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
Set-Location (Join-Path $PSScriptRoot "..")

if ($Push) {
    Write-Host "== Pushing latest code to GitHub" -ForegroundColor Cyan
    git add -A
    git diff --cached --quiet
    if ($LASTEXITCODE -ne 0) { git commit -m "Update Night Watch backend" | Out-Null }
    git push origin main
    if ($LASTEXITCODE -ne 0) { Write-Host "git push failed" -ForegroundColor Red; exit 1 }
    Write-Host "Pushed. Render will rebuild; waiting for health..." -ForegroundColor Yellow
}

Write-Host "== Waiting for $Url/health (up to $HealthWaitSeconds s)" -ForegroundColor Cyan
$deadline = (Get-Date).AddSeconds($HealthWaitSeconds)
$healthy = $false
while ((Get-Date) -lt $deadline) {
    try {
        $r = Invoke-WebRequest -Uri "$Url/health" -UseBasicParsing -TimeoutSec 15
        if ($r.StatusCode -eq 200 -and $r.Content -match '"status"\s*:\s*"ok"') { $healthy = $true; break }
    } catch { }
    Start-Sleep -Seconds 5
}
if (-not $healthy) { Write-Host "FAIL: /health did not return {""status"":""ok""}" -ForegroundColor Red; exit 1 }
Write-Host "PASS: /health ok" -ForegroundColor Green

Write-Host "== Malformed JSON must give 400 MALFORMED_JSON" -ForegroundColor Cyan
try {
    Invoke-WebRequest -Uri "$Url/decide" -Method Post -Body "{bad" -ContentType "application/json" -UseBasicParsing | Out-Null
    Write-Host "FAIL: expected HTTP 400" -ForegroundColor Red; $bad = 1
} catch {
    $code = $_.Exception.Response.StatusCode.value__
    if ($code -eq 400) { Write-Host "PASS: 400" -ForegroundColor Green } else { Write-Host "FAIL: got $code" -ForegroundColor Red; $bad = 1 }
}

Write-Host "== Replaying nights against $Url" -ForegroundColor Cyan
$nights = @("spec_bundle\problem_set\Night_Watch_Night_0.json") + (Get-ChildItem tests\nights\night_t0*.json | ForEach-Object { $_.FullName })
$failed = 0
foreach ($n in $nights) {
    if (-not (Test-Path $n)) { Write-Host "skip (missing): $n" -ForegroundColor Yellow; continue }
    & $py tools\replay.py $n $Url
    if ($LASTEXITCODE -ne 0) { $failed++ }
}
# Night files use fixed session ids: a second run against the same server reports duplicates/mismatches.
# Restart the service (or redeploy) before re-running for a clean result.
if ($failed -eq 0 -and -not $bad) { Write-Host "`nALL CHECKS PASSED - submit $Url" -ForegroundColor Green; exit 0 }
Write-Host "`n$failed night(s) failed - see lines above" -ForegroundColor Red
exit 1
