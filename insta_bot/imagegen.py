"""Local image generation with diffusers: load -> generate -> unload.

The model only lives on the GPU for the few seconds it needs. `generate_image`
always unloads it again (try/finally), so Basalt can get its VRAM back.

Main model: Z-Image Turbo (`ZImagePipeline`, 8 steps, no CFG). Fallback: SDXL.
On a 12 GB card the bf16 Z-Image transformer (~12 GB) does not fit, so it is
quantized to 4 bit (bitsandbytes NF4) and the pipeline is offloaded to CPU
component by component (measured on Giad: 16 s per image, 6.8 GB peak VRAM). All of this is configurable in `[imagegen]`.
"""

from __future__ import annotations

import gc
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

# transformers 5 swaps in Hub kernels (liger) that need triton, which does not exist on Windows.
os.environ.setdefault("USE_HUB_KERNELS", "NO")

# Known models: which diffusers pipeline class to use and sensible defaults.
MODEL_PRESETS: dict[str, dict[str, Any]] = {
    "z-image-turbo": {
        "pipeline_class": "ZImagePipeline",
        "model_id": "Tongyi-MAI/Z-Image-Turbo",
        "steps": 8,
        "guidance_scale": 0.0,  # distilled model: classifier-free guidance off
        "quantize_components": ["transformer", "text_encoder"],
    },
    "sdxl": {
        "pipeline_class": "StableDiffusionXLPipeline",
        "model_id": "stabilityai/stable-diffusion-xl-base-1.0",
        "steps": 30,
        "guidance_scale": 6.0,
        "quantize_components": ["unet"],
    },
}


@dataclass
class ImageResult:
    """One generated image and how it was made (goes into the run log)."""

    path: Path
    prompt: str
    seed: int
    model: str
    seconds: float


@dataclass
class ImageGenConfig:
    """Settings from the `[imagegen]` config section."""

    model: str = "z-image-turbo"
    width: int = 1088  # 4:5, multiple of 16; postprocess scales to 1080x1350
    height: int = 1360
    steps: int | None = None  # None = preset default
    guidance_scale: float | None = None
    # bnb_4bit: 16 s per image on Giad. bnb_8bit was unusably slow (>20 min, bf16->fp16 casts
    # in every matmul), and "none" does not fit: the bf16 transformer alone is ~12 GB.
    quantization: str = "bnb_4bit"  # "none" | "bnb_8bit" | "bnb_4bit"
    offload: str = "model"  # "none" | "model" | "sequential"
    negative_prompt: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ImageGenConfig":
        """Build from a config dict, ignoring unknown keys."""
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def preset(self) -> dict[str, Any]:
        """The preset for the configured model."""
        if self.model not in MODEL_PRESETS:
            raise ValueError(f"unknown image model {self.model!r}, choose one of {list(MODEL_PRESETS)}")
        return MODEL_PRESETS[self.model]


def load_pipeline(config: ImageGenConfig) -> Any:
    """Load the diffusers pipeline onto the GPU according to the config (real hardware only)."""
    import diffusers  # heavy imports stay inside: tests and the LLM phases do not need torch
    import torch

    preset = config.preset()
    pipeline_cls = getattr(diffusers, preset["pipeline_class"])
    kwargs: dict[str, Any] = {"torch_dtype": torch.bfloat16 if config.model == "z-image-turbo" else torch.float16}

    if config.quantization != "none":
        from diffusers.quantizers import PipelineQuantizationConfig

        backend = {"bnb_8bit": "bitsandbytes_8bit", "bnb_4bit": "bitsandbytes_4bit"}[config.quantization]
        quant_kwargs: dict[str, Any] = {"load_in_8bit": True} if backend.endswith("8bit") else {
            "load_in_4bit": True,
            "bnb_4bit_quant_type": "nf4",
            "bnb_4bit_compute_dtype": torch.bfloat16,
        }
        kwargs["quantization_config"] = PipelineQuantizationConfig(
            quant_backend=backend, quant_kwargs=quant_kwargs, components_to_quantize=preset["quantize_components"]
        )

    pipe = pipeline_cls.from_pretrained(preset["model_id"], **kwargs)
    if config.offload == "model":
        pipe.enable_model_cpu_offload()  # one component on the GPU at a time
    elif config.offload == "sequential":
        pipe.enable_sequential_cpu_offload()  # lowest VRAM, much slower
    else:
        pipe.to("cuda")
    return pipe


def free_gpu_memory() -> None:
    """Release cached CUDA memory after the pipeline was deleted."""
    gc.collect()
    try:
        import torch
    except ImportError:
        return
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
        torch.cuda.ipc_collect()


def _make_generator(seed: int) -> Any:
    """Seeded torch generator for reproducible images (None if torch is missing, e.g. in tests)."""
    try:
        import torch
    except ImportError:
        return None
    return torch.Generator("cpu").manual_seed(seed)


def generate_image(
    prompt: str,
    out_path: str | Path,
    config: ImageGenConfig,
    seed: int,
    loader: Callable[[ImageGenConfig], Any] = load_pipeline,
    unloader: Callable[[], None] = free_gpu_memory,
) -> ImageResult:
    """Load the model, render one image to `out_path`, and always unload again."""
    preset = config.preset()
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    start = time.perf_counter()
    pipe = loader(config)
    try:
        call_kwargs: dict[str, Any] = {
            "prompt": prompt,
            "width": config.width,
            "height": config.height,
            "num_inference_steps": config.steps or preset["steps"],
            "guidance_scale": preset["guidance_scale"] if config.guidance_scale is None else config.guidance_scale,
            "generator": _make_generator(seed),
        }
        if config.negative_prompt and config.model == "sdxl":
            call_kwargs["negative_prompt"] = config.negative_prompt
        image = pipe(**call_kwargs).images[0]
        image.save(out_path)
    finally:
        del pipe
        unloader()
    return ImageResult(out_path, prompt, seed, config.model, time.perf_counter() - start)
