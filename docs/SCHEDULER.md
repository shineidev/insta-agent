# SCHEDULER – daily run at 18:00 (M6)

The Windows Task Scheduler starts one unattended run per day:
`scripts\run_daily.ps1` → `python main.py run --auto --unload-after` → post to `[publish].targets`
(currently Discord) → unload the LLM so the GPU is free again. Basalt is started if needed and keeps running.

## Turn it on / off (the simple way)

`install` puts three shortcuts on the desktop: **insta-agent ON**, **insta-agent OFF**, **insta-agent status**.
They run these files in `C:\AI\insta-agent\scripts\` (double-click works there too):

| File | Effect |
|---|---|
| `scheduler-on.cmd` | daily run **on** |
| `scheduler-off.cmd` | daily run **off** (task stays installed, nothing runs) |
| `scheduler-status.cmd` | on/off, next run, last run + result |

Same in PowerShell:
```powershell
cd C:\AI\insta-agent
.\scripts\scheduler.ps1 install            # once: register "insta-agent-daily" at 18:00 and turn it on
.\scripts\scheduler.ps1 off
.\scripts\scheduler.ps1 on
.\scripts\scheduler.ps1 status
.\scripts\scheduler.ps1 install -Time 19:30   # change the time
.\scripts\scheduler.ps1 remove             # delete the task
```
The task also shows up in **Task Scheduler** (`taskschd.msc`) → Task Scheduler Library → `insta-agent-daily`
(right-click → Disable/Enable/Run works there too).

## Behaviour
- Runs as the current user, **only while that user is logged on** (no password stored). Locked screen is fine.
- If the PC is off or asleep at 18:00, the run is **skipped, not repeated later**.
- `--auto` skips the approval prompt (nobody is at the console). Guardrails still apply in code:
  hashtag rules, caption limit, AI disclosure, watermark, critic threshold (`rejected` → nothing is posted).
- At most one run at a time, stopped after 1 hour.
- Log of every scheduled run: `output\logs\daily-<timestamp>.log`; statistics as always in `output\runs.csv`.
- "Last result" in `status`: `0` = posted (or dry run), `1` = run failed/rejected/declined → see the log.

## Test the setup without posting
```powershell
.\scripts\run_daily.ps1 -DryRun
```

## Before switching the target to Instagram
Test Instagram once manually (`python main.py ig-check`, then `python main.py run`) before the scheduler
posts there unattended.
