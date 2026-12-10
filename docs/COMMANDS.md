# COMMANDS – cheat sheet (Giad, PowerShell)

Paths on Giad: project `C:\AI\insta-agent`, Basalt `C:\AI\basalt-main`, models `C:\AI\models`.

## 1. Every time: open the project
```powershell
cd C:\AI\insta-agent
.\.venv\Scripts\Activate.ps1        # prompt now starts with (.venv)
```

## 2. Create a post
```powershell
python main.py run --dry-run                    # everything except posting (safe test)
python main.py run                              # asks "Allow publish_post?" before posting (y/n)
python main.py run --auto                       # posts without asking
python main.py run --brief "a pun about cats"   # give the planner a direction
python main.py run --auto --unload-after        # like the scheduler: post, then free the GPU
```
Basalt is started automatically if it is not running. One run takes ~3-8 minutes.

## 3. Daily run at 18:00 (scheduler)
One console command (project folder, venv active):
```powershell
python main.py schedule                         # status: ON/OFF, next run, last run + result
python main.py schedule on                      # daily run on
python main.py schedule off                     # daily run off (task stays installed, nothing runs)
python main.py schedule install                 # (re)install at 18:00 and turn it on
python main.py schedule install --time 19:30    # other time
python main.py schedule remove                  # delete the task
.\scripts\run_daily.ps1 -DryRun                 # test the scheduled script without posting
```
`schedule` calls `scripts\scheduler.ps1` (same actions, `-Time` instead of `--time`), which also works directly.
The PC must be on (not asleep) and you logged in at 18:00. Details: `docs/SCHEDULER.md`.

**Important:** the scheduler runs whatever code is checked out in `C:\AI\insta-agent`. Stay on `main`
(`git checkout main`, `git pull`); if you switch to an unfinished branch, that version posts at 18:00.

## 4. Look at results
```powershell
python main.py stats                            # overview: success rate, averages, last 10 runs
python main.py stats --last 30
Import-Csv output\runs.csv | Out-GridView       # all runs as a sortable window
```
| Where | What |
|---|---|
| `output\runs.csv` | one row per run (status, critic scores, times, tokens/s, media id) |
| `output\outbox\<run_id>.jpg` | the posted image (1080×1350, "AI" watermark) |
| `output\images\` | raw images incl. the ones the critic rejected |
| `output\drafts\<run_id>.json` | topic + full caption |
| `output\traces\<run_id>.jsonl` | every step: model answers, tool calls, critic reasons |
| `output\history.json` | used topics (planner's duplicate check) |
| `output\logs\daily-*.log` | console output of scheduled runs |
`<run_id>` = date-time, e.g. `20261210-121345`.

## 5. Basalt (LLM server) and GPU
```powershell
python main.py check                            # Basalt answering? chat + tool call test (Basalt must run)
Start-Process C:\AI\basalt-main\start-basalt.bat   # start Basalt by hand (window stays open)
Invoke-RestMethod http://127.0.0.1:8080/v1/status  # loaded model, GPU memory
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/unload -ContentType 'application/json' -Body '{}'   # free the GPU
nvidia-smi                                      # who uses the GPU
```
Stop Basalt completely: close its window.

## 6. Settings
- `config.toml` (open with Notepad / VS Code):
  - `[pipeline] caption_style = "simple"` | `"professor"` | `"random"`
  - `[pipeline] min_score = 7` (critic threshold), `max_retries = 2`
  - `[publish] targets = ["discord"]` → later `["discord", "instagram"]`
  - `[llm] model`, `[imagegen]` size/model, `[gpu]` Basalt command
  - backup before editing: `Copy-Item config.toml config.toml.bak`
- `.env`: secrets only (`DISCORD_WEBHOOK_URL`, `IG_ACCESS_TOKEN`, `IG_USER_ID`). Never commit, never share.
- Allow a topic again: remove its entry from `output\history.json`.

## 7. Update the code / run the tests
```powershell
git status                                      # local changes? (config.toml/.env are ignored)
git checkout main
git pull
pip install -e .                                # only needed if dependencies changed
python -m pytest -q                             # offline tests, no GPU needed
```

## 8. Measurements / hardware checks
```powershell
python main.py gpu-check                        # time to switch LLM <-> image model
python main.py image-check "a pigeon as CEO"    # one test image with timing -> output\image-check\
```

## 9. Instagram (later)
```powershell
python main.py ig-check                         # token + publishing quota
python main.py ig-check --refresh-token         # extend the token by 60 days (do before it expires)
```
Setup steps: `docs/SETUP_INSTAGRAM.md`. Test once manually before adding `"instagram"` to the scheduler targets.

## 10. Housekeeping
- `output\` grows ~2-4 MB per run (mostly raw images in `output\images\`), ~1 GB per year at one post a day.
  Old raw images can be deleted; keep `runs.csv` and `history.json`.
- Instagram token: expires after 60 days. Run `python main.py ig-check --refresh-token` before that
  (calendar reminder!), otherwise the 18:00 runs fail once `"instagram"` is a target.

## 11. Troubleshooting
| Symptom | Fix |
|---|---|
| `HTTP 503` / "not ready" right after start | Basalt still loading – wait 30 s, run again |
| `ConnectError 10061` in `check` | Basalt not running – start it (section 5) |
| out of memory / image generation very slow | something else uses the GPU (game, browser) – `nvidia-smi`, unload the model |
| status `rejected` | critic said < 7 three times – nothing posted, just run again |
| status `declined` | you answered "n" at the approval prompt |
| Discord error 401/404 | webhook URL in `.env` wrong or webhook deleted |
| scheduler did not run | PC off/asleep or not logged in at 18:00; `python main.py schedule` → last result |
| `.ps1 cannot be loaded` (execution policy) | use `python main.py schedule` (it passes `-ExecutionPolicy Bypass`) |
