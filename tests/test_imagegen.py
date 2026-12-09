"""Image generation tests with a fake diffusers pipeline (no torch, no GPU)."""

from types import SimpleNamespace

import pytest
from PIL import Image

from insta_bot.imagegen import ImageGenConfig, generate_image


class FakePipeline:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise RuntimeError("CUDA out of memory")
        return SimpleNamespace(images=[Image.new("RGB", (kwargs["width"], kwargs["height"]), "orange")])


def test_generate_loads_renders_and_unloads(tmp_path):
    pipe = FakePipeline()
    unloaded = []
    result = generate_image(
        "a pigeon as CEO", tmp_path / "raw.png", ImageGenConfig(), seed=7,
        loader=lambda cfg: pipe, unloader=lambda: unloaded.append(True),
    )
    assert result.path.exists() and result.seed == 7 and result.model == "z-image-turbo"
    call = pipe.calls[0]
    assert call["num_inference_steps"] == 8 and call["guidance_scale"] == 0.0
    assert (call["width"], call["height"]) == (1088, 1360)
    assert unloaded == [True]


def test_unload_happens_even_on_failure(tmp_path):
    unloaded = []
    with pytest.raises(RuntimeError, match="out of memory"):
        generate_image("x", tmp_path / "raw.png", ImageGenConfig(), seed=1,
                       loader=lambda cfg: FakePipeline(fail=True), unloader=lambda: unloaded.append(True))
    assert unloaded == [True]


def test_sdxl_preset_and_overrides(tmp_path):
    pipe = FakePipeline()
    config = ImageGenConfig.from_dict({"model": "sdxl", "steps": 20, "negative_prompt": "blurry", "unknown": 1})
    generate_image("x", tmp_path / "raw.png", config, seed=1, loader=lambda cfg: pipe, unloader=lambda: None)
    call = pipe.calls[0]
    assert call["num_inference_steps"] == 20 and call["guidance_scale"] == 6.0
    assert call["negative_prompt"] == "blurry"


def test_unknown_model_rejected():
    with pytest.raises(ValueError, match="unknown image model"):
        ImageGenConfig(model="dall-e").preset()
