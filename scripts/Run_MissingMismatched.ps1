param(
  [Parameter(Mandatory = $true)]
  [int]$Year
)

$ErrorActionPreference = "Stop"

$scriptDir = "C:\NSSilverLayer\scripts"
$outDir = Join-Path $scriptDir "Output"
$mmPy = Join-Path $scriptDir "DQNSSilverMissingMismatched.py"
$rollupPy = Join-Path $scriptDir "DQNSSilverVetNumbers.py"

if (-not (Test-Path $outDir)) {
  New-Item -ItemType Directory -Path $outDir | Out-Null
}

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$mmLog = Join-Path $outDir "Log_DQNSSilverMissingMismatched_${Year}_${stamp}.log"
$rollupLog = Join-Path $outDir "Log_DQNSSilverVetNumbers_${Year}_${stamp}.log"

Set-Location $scriptDir

# Use python.exe (not pythonw) so *> capture works. Hide the window via Task Scheduler:
# -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "...\Run_MissingMismatched.ps1" -Year YYYY
& python -u $mmPy $Year *> $mmLog
if ($LASTEXITCODE -ne 0) {
  throw "Missing/Mismatched failed with exit code $LASTEXITCODE. Skipping rollup. Log: $mmLog"
}

& python -u $rollupPy $Year *> $rollupLog
if ($LASTEXITCODE -ne 0) {
  throw "VetNumbers failed with exit code $LASTEXITCODE. Log: $rollupLog"
}
