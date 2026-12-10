"""End-to-end dry run with fake LLM, fake GPU and fake image model."""

import csv
import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from PIL import Image

from harness.llm import LLMClient
from insta_bot.pipeline import pick_caption_style, planner_task, Pipeline, PipelineConfig
from tests.fakes import FakeOpenAI, call, reply

GOOD_PROMPT = " ".join(["editorial photo of a pigeon in a suit chairing a board meeting"] * 3)
CAPTION_ARGS = {"caption": "Quarterly crumbs are up.", "hashtags": ["#absurd", "#pigeon", "#ceo"]}


class FakeGpu:
    def __init__(self):
        self.released = False
        self.events = []
        self.timings = []

    def start(self):
        self.events.append("start")
        return 0.0

    @contextmanager
    def gpu_released(self):
        self.released = True
        self.events.append("release")
        self.timings.append({"event": "release_gpu", "seconds": 2.0})
        try:
            yield
        finally:
            self.released = False
            self.events.append("acquire")
            self.timings.append({"event": "acquire_gpu", "seconds": 30.0})

    def restart_seconds(self):
        return 32.0

    def unload(self):
        self.events.append("unload")


def make_pipeline(tmp_path, script, **config):
    fake_llm = FakeOpenAI(script)
    gpu = FakeGpu()
    renders = []

    def render(prompt, raw_path, seed):
        assert gpu.released, "image generation must run while the GPU is released"
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1088, 1360), "gray").save(raw_path)
        renders.append((prompt, seed))
        return SimpleNamespace(seconds=4.0)

    pipeline = Pipeline(
        PipelineConfig(output_dir=tmp_path, seed=100, **config),
        LLMClient(client=fake_llm, model="m"),
        gpu,
        render,
        approve=lambda q: False,
        log=lambda line: None,
    )
    return pipeline, fake_llm, gpu, renders


def planning_script():
    return [
        call("get_recent_posts", {}),
        call("save_idea", {"topic": "pigeon as CEO in a board meeting", "concept": "A pigeon chairs the meeting."}),
        call("save_image_prompt", {"image_prompt": GOOD_PROMPT}),
    ]


def test_dry_run_with_one_critic_retry(tmp_path):
    script = planning_script() + [
        reply('{"score": 5, "reasons": "hands melted", "improved_prompt": "better prompt with no hands visible at all"}'),
        reply('```json\n{"score": 8, "reasons": "great", "improved_prompt": "same"}\n```'),
        call("save_draft", CAPTION_ARGS),
        call("publish_post", {}),
    ]
    pipeline, fake_llm, gpu, renders = make_pipeline(tmp_path, script)
    record = pipeline.run()

    assert record.status == "dry_run", record.error
    assert record.critic_scores == [5, 8] and record.retries == 1
    assert renders[1] == ("better prompt with no hands visible at all", 101)
    assert gpu.events == ["start", "release", "acquire", "release", "acquire"]
    assert record.basalt_restart_seconds == 64.0
    assert list((tmp_path / "outbox").glob("*.jpg"))
    assert json.loads((tmp_path / "history.json").read_text())[0]["status"] == "dry_run"
    rows = list(csv.DictReader((tmp_path / "runs.csv").open()))
    assert rows[0]["status"] == "dry_run" and rows[0]["critic_scores"] == "5 8"
    # The critic got the image as a data URL.
    critic_request = fake_llm.requests[3]["messages"][1]["content"][1]
    assert critic_request["image_url"]["url"].startswith("data:image/png;base64,")  # raw image, before watermark


def test_rejected_after_max_retries(tmp_path):
    low = '{"score": 3, "reasons": "bad", "improved_prompt": "another try with a much clearer subject"}'
    pipeline, *_ = make_pipeline(tmp_path, planning_script() + [reply(low)] * 3)
    record = pipeline.run()
    assert record.status == "rejected" and record.critic_scores == [3, 3, 3]
    assert not (tmp_path / "history.json").exists()
    assert not list((tmp_path / "outbox").glob("*.jpg"))


def test_failure_is_logged(tmp_path):
    pipeline, *_ = make_pipeline(tmp_path, [reply("I refuse to call tools.")])
    record = pipeline.run()
    assert record.status == "failed" and "planner did not save an idea" in record.error
    assert (tmp_path / "runs.csv").exists()


def test_real_publish_needs_approval(tmp_path):
    script = planning_script() + [
        reply('{"score": 9, "reasons": "ok", "improved_prompt": "x"}'),
        call("save_draft", CAPTION_ARGS),
        call("publish_post", {}),
        reply("The user declined."),
    ]
    published = []
    pipeline, fake_llm, *_ = make_pipeline(tmp_path, script, dry_run=False)
    pipeline.publish_fn = lambda image, caption: published.append(caption) or "media_1"
    record = pipeline.run()
    assert published == []  # approve() returned False
    assert record.status == "declined"


def test_brief_reaches_the_planner(tmp_path):
    script = planning_script() + [
        reply('{"score": 8, "reasons": "great", "improved_prompt": "same"}'),
        call("save_draft", CAPTION_ARGS),
        call("publish_post", {}),
    ]
    pipeline, fake_llm, *_ = make_pipeline(tmp_path, script, brief="a pun with a double meaning")
    assert pipeline.run().status == "dry_run"
    planner_task_message = fake_llm.requests[0]["messages"][1]["content"]
    assert "a pun with a double meaning" in planner_task_message


def test_planner_task_without_brief():
    assert planner_task("") == "Plan today's post."


def test_save_draft_rejects_too_long_caption(tmp_path):
    from insta_bot.tools import MAX_CAPTION_TEXT_CHARS, RunState, publisher_tools

    state = RunState(run_id="r1", output_dir=tmp_path, final_image=tmp_path / "img.jpg")
    registry = publisher_tools(state, lambda image, caption: "id", "simple")
    too_long = registry.execute("save_draft", {"caption": "x " * MAX_CAPTION_TEXT_CHARS["simple"], "hashtags": ["#a", "#b", "#c"]})
    assert not too_long.ok and "too long" in too_long.output
    ok = registry.execute("save_draft", {"caption": "Short and dry.", "hashtags": ["#a", "#b", "#c"]})
    assert ok.ok and state.caption.startswith("Short and dry.")


def test_caption_styles():
    import random

    from insta_bot import prompts

    assert "5-year-old" in prompts.publisher_prompt("simple")
    assert "academic" in prompts.publisher_prompt("professor")
    assert pick_caption_style("professor") == "professor"
    assert pick_caption_style("random", random.Random(1)) in prompts.CAPTION_STYLES
    with pytest.raises(ValueError):
        pick_caption_style("shakespeare")


def test_professor_style_allows_longer_captions(tmp_path):
    from insta_bot.tools import RunState, publisher_tools

    state = RunState(run_id="r1", output_dir=tmp_path, final_image=tmp_path / "img.jpg")
    text = "word " * 120  # 600 characters: too long for "simple", fine for "professor"
    assert not publisher_tools(state, lambda i, c: "id", "simple").execute("save_draft", {"caption": text, "hashtags": ["#a", "#b", "#c"]}).ok
    assert publisher_tools(state, lambda i, c: "id", "professor").execute("save_draft", {"caption": text, "hashtags": ["#a", "#b", "#c"]}).ok


def test_unload_after_frees_the_gpu(tmp_path):
    script = planning_script() + [
        reply('{"score": 8, "reasons": "great", "improved_prompt": "same"}'),
        call("save_draft", CAPTION_ARGS),
        call("publish_post", {}),
    ]
    pipeline, _, gpu, _ = make_pipeline(tmp_path, script, unload_after=True)
    assert pipeline.run().status == "dry_run"
    assert gpu.events[-1] == "unload"


def test_no_unload_by_default(tmp_path):
    pipeline, _, gpu, _ = make_pipeline(tmp_path, [reply("I refuse to call tools.")])
    pipeline.run()
    assert "unload" not in gpu.events
