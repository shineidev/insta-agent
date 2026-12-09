# SETUP_BASALT – Basalt on a 12 GB RTX 5070 (M0 spike)

Measured on Giad on 2026-12-09 (issue #1). **Result: Qwen4-35B-A3B runs on 12 GB VRAM.** Chat, native
OpenAI tool calls (including the tool-result round trip) and base64 image input all work. Gemma 4 works as
fallback.

## Machine

| | |
|---|---|
| OS | Windows 11 Home 10.0.26300 x64 |
| GPU | RTX 5070, 12,227 MiB, driver 621.47, CUDA 13.5 toolkit |
| RAM | 31.9 GB (CPU has AVX2, no AVX-512) |

## Install

Basalt **v0.7.2**, source build in `C:\AI\basalt-main` (VS 2022 x64 + Ninja, `-DBASALT_MODELS=qwen4exp;gemma4`).
The prebuilt Windows release (0.7.x includes Qwen4) works as well.

```powershell
git clone https://github.com/jesdga95/basalt C:\AI\basalt-main
git -C C:\AI\basalt-main checkout v0.7.2
C:\AI\basalt-main\build-basalt.bat
C:\AI\basalt-main\.venv\Scripts\pip install -r C:\AI\basalt-main\requirements.txt
hf download jesdga/Qwen4-35B-A3B-Basalt Qwen4-35B-A3B-NVFP4.basalt --local-dir C:\AI\models
```

Model packs (in `C:\AI\models\`):

| Model | Pack | Size |
|---|---|---|
| Qwen4-35B-A3B (main) | `Qwen4-35B-A3B-NVFP4.basalt` from `jesdga/Qwen4-35B-A3B-Basalt` | 34.4 GB |
| Gemma 4 26B A4B (fallback) | `Gemma-4-26B-A4B-it-NVFP4-F8.basalt` from `jesdga/Gemma-4-Basalt` | 18.4 GB |

The MXFP8 pack (57.6 GiB) targets 96 GB cards and does not fit this PC.

## Config that fits 12 GB VRAM + 32 GB RAM

See [`basalt/basalt_config.example.json`](../basalt/basalt_config.example.json) (copy it next to `basalt.exe`).
Key settings for Qwen4:

```json
{ "alias": "Qwen4-35B-A3B", "model": "../models/Qwen4-35B-A3B-NVFP4.basalt", "gpu": "0",
  "max-context": 65536, "kv": "int8", "vision": "dynamic" }
```

Engine: `"vram-reserve-mib": 1024, "ram-reserve-mib": 4096`. Server: `127.0.0.1:8080`.
Equivalent CLI flags: `--kv int8 --max-context 65536 --vision dynamic`.

Start: `bin\basalt.exe serve --config basalt_config.json` (with CUDA on `PATH` and the venv active, as in
`start-basalt.bat`).

- **`"vision": "dynamic"` is required** for the critic. It borrows expert-cache slots only while an image is
  encoded, so it costs no permanent VRAM.
- No manual offload flag: Basalt places experts across VRAM, pinned RAM and SSD automatically.
- `--ple-io ram` is **not** used: RAM is already the bottleneck.

## Verification (Qwen4-35B-A3B)

| Test | Request | Result |
|---|---|---|
| `GET /v1/models` | – | `Qwen4-35B-A3B: loaded, input text,image` |
| Chat | "capital of Austria, one sentence" (German) | correct, 2.2 s; small wording glitch in German |
| Tool call | `tools=[get_weather(city, unit)]` | `finish_reason=tool_calls`, `get_weather({"city":"Graz","unit":"celsius"})`, 2.3 s |
| Tool result | assistant `tool_calls` + `role: tool` message | correct summary |
| Vision | 256×256 PNG as `data:image/png;base64,...` in `image_url` | shapes, colors, positions and text read correctly, 5.4 s |

## Measurements

| | Qwen4-35B-A3B | Gemma 4 26B A4B |
|---|---|---|
| Process start → `/v1/models` answers | 1.1 s | 1.1 s |
| Process start → model loaded (`/v1/status` `loaded=true`) | **36.2 s** | 25.5 s |
| ~350-token answer, decode | **82.5 tok/s** | 113.7 tok/s |
| ~350-token answer, end-to-end | 70.5 tok/s (4.96 s) | 97.2 tok/s (3.6 s) |
| Peak VRAM (whole GPU, desktop ≈ 1.4 GiB) | **10,824 MiB** / 12,227 | 10,458 MiB |
| System RAM used | 23.0 / 31.9 GiB | – |

Earlier runs with more free RAM measured 79–109 tok/s and ~3,000 tok/s prompt processing (16.7K-token prompt).

## Stopping cleanly (important for phase switching, M2)

1. `POST /unload` frees the VRAM in ~2 s (back to the ~1.4 GiB desktop baseline):
   ```powershell
   Invoke-RestMethod http://127.0.0.1:8080/unload -Method Post -ContentType 'application/json' -Body '{}'
   ```
2. Then end the process (Ctrl+C / close the console, or `Stop-Process`).

`POST /load` loads the model again in a running server. That means phase switching may not need a full
process restart: unload → generate image → load. M2 should measure both variants.

## Findings and risks

- **RAM is the limit, not VRAM.** With ~13.5 GiB free RAM at start, 8.2 GiB of experts were read from the SSD.
  Close the browser, Discord, Teams etc. before agent runs. 64 GB RAM would keep all experts off the SSD.
- **Phase switching budget:** ~36 s Qwen4 load + ~2 s unload per switch.
- **German quality of Qwen4** has small slips. Not relevant for English captions, but keep prompts in English.
- Expected startup warnings: no AVX-512 (AVX2 path used); "model larger than free VRAM + RAM: rest is read from SSD".
- Default config on Giad (`basalt_config.json`, started by `start-basalt.bat`) did not have vision enabled on
  2026-12-09 – add `"vision": "dynamic"` to the Qwen4 entry.

## Phase switching (M2, measured 2026-12-09)

`harness/gpu.py` with `switch_mode = "unload"` against the running server on 8080:

```powershell
python main.py gpu-check --cycles 2
```

| | cycle 1 | cycle 2 |
|---|---|---|
| release (`POST /unload` + wait for free VRAM) | 2.0 s | 2.8 s |
| acquire (`POST /load` until loaded) | 31.0 s | 30.0 s |
| **total per switch** | **33.0 s** | **32.7 s** |

VRAM loaded: ~10.6–10.9 GiB. Unloaded: ~1.45 GiB (desktop only) → **~10.7 GB free for the image model.**

API details verified on Basalt 0.7.2:
- `GET /v1/status` has a top-level boolean `loaded` and `machine.gpu.used_mib`.
- `POST /unload` (body `{}`) → `{"status":"unloaded"}` after ~3 s. `loaded` turns false ~1 s *before* the VRAM
  is released (4.7 GB → 1.4 GB), so the manager also waits for `used_mib < free_vram_mib`.
- `POST /load` (body `{"model": "Qwen4-35B-A3B"}`) is **synchronous**: it answers after the model is loaded (~29 s).
- `auto_load: true`: a chat request during the image phase would probably reload the model. Nothing may call the
  LLM inside `gpu_released()`. `/v1/models` and `/v1/status` do not trigger a load.

The `restart` mode is implemented as fallback but not needed: unload frees everything except the desktop's VRAM.
