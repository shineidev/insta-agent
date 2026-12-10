"""The run pipeline: agents decide *what*, deterministic code does the heavy lifting.

Phase 1  PLAN      [LLM]   Planner agent  -> topic + concept
                           Designer agent -> image prompt
Phase 2  GENERATE  [GPU]   Basalt unloaded -> image model -> watermark
Phase 3  CRITIC    [LLM]   Designer reviews the image (vision), score < threshold -> back to 2
Phase 4  PUBLISH   [LLM]   Publisher agent -> caption (guardrails) -> publish_post (approval gate)
Phase 5  REPORT            runs.csv row + JSONL trace
"""

from __future__ import annotations

import csv
import random
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Protocol

from harness.agent import Agent, AgentConfig, AgentResult, ask_on_console
from harness.llm import LLMClient
from harness.trace import Tracer

from . import prompts
from .critic import review_image
from .history import History
from .postprocess import finalize_image
from .tools import PublishFn, RunState, designer_tools, planner_tools, publisher_tools

RUN_LOG_FIELDS = [
    "timestamp", "run_id", "topic", "status", "critic_scores", "retries", "agent_steps", "tool_errors",
    "format_errors", "llm_calls", "llm_seconds", "tokens_per_s", "imagegen_seconds", "basalt_restart_seconds",
    "total_seconds", "media_id", "error",
]

RenderFn = Callable[[str, Path, int], Any]  # (prompt, raw_path, seed) -> object with .seconds


class GpuSwitch(Protocol):
    """What the pipeline needs from harness.gpu.BasaltManager (a fake in tests)."""

    def start(self) -> float: ...
    def gpu_released(self) -> Any: ...
    def restart_seconds(self) -> float: ...


@dataclass
class PipelineConfig:
    """Pipeline settings (from the `[pipeline]` and `[agent]` config sections)."""

    output_dir: Path
    tool_mode: str = "native"
    max_steps: int = 8
    min_score: int = 7
    max_retries: int = 2
    dry_run: bool = True
    auto: bool = False
    seed: int | None = None
    brief: str = ""
    caption_style: str = "simple"
    unload_after: bool = False  # free the GPU after the run (scheduled runs, Basalt keeps running)  # "simple" | "professor" | "random" (see prompts.CAPTION_STYLES)  # optional direction from the owner for this run, e.g. "a pun / double meaning"


def pick_caption_style(setting: str, rng: random.Random | None = None) -> str:
    """Resolve the configured caption style; "random" picks one of prompts.CAPTION_STYLES."""
    if setting == "random":
        return (rng or random).choice(sorted(prompts.CAPTION_STYLES))
    if setting not in prompts.CAPTION_STYLES:
        raise ValueError(f"unknown caption_style {setting!r}")
    return setting


def planner_task(brief: str = "") -> str:
    """Task text for the Planner; an optional owner brief steers the idea (the rules still apply)."""
    task = "Plan today's post."
    if brief.strip():
        task += f"\nDirection from the account owner for this post: {brief.strip()}"
    return task


@dataclass
class RunRecord:
    """One row of output/runs.csv."""

    timestamp: str
    run_id: str
    topic: str = ""
    status: str = "failed"  # published | dry_run | rejected | declined | failed
    critic_scores: list[int] = field(default_factory=list)
    retries: int = 0
    agent_steps: int = 0
    tool_errors: int = 0
    format_errors: int = 0
    llm_calls: int = 0
    llm_seconds: float = 0.0
    tokens_per_s: float = 0.0
    imagegen_seconds: float = 0.0
    basalt_restart_seconds: float = 0.0
    total_seconds: float = 0.0
    media_id: str = ""
    error: str = ""

    def add_agent(self, result: AgentResult) -> None:
        """Sum up the stats of one agent run."""
        self.agent_steps += result.stats.steps
        self.tool_errors += result.stats.tool_errors
        self.format_errors += result.stats.format_errors


def dry_run_publish(image_path: Path, caption: str) -> str:
    """Stand-in for the Instagram publisher: nothing leaves the machine."""
    return "dry_run"


class Pipeline:
    """Runs one post from idea to (dry-run) publication."""

    def __init__(
        self,
        config: PipelineConfig,
        llm: LLMClient,
        gpu: GpuSwitch,
        render: RenderFn,
        publish_fn: PublishFn = dry_run_publish,
        approve: Callable[[str], bool] = ask_on_console,
        log: Callable[[str], None] = print,
    ) -> None:
        self.config = config
        self.llm = llm
        self.gpu = gpu
        self.render = render
        self.publish_fn = dry_run_publish if config.dry_run else publish_fn
        self.approve = approve
        self.log = log
        self.out = Path(config.output_dir)
        self.history = History(self.out / "history.json")

    # ------------------------------------------------------------------ run
    def run(self) -> RunRecord:
        """Execute all phases; always writes a run-log row, also on failure."""
        start = time.perf_counter()
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        record = RunRecord(timestamp=datetime.now().isoformat(timespec="seconds"), run_id=run_id)
        state = RunState(run_id=run_id, output_dir=self.out)
        tracer = Tracer(self.out / "traces" / f"{run_id}.jsonl")
        tracer.log("run_start", run_id=run_id, dry_run=self.config.dry_run, auto=self.config.auto)

        try:
            self.gpu.start()
            if self._plan(state, record, tracer) and self._create_image(state, record, tracer):
                self._publish(state, record, tracer)
        except Exception as error:  # noqa: BLE001 - a failed run must still be logged
            record.status, record.error = "failed", f"{type(error).__name__}: {error}"
            tracer.log("error", error=record.error)

        record.topic = state.topic or ""
        record.critic_scores = state.critic_scores
        record.media_id = state.media_id or ""
        stats = self.llm.stats
        record.llm_calls, record.llm_seconds = stats.calls, round(stats.seconds, 2)
        record.tokens_per_s = round(stats.tokens_per_second, 1)
        record.basalt_restart_seconds = round(self._restart_total(), 2)
        record.total_seconds = round(time.perf_counter() - start, 2)
        if record.status in ("published", "dry_run") and state.topic:
            self.history.add(state.topic, record.status, run_id=run_id, media_id=record.media_id)
        self._append_run_log(record)
        tracer.log("run_end", **asdict(record))
        self._print_report(record)
        if self.config.unload_after:
            self._unload_model(tracer)
        return record

    def _unload_model(self, tracer: Tracer) -> None:
        """Unload the LLM so the GPU is free again; a failure here must not change the run result."""
        try:
            self.gpu.unload()
            self.log("      model unloaded (GPU free)")
            tracer.log("unload_after", ok=True)
        except Exception as error:  # noqa: BLE001 - best effort, the post is already done
            self.log(f"      could not unload the model: {error}")
            tracer.log("unload_after", ok=False, error=str(error))

    # -------------------------------------------------------------- phases
    def _agent(self, system_prompt: str, registry: Any, stop_tool: str, tracer: Tracer, auto: bool) -> Agent:
        config = AgentConfig(
            system_prompt=system_prompt,
            max_steps=self.config.max_steps,
            tool_mode=self.config.tool_mode,
            auto_approve=auto,
            stop_tools=(stop_tool,),
        )
        return Agent(self.llm, registry, config, tracer=tracer, approve=self.approve, log=self.log)

    def _plan(self, state: RunState, record: RunRecord, tracer: Tracer) -> bool:
        """Phase 1: Planner picks the idea, Designer writes the image prompt."""
        self.log("[1/5] PLAN - planner")
        planner = self._agent(prompts.PLANNER, planner_tools(state, self.history), "save_idea", tracer, auto=True)
        record.add_agent(planner.run(planner_task(self.config.brief)))
        if not state.topic:
            raise RuntimeError("planner did not save an idea")

        self.log(f"      idea: {state.topic}")
        self.log("[1/5] PLAN - designer")
        designer = self._agent(prompts.DESIGNER, designer_tools(state), "save_image_prompt", tracer, auto=True)
        record.add_agent(designer.run(f"Idea: {state.topic}\nConcept: {state.concept}"))
        if not state.image_prompt:
            raise RuntimeError("designer did not save an image prompt")
        return True

    def _create_image(self, state: RunState, record: RunRecord, tracer: Tracer) -> bool:
        """Phases 2+3: generate, watermark, review; retry with the improved prompt."""
        assert state.image_prompt is not None and state.topic is not None
        prompt = state.image_prompt
        base_seed = self.config.seed if self.config.seed is not None else int(time.time()) % 1_000_000

        for attempt in range(self.config.max_retries + 1):
            record.retries = attempt
            self.log(f"[2/5] GENERATE (attempt {attempt + 1})")
            raw_path = self.out / "images" / f"{state.run_id}_{attempt}_raw.png"
            # The LLM must not be called inside this block: Basalt would load the model again.
            with self.gpu.gpu_released():
                result = self.render(prompt, raw_path, base_seed + attempt)
            record.imagegen_seconds = round(record.imagegen_seconds + float(getattr(result, "seconds", 0.0)), 2)  # avoid float noise in runs.csv
            tracer.log("image", attempt=attempt, prompt=prompt, path=str(raw_path))

            self.log("[3/5] CRITIC")
            # The critic sees the raw image: our own "AI" watermark must not cost points.
            review = review_image(self.llm, raw_path, state.topic, prompt)
            state.critic_scores.append(review.score)
            record.format_errors += int(review.format_error)
            tracer.log("critic", attempt=attempt, score=review.score, reasons=review.reasons)
            self.log(f"      score {review.score}/10 - {review.reasons}")

            if review.score >= self.config.min_score:
                state.image_prompt = prompt
                # Crop + watermark happen only for the approved image, right before it goes to the outbox.
                state.final_image = finalize_image(raw_path, self.out / "outbox" / f"{state.run_id}.jpg")
                return True
            prompt = review.improved_prompt

        record.status = "rejected"
        self.log(f"      rejected after {self.config.max_retries + 1} attempts")
        return False

    def _publish(self, state: RunState, record: RunRecord, tracer: Tracer) -> None:
        """Phase 4: Publisher writes the caption and calls publish_post (approval gate)."""
        self.log("[4/5] PUBLISH" + (" (dry run)" if self.config.dry_run else ""))
        # Dry runs publish nothing, so they need no approval.
        auto = self.config.auto or self.config.dry_run
        style = pick_caption_style(self.config.caption_style)
        self.log(f"      caption style: {style}")
        tracer.log("caption_style", style=style)
        publisher = self._agent(prompts.publisher_prompt(style), publisher_tools(state, self.publish_fn, style), "publish_post", tracer, auto)
        result = publisher.run(f"Idea: {state.topic}\nConcept: {state.concept}\nImage prompt: {state.image_prompt}")
        record.add_agent(result)

        if state.media_id:
            record.status = "dry_run" if self.config.dry_run else "published"
        elif result.stats.approvals_declined:
            record.status = "declined"
        else:
            raise RuntimeError(f"publisher did not publish ({result.stop_reason}): {result.final[:200]}")

    # -------------------------------------------------------------- report
    def _restart_total(self) -> float:
        timings = getattr(self.gpu, "timings", [])
        return sum(t["seconds"] for t in timings if t["event"] in ("release_gpu", "acquire_gpu"))

    def _append_run_log(self, record: RunRecord) -> None:
        path = self.out / "runs.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        new_file = not path.exists()
        row = asdict(record)
        row["critic_scores"] = " ".join(str(s) for s in record.critic_scores)
        with path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=RUN_LOG_FIELDS)
            if new_file:
                writer.writeheader()
            writer.writerow(row)

    def _print_report(self, record: RunRecord) -> None:
        self.log("[5/5] REPORT")
        for key in RUN_LOG_FIELDS:
            value = getattr(record, key)
            if value not in ("", [], None):
                self.log(f"      {key:<22} {value}")
