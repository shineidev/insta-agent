<#
.SYNOPSIS
    Turn the daily insta-agent run on or off (Windows Task Scheduler).

.DESCRIPTION
    install  register the task "insta-agent-daily" (daily at -Time, default 18:00) and enable it
    on       enable the task
    off      disable the task (it stays registered, nothing runs)
    status   show whether it is enabled, the next and the last run and its result
    remove   unregister the task completely

    The task runs scripts\run_daily.ps1 as the current user and only while that user is
    logged on (no password is stored). If the PC is off or asleep at that time, the run is
    skipped and NOT repeated later - so nothing gets posted in the middle of the night.

    Usually called via the console command: python main.py schedule <action> [--time HH:MM]

.EXAMPLE
    .\scripts\scheduler.ps1 install
    .\scripts\scheduler.ps1 off
    .\scripts\scheduler.ps1 install -Time 19:30
#>
param(
    [ValidateSet("install", "on", "off", "status", "remove")]
    [string]$Action = "status",
    [string]$Time = "18:00"
)

$ErrorActionPreference = "Stop"
$TaskName = "insta-agent-daily"
$runScript = Join-Path $PSScriptRoot "run_daily.ps1"

function Get-Task {
    Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
}

function Remove-OldDesktopShortcuts {
    # Earlier versions put ON/OFF/status shortcuts on the desktop; clean them up.
    $desktop = [Environment]::GetFolderPath("Desktop")
    foreach ($name in @("ON", "OFF", "status")) {
        Remove-Item (Join-Path $desktop "insta-agent $name.lnk") -ErrorAction SilentlyContinue
    }
}

function Show-Status {
    $task = Get-Task
    if (-not $task) {
        Write-Host "Scheduler: NOT INSTALLED  (run: python main.py schedule install)"
        return
    }
    $info = Get-ScheduledTaskInfo -TaskName $TaskName
    $state = if ($task.State -eq "Disabled") { "OFF" } else { "ON" }
    Write-Host "Scheduler: $state"
    Write-Host "  time:        daily at $($task.Triggers[0].StartBoundary.Substring(11, 5))"
    Write-Host "  next run:    $(if ($state -eq 'ON') { $info.NextRunTime } else { '-' })"
    # A task that never ran reports 1999-11-30 as its last run time.
    $lastRun = if ($info.LastRunTime.Year -lt 2000) { "never" } else { $info.LastRunTime }
    Write-Host "  last run:    $lastRun"
    # 267011 (0x41303) = SCHED_S_TASK_HAS_NOT_RUN
    $lastResult = if ($info.LastTaskResult -eq 267011) { "-" } else { $info.LastTaskResult }
    Write-Host "  last result: $lastResult  (0 = ok, 1 = run failed/rejected, see output\logs\daily-*.log)"
}

switch ($Action) {
    "install" {
        # Not $action: PowerShell variables are case-insensitive and $Action is the parameter.
        $taskAction = New-ScheduledTaskAction -Execute "powershell.exe" `
            -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$runScript`"" `
            -WorkingDirectory (Split-Path -Parent $PSScriptRoot)
        $trigger = New-ScheduledTaskTrigger -Daily -At $Time
        # One run at a time, at most 1 hour; no catch-up run after the PC was off.
        $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew `
            -ExecutionTimeLimit (New-TimeSpan -Hours 1) -AllowStartIfOnBatteries
        $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive
        Register-ScheduledTask -TaskName $TaskName -Action $taskAction -Trigger $trigger `
            -Settings $settings -Principal $principal `
            -Description "insta-agent: create and publish one post (scripts\run_daily.ps1)" -Force | Out-Null
        Remove-OldDesktopShortcuts
        Write-Host "Installed '$TaskName' (daily at $Time)."
    }
    "on" {
        if (-not (Get-Task)) { throw "Not installed yet - run: python main.py schedule install" }
        Enable-ScheduledTask -TaskName $TaskName | Out-Null
    }
    "off" {
        if (-not (Get-Task)) { throw "Not installed yet - nothing to turn off." }
        Disable-ScheduledTask -TaskName $TaskName | Out-Null
    }
    "remove" {
        if (Get-Task) { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false }
        Remove-OldDesktopShortcuts
        Write-Host "Removed '$TaskName'."
        return
    }
}
Show-Status
