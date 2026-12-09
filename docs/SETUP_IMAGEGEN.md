# SETUP_IMAGEGEN – Z-Image Turbo on the RTX 5070 (M3)

Measured on Giad on 2026-12-09 (issue #4).

## Install (Windows, PowerShell)

Conda was not installed on Giad, so a venv was used (equivalent to `environment.yml`):

```powershell
py install 3.12
py -3.12 -m venv C:\AI\insta-agent\.venv
C:\AI\insta-agent\.venv\Scripts\pip install --index-url https://download.pytorch.org/whl/cu128 "torch==2.11.*"
C:\AI\insta-agent\.venv\Scripts\pip install openai pytest pillow diffusers transformers accelerate bitsandbytes
```

Check: `torch.cuda.is_available()` is `True` and a bf16 matmul runs on the RTX 5070 (sm_120).
Important: an unpinned `torch` with `--extra-index-url` installs the **CPU-only** wheel from PyPI.

Model: `Tongyi-MAI/Z-Image-Turbo`, downloaded by diffusers into the Hugging Face cache on first use
(32.9 GB download, 30.6 GB on disk: transformer 24.6 GB, text encoder ~8 GB, VAE 0.17 GB).

## Test

```powershell
python main.py image-check            # default prompt, seed 42
```

Unloads Qwen4, renders 1088×1360, crops/scales to 1080×1350, adds the "AI" watermark, reloads Qwen4.
Output: `output\image-check\final_42.jpg`.

## Results (1088×1360, 8 steps)

| Setting | Result |
|---|---|
| `bnb_8bit`, offload `model` | **unusable**: aborted after ~20 min, image not finished. GPU at 11.7 / 12.2 GB, bitsandbytes casts bf16→fp16 in every matmul (`MatMul8bitLt` warnings). |
| **`bnb_4bit`, offload `model`** | **works**: 16 s for 8 steps (~2 s/step), 93 s incl. model load/unload, 134 s for the whole check incl. Qwen4 reload (38 s). Peak VRAM 6.8 GB (text encoder), 5.4 GB while denoising, ~90 MiB shared memory (no spill). |
| `none` (bf16) | not possible: the transformer alone is ~12 GB. |
| SDXL fallback | not needed. |

Quality (seed 42, "pigeon as CEO in a board meeting"): photorealistic, sharp subject, natural depth of field,
believable faces and hands in the background, no major artifacts. The "CEO" part was weak (pigeon just stands
on the table) → the Designer prompt must describe the absurd action explicitly. Watermark clearly visible.

## Known issues and fixes

- **triton on Windows:** transformers 5 loads "Hub kernels" (liger) that need triton, which does not exist on
  Windows → `ModuleNotFoundError: No module named 'triton'`. `insta_bot/imagegen.py` sets
  `USE_HUB_KERNELS=NO` before importing transformers.
- **Basalt started by the harness** must not inherit the caller's console handles, otherwise it dies with the
  caller. `harness/gpu.py` now starts it with `stdin=DEVNULL` and logs to `[gpu].log_path`.
- Model load dominates the time (~75 s of 93 s). Keeping the pipeline in RAM between retries is a possible
  optimization later, not needed for one post per day.
