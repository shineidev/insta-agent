# HANDOFF – insta-agent

Handoff for Claude Code. Read this file and `CLAUDE.md` before writing any code.
All decisions below were made with the project owner (Tobias) in a design interview on 2026-12-09.
Do not re-decide them; if something turns out to be impossible, stop and ask.

---

## 1. Goal

A local AI agent with a **self-built Python harness** that creates one Instagram post per day
(absurd, hyperrealistic AI images – "high-quality AI slop") and publishes it to a real Instagram
account with clear AI labeling.

Priorities, in order:
1. **Learning / understanding** – every part of the harness must be readable and explainable.
2. **Working demo** – a runnable system for the university elective "AI Agents & Apps" (group
   project, Tobias builds it, group presents). Deadline: **~2026-12-16**.
3. **Content quality** – posts should actually be funny and visually clean.

Everything runs **locally** on one Windows PC ("Giad"). No cloud LLM, no cloud image API.

---

## 2. Fixed decisions

| Area | Decision |
|---|---|
| Language | Python 3.12, conda env `insta-agent`. No agent framework (no LangChain/LangGraph/smolagents). |
| LLM runtime | **Basalt** only (no Ollama). Main model **Qwen4-35B-A3B**, fallback model **Gemma 4** (Basalt pack). |
| LLM API | Basalt's OpenAI-compatible API via the `openai` Python client. |
| Hardware | RTX 5070 (12 GB VRAM, Blackwell sm_120), 32 GB system RAM, Windows. |
| Image model | **Z-Image Turbo** via `diffusers`; fallback **SDXL**. |
| GPU sharing | LLM and image model never run at the same time. The harness **stops Basalt, generates the image, restarts Basalt** (phase switching). |
| Quality control | Critic step: Qwen4 (vision) rates image + caption 1–10. Score < 7 → regenerate with improved prompt, max 2 retries. |
| Content format | Fixed format: "absurd hyperrealistic scenes" (e.g. a pigeon as CEO in a board meeting). Topic history prevents repeats. |
| Caption language | English. |
| Instagram | Creator account, Meta app with **Instagram API with Instagram Login** (no Facebook Page), Standard Access (own account → no App Review). |
| Media hosting | **Cloudflare Quick Tunnel** (`cloudflared`) exposes only the outbox folder, only while publishing. |
| Image storage | Local only (`output/`), **never committed** to the repo. |
| AI labeling | (1) `#aigenerated` + "AI-generated" in every caption, enforced in code; (2) small "AI" watermark on every image; (3) note in the account bio (manual). |
| Autonomy | Approval prompt before publishing during development; `--auto` for unattended runs. 1 post/day at **18:00** via Windows Task Scheduler. |
| Evaluation | No model comparison. Every run writes a log with a rating: steps, tool errors, format errors, latency, tokens/s, critic score(s), final status. |
| Secrets | Instagram token only in `.env` / environment variables. Never in code, config or git. |
| Repo | GitHub. Feature branches + PRs, nothing on `main` (see `CLAUDE.md`). |
| Draft review (added 2026-12-10) | Discord webhook as publish target (`[publish].targets`), first as stand-in for Instagram, later as review channel. URL only in `.env`. |

---

## 3. Verified facts (checked 2026-12-09 – re-verify details at implementation time)

**Basalt** (github.com/jesdga95/basalt)
- Local inference engine for NVIDIA Blackwell GPUs (sm_120) on Linux and **Windows 10 1903+ x64**.
- MoE experts that do not fit in VRAM are kept in system RAM.
- Server speaks the **OpenAI and Anthropic APIs**, listens on `127.0.0.1`; README example config uses port `8080`.
- Supports Qwen4-35B-A3B (pack on Hugging Face: `jesdga/Qwen4-35B-A3B-Basalt`) and Gemma 4.
- Qwen4 in Basalt supports **native tool calling** and **image input** (see `--vision` flag in `docs/models/qwen4-35b-a3b.md`).
- Docs explicitly cover 16 GB cards; **12 GB verified in M0 (2026-12-09): Qwen4 works** – 36 s model load, ~82 tok/s, 10.8 GiB peak VRAM, vision needs `"vision": "dynamic"`. Details: `docs/SETUP_BASALT.md`.
- Prebuilt Windows archives exist on the releases page; building needs VS 2022, CMake, Ninja, Python 3.12+.

**Instagram Platform**
- Instagram API with Instagram Login: host `graph.instagram.com`, no Facebook Page required.
- Publishing = 2 steps: `POST /<IG_ID>/media` (`image_url`, `caption`) → container id, then `POST /<IG_ID>/media_publish` (`creation_id`). Poll container `status_code` until `FINISHED`.
- Media is fetched by Meta via cURL → `image_url` must be **publicly reachable** at publish time.
- `GET /<IG_ID>/content_publishing_limit` shows rate-limit usage.
- Permissions: `instagram_business_basic`, `instagram_business_content_publish`.
- Use the latest Graph API version (configurable, do not hardcode deep in code).

**Image models**
- All major local image models are supported in `diffusers`. Z-Image Turbo is a distilled, fast model with low VRAM needs; SDXL (~7 GB FP16) is the robust fallback. Look up the exact Hugging Face model id and pipeline class for Z-Image Turbo when implementing.

---

## 4. Architecture

```
insta-agent/
├── CLAUDE.md
├── HANDOFF.md
├── README.md                 # setup + run instructions (English)
├── environment.yml           # conda env
├── config.example.toml       # copy to config.toml (gitignored)
├── .env.example              # IG_ACCESS_TOKEN, IG_USER_ID
├── main.py                   # CLI: run / approve / dry-run / report
├── harness/                  # generic, reusable – knows nothing about Instagram
│   ├── llm.py                # OpenAI-compatible client, retries, <think> stripping, usage stats
│   ├── tools.py              # tool registry: function + docstring -> JSON schema, safe execution
│   ├── agent.py              # agent loop: native tool calls + JSON fallback mode, max_steps,
│   │                         # approval gate for risky tools, JSONL trace
│   └── gpu.py                # Basalt process manager: start, health check, stop (phase switching)
├── insta_bot/                # the concrete agent
│   ├── prompts.py            # system prompts: planner, critic
│   ├── tools.py              # get_recent_posts, plan/save idea, save_draft, publish_post
│   ├── imagegen.py           # diffusers pipeline: load -> generate -> unload (free VRAM)
│   ├── postprocess.py        # 1080x1350 crop, "AI" watermark
│   ├── critic.py             # vision call to Qwen4, returns {score, reasons, improved_prompt}
│   ├── tunnel.py             # local static server for outbox + cloudflared quick tunnel
│   ├── instagram.py          # Graph API publisher (container -> poll -> publish)
│   └── pipeline.py           # orchestrates the phases (see below)
├── scripts/
│   └── run_daily.ps1         # entry point for Windows Task Scheduler
├── docs/
│   ├── SETUP_INSTAGRAM.md    # step-by-step: account, Meta app, token (for Tobias, manual)
│   ├── SETUP_BASALT.md       # install, model packs, verified flags for 12 GB
│   └── ARCHITECTURE.md       # how the harness works (for the presentation)
├── tests/                    # pytest, fully offline (mock LLM, mock image gen, mock Graph API)
└── output/                   # gitignored: images, drafts, outbox, history.json, traces, runs.csv
```

### Run flow (one post)

```
Phase 1  PLAN      [Basalt up]    Agent loop with tools:
                                   get_recent_posts -> choose new topic ->
                                   save_idea(topic, image_prompt, caption, hashtags)
Phase 2  GENERATE  [Basalt down]  gpu.stop_basalt() -> imagegen (load, generate, unload)
                                   -> postprocess (crop, watermark)
Phase 3  CRITIC    [Basalt up]    gpu.start_basalt() -> critic rates image + caption (vision)
                                   score >= 7 -> continue
                                   score <  7 -> improved prompt -> back to Phase 2 (max 2 retries)
                                   still < 7 after retries -> abort run, log "rejected"
Phase 4  PUBLISH                  save_draft (caption disclosure enforced) ->
                                   approval gate (unless --auto) ->
                                   start tunnel -> Graph API publish -> stop tunnel
Phase 5  REPORT                   append run record to output/runs.csv + print run report
```

The agent loop (harness) is used in Phase 1 and should stay generic. Phases 2–5 are orchestrated
by `pipeline.py`. Keep this split visible – it is a key point for the presentation
("agent decides *what*, deterministic pipeline does the heavy lifting").

### Guardrails (enforced in code, not in prompts)
- Caption ≤ 2200 chars, 3–8 hashtags (Instagram limits: 2200 chars / 30 hashtags), disclosure appended automatically.
- Watermark always applied before publishing.
- `max_steps` in agent loop, max 2 critic retries, timeouts for Basalt start / image gen / Graph API.
- Publish tool requires approval unless `--auto`.
- File tools restricted to `output/`.
- Tunnel serves only `output/outbox/` and is always shut down (try/finally).

### Run log ("Ergebnis-Log mit Wertung")
One row per run in `output/runs.csv` + full JSONL trace per run:
`timestamp, topic, status (published|rejected|failed|dry_run), critic_scores, retries, agent_steps,
tool_errors, format_errors, llm_calls, llm_seconds, tokens_per_s, imagegen_seconds,
basalt_restart_seconds, total_seconds, media_id`.

---

## 5. Milestones (create one GitHub issue per milestone, one branch + PR each)

Order matters. Deadline for M0–M5: ~2026-12-16. M6–M7 are nice-to-have.

**M0 – Spike: verify Basalt on 12 GB** (`spike/basalt-12gb`)
- Install Basalt on Windows, load Qwen4-35B-A3B pack, find working flags for 12 GB VRAM + 32 GB RAM.
- Verify: `/v1/models`, a chat completion, a native tool call, an image input (vision).
- Measure start time (cold start) and tokens/s. Same for Gemma 4 fallback.
- Output: `docs/SETUP_BASALT.md` with exact commands/flags and measured numbers.
- If Qwen4 does not work on 12 GB → stop and report to Tobias before continuing.

**M1 – Project skeleton + harness core** (`feat/harness-core`)
- Repo structure, `environment.yml`, config loading, `.gitignore`, `.env.example`.
- `harness/llm.py`, `harness/tools.py`, `harness/agent.py` with native + JSON mode, approval gate, trace.
- Offline tests with a scripted mock LLM.

**M2 – GPU phase switching** (`feat/gpu-manager`)
- `harness/gpu.py`: start Basalt as subprocess, wait for health check, stop cleanly (Windows), timeouts.
- Test with real Basalt on Giad; log restart duration.

**M3 – Image generation + post-processing** (`feat/imagegen`)
- `imagegen.py` with Z-Image Turbo (fallback SDXL via config), load → generate → unload, VRAM freed.
- `postprocess.py`: 1080×1350 (4:5) crop, "AI" watermark.

**M4 – Planner agent + critic + pipeline (dry run)** (`feat/pipeline`)
- `prompts.py`, `insta_bot/tools.py`, `critic.py`, `pipeline.py`, topic history.
- `python main.py --dry-run` produces a finished post in `output/outbox/` + run log entry.

**M5 – Instagram publishing** (`feat/instagram`)
- `docs/SETUP_INSTAGRAM.md` (step-by-step for Tobias: Creator account, Meta app, Instagram Login,
  permissions, long-lived token + refresh, IG user id).
- `tunnel.py` (cloudflared quick tunnel) + `instagram.py` (container → poll → publish).
- First real post with approval prompt.

**M6 – Scheduling** (`feat/scheduler`)
- `scripts/run_daily.ps1` + instructions to register a Task Scheduler task at 18:00 with `--auto`.

**M7 – Docs for the presentation** (`docs/architecture`)
- `docs/ARCHITECTURE.md`: diagram of the loop and phases, harness building blocks
  (model, prompt, tools, loop, guardrails, memory, observability), example trace, run-log stats.

---

## 6. Open risks
- ~~Qwen4-35B-A3B on 12 GB VRAM is undocumented~~ → verified in M0. New risk: system RAM is the bottleneck (experts spill to SSD when < ~20 GB RAM free).
- Basalt cold start: 36 s model load (Qwen4), 25 s (Gemma 4). `POST /unload` + `POST /load` on a running server may replace a full restart – measure in M2.
- Z-Image Turbo Windows/diffusers support and exact model id must be confirmed in M3.
- Meta app setup and token handling are manual steps for Tobias; the token expires and must be refreshed.

## 7. Reference
A rough concept prototype (`insta-agent.zip`, text-on-image posts, single-phase loop) exists from
the planning chat. Its `harness/` code (tool registry from docstrings, native + JSON tool modes,
approval gate, JSONL trace, run stats) may be reused as a starting point for M1.

---

## 8. Progress log

| Date | Milestone | Result |
|---|---|---|
| 2026-12-09 | Repo | Private repo `shineidev/insta-agent` created by Tobias; issues #1–#8 = M0–M7. |
| 2026-12-09 | M1 (#2) | Skeleton + harness core merged (PR #9): `harness/llm.py`, `tools.py`, `agent.py`, `trace.py`, `config.py`, `main.py check`, 26 offline tests. Based on the prototype harness. M0 and M1 ran in parallel (approved by Tobias). |
| 2026-12-09 | M0 (#1) | Basalt v0.7.2 on Giad: Qwen4-35B-A3B and Gemma 4 both pass chat, tool call, vision on 12 GB. Report: `docs/SETUP_BASALT.md`. Merged as PR #10. |
| 2026-12-09 | M2 (#3) | `harness/gpu.py`: unload/load phase switching, ~33 s per switch, ~10.7 GB VRAM free for images (measured on Giad). `main.py gpu-check`. |
| 2026-12-09 | M3 (#4) | Z-Image Turbo on Giad: `bnb_4bit` + model offload = 16 s/image, 6.8 GB peak VRAM; 8-bit unusable (>20 min). Fixes: `USE_HUB_KERNELS=NO` (no triton on Windows), torch pinned to cu128 build, Basalt log file. Python venv instead of conda on Giad. Details: `docs/SETUP_IMAGEGEN.md`. |
| 2026-12-09 | M4 (#5) | 3-role pipeline (Planner → Designer + vision critic → Publisher) dry run on Giad: "Sloth as Formula 1 pit crew chief", critic 6 → 7, status dry_run, 312 s total (LLM 69 s @ 43 tok/s, images 154 s, Basalt switching 89 s), 0 tool/format errors. Fixes: wait for Basalt `startup.state == ready` (503 on early /load), critic sees the raw image (watermark cost points). Vision enabled in Giad's `basalt_config.json` (backup kept). |
| 2026-12-09 | Rules | Merge rule: Claude merges only after asking Tobias about that specific PR (see `CLAUDE.md`). |
| 2026-12-10 | M6 (#7) | First scheduled run 18:00 on Giad: "Mallard security.", critic 5 → 7, published to Discord (`discord:1580632736970838108`), 615 s total (images 382 s, slower than daytime), exit code 0, model unloaded. Desktop ON/OFF/status shortcuts replaced by the console command `python main.py schedule [on|off|status|install|remove]`. |

### Agent roles (implemented in M4)
Tobias proposed multiple agent roles. Implemented: **Planner** (topic brainstorming, history check) →
**Designer** (image prompt, then rates the image via vision = critic step) → **Publisher** (caption + hashtags,
calls `publish_post` behind the approval gate; Graph API logic stays deterministic code). All roles run
sequentially on the same loaded Qwen4, each as its own `Agent` instance.

### 2026-12-10 – first real Discord post (#15)
Giad: `feat/instagram`, `.env` with `DISCORD_WEBHOOK_URL`, `[publish] targets = ["discord"]`. 73 tests green.
`main.py run --dry-run --auto`: "Raccoon as a forensic accountant auditing a tax file", critic 6 → 7, 313 s.
Draft posted to the Discord review channel after Tobias' OK (`discord:1580530961249210470`). Model unloaded.
Fixed `pip install -e .` (explicit packages in `pyproject.toml`).

### 2026-12-10 – content style (PR #16, merged)
- `run --brief "..."` steers the Planner. Planner now starts from a pun (idiom/word with a double meaning,
  then the scene that makes it literal). Caption = one punchline + short deadpan, academic over-explanation
  (3-5 sentences, prompt max 700 chars, hard limit 800 in `save_draft`). Style chosen by Tobias.
- Real runs posted to Discord: snail "snail mail" (critic 3→5→7, 507 s), goat "G.O.A.T." (8, 208 s).
- PR #14 (Discord + Instagram code) merged; issue #15 closed.

### Next
- M5 (#6): Discord works. Instagram real test still open. Instagram publishing – code ready; Tobias must do the manual steps in `docs/SETUP_INSTAGRAM.md`
  (Creator account, Meta app, token in `.env`, `winget install Cloudflare.cloudflared`).
- M6 (#7): Task Scheduler at 18:00 with `--auto`. M7 (#8): `docs/ARCHITECTURE.md` for the presentation.
