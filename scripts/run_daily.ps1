<#
.SYNOPSIS
    One scheduled insta-agent run: create a post, publish it to [publish].targets, free the GPU.

.DESCRIPTION
    Started by the Windows Task Scheduler (see scheduler.ps1 and docs/SCHEDULER.md).
    Runs `python main.py run --auto --unload-after` from the repo's .venv and writes the
    whole console output to output\logs\daily-<timestamp>.log.
    --auto skips the approval prompt: nobody is at the console at 18:00.

.PARAMETER DryRun
    Test the scheduled setup without posting anything (adds --dry-run).

.EXAMPLE
    .\scripts\run_daily.ps1 -DryRun
#>
param(
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot          # scripts\ -> repo root
Set-Location $repo

$python = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Python venv not found: $python (see README, 'Setup')"
}

$logDir = Join-Path $repo "output\logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir ("daily-{0}.log" -f (Get-Date -Format "yyyyMMdd-HHmmss"))

$runArgs = @("main.py", "run", "--auto", "--unload-after")
if ($DryRun) { $runArgs += "--dry-run" }

# Console + UTF-8 log (Tee-Object in Windows PowerShell 5.1 would write UTF-16).
function Write-Log([string]$line) {
    Write-Output $line
    Add-Content -Path $log -Value $line -Encoding UTF8
}

Write-Log "[$(Get-Date -Format s)] insta-agent scheduled run: python $($runArgs -join ' ')"
# Same process as a manual run; Python writes UTF-8 so emojis in captions do not break the log.
$env:PYTHONIOENCODING = "utf-8"
# Windows PowerShell turns stderr lines of a native program into errors; with "Stop" the
# first warning (e.g. from diffusers) would abort the run, so relax it for this call.
$ErrorActionPreference = "Continue"
& $python @runArgs 2>&1 | ForEach-Object { Write-Log "$_" }
$exitCode = $LASTEXITCODE
Write-Log "[$(Get-Date -Format s)] finished with exit code $exitCode"

# Task Scheduler shows this as "Last Run Result" (0 = success).
exit $exitCode
