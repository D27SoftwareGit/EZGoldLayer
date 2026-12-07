# Loops NetSuite years newest -> oldest.
# Per year: Missing/Mismatched then VetNumbers. A year/step failure continues the loop.
# Optional: -Year 2018 runs only that year (skips bounds lookup).
# Python is started Hidden with stdout/stderr redirected to the log (no python console).
# Each invocation writes all logs under Output\<yyyyMMdd_HHmmss>\ (datetime kept in filenames).

param(
  [Parameter(Mandatory = $false)]
  [int]$Year
)

$ErrorActionPreference = "Continue"

$scriptDir = "C:\NSSilverLayer\scripts"
$outDir = Join-Path $scriptDir "Output"
$boundsPy = Join-Path $scriptDir "DQNSSilverYearBounds.py"
$mmPy = Join-Path $scriptDir "DQNSSilverMissingMismatched.py"
$rollupPy = Join-Path $scriptDir "DQNSSilverVetNumbers.py"

if (-not (Test-Path $outDir)) {
  New-Item -ItemType Directory -Path $outDir | Out-Null
}

$runStamp = Get-Date -Format "yyyyMMdd_HHmmss"
$runDir = Join-Path $outDir $runStamp
New-Item -ItemType Directory -Path $runDir | Out-Null

Set-Location $scriptDir

function Invoke-PythonToLog {
  param(
    [Parameter(Mandatory = $true)][string]$ScriptPath,
    [Parameter(Mandatory = $false)][object[]]$Arguments = @(),
    [Parameter(Mandatory = $true)][string]$LogPath
  )
  $errPath = "$LogPath.stderr"
  if (Test-Path $LogPath) { Remove-Item $LogPath -Force }
  if (Test-Path $errPath) { Remove-Item $errPath -Force }

  $argList = @("-u", $ScriptPath) + @($Arguments | ForEach-Object { "$_" })
  $p = Start-Process -FilePath "python.exe" `
    -ArgumentList $argList `
    -WorkingDirectory $scriptDir `
    -WindowStyle Hidden `
    -RedirectStandardOutput $LogPath `
    -RedirectStandardError $errPath `
    -Wait -PassThru

  if ((Test-Path $errPath) -and ((Get-Item $errPath).Length -gt 0)) {
    Add-Content -Path $LogPath -Value (Get-Content -Path $errPath)
  }
  Remove-Item $errPath -Force -ErrorAction SilentlyContinue
  return $p.ExitCode
}

$singleYear = $PSBoundParameters.ContainsKey("Year")

if ($singleYear) {
  $years = @($Year)
} else {
  $boundsLog = Join-Path $runDir ("_yearbounds_{0}.log" -f $runStamp)
  $code = Invoke-PythonToLog -ScriptPath $boundsPy -LogPath $boundsLog
  if ($code -ne 0) {
    throw "Year bounds failed (exit $code). Log: $boundsLog"
  }
  $line = (Get-Content $boundsLog | Where-Object { $_.Trim() -ne "" } | Select-Object -Last 1)
  if (-not $line) {
    throw "Year bounds produced no output. Log: $boundsLog"
  }
  $parts = $line.ToString().Trim() -split "\s+"
  if ($parts.Count -lt 2) {
    throw "Year bounds expected 'min max', got: $line"
  }
  $y1 = [int]$parts[0]
  $y2 = [int]$parts[1]
  if ($y2 -lt $y1) {
    throw "Year bounds invalid: $y1 $y2"
  }
  $years = @()
  for ($y = $y2; $y -ge $y1; $y--) {
    $years += $y
  }
}

$failed = New-Object System.Collections.Generic.List[string]

foreach ($y in $years) {
  $stamp = Get-Date -Format "yyyyMMdd_HHmmss"
  $mmLog = Join-Path $runDir "${y}_DQNSSilverMissingMismatched_${stamp}.log"
  $rollupLog = Join-Path $runDir "${y}_DQNSSilverVetNumbers_${stamp}.log"

  $code = Invoke-PythonToLog -ScriptPath $mmPy -Arguments @($y) -LogPath $mmLog
  if ($code -ne 0) {
    [void]$failed.Add("MM $y exit=$code log=$mmLog")
    continue
  }

  $code = Invoke-PythonToLog -ScriptPath $rollupPy -Arguments @($y) -LogPath $rollupLog
  if ($code -ne 0) {
    [void]$failed.Add("VetNumbers $y exit=$code log=$rollupLog")
    continue
  }
}

if ($failed.Count -gt 0) {
  $summary = Join-Path $runDir ("_failures_{0}.log" -f (Get-Date -Format "yyyyMMdd_HHmmss"))
  $failed | Set-Content -Path $summary
  exit 1
}

exit 0
