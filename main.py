"""insta-agent command line.

    python main.py check              # is Basalt reachable? chat + native tool call smoke test
    python main.py gpu-check          # measure one GPU phase switch (release + acquire)
    python main.py image-check "..."  # release GPU, render one image, watermark it, bring the LLM back
    python main.py run --dry-run      # full pipeline without publishing
    python main.py run [--auto]       # full pipeline with publishing (approval prompt unless --auto)
    python main.py ig-check           # Instagram token + publishing quota
    python main.py stats              # summary of all runs (output/runs.csv)
    python main.py schedule [on|off|status|install|remove]   # daily run at 18:00 (Windows)
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from harness.agent import Agent, AgentConfig
from harness.config import load_config, load_dotenv_file, require_env
from harness.gpu import BasaltManager
from harness.llm import LLMClient
from harness.tools import ToolRegistry

if TYPE_CHECKING:
    from insta_bot.instagram import InstagramClient


def check(config: dict) -> int:
    """Smoke test against the running LLM server: list models, chat, one native tool call."""
    llm = LLMClient.from_config(config["llm"])
    models = [m.id for m in llm.client.models.list().data]
    print(f"models: {models}")

    answer = llm.chat([{"role": "user", "content": "Reply with exactly: pong"}])
    print(f"chat:   {answer.content!r} ({answer.seconds:.1f}s)")

    registry = ToolRegistry()

    @registry.register()
    def add(a: int, b: int) -> int:
        """Add two integers.

        Args:
            a: first number
            b: second number
        """
        return a + b

    agent = Agent(llm, registry, AgentConfig("Use the add tool to compute sums.", max_steps=4, tool_mode=config["agent"]["mode"]))
    result = agent.run("What is 17 + 25?")
    print(f"agent:  {result.final!r} (stop={result.stop_reason}, tool_calls={result.stats.tool_calls})")
    print(f"stats:  {llm.stats.as_dict()}")
    return 0 if result.stats.tool_calls >= 1 and result.finished else 1


def gpu_check(config: dict, cycles: int) -> int:
    """Measure GPU phase switching on the real machine: start, then release + acquire `cycles` times."""
    manager = BasaltManager.from_config(config["gpu"], model=config["llm"]["model"])
    print(f"start:   {manager.start():.1f}s (switch_mode={manager.switch_mode})")
    for cycle in range(1, cycles + 1):
        released = manager.release_gpu()
        acquired = manager.acquire_gpu()
        print(f"cycle {cycle}: release {released:.1f}s, acquire {acquired:.1f}s, total {released + acquired:.1f}s")
    return 0


def image_check(config: dict, prompt: str, seed: int) -> int:
    """Real-hardware test of phase 2: free the GPU, generate + post-process one image, reload the LLM."""
    from insta_bot.imagegen import ImageGenConfig, generate_image
    from insta_bot.postprocess import finalize_image

    out_dir = Path(config["paths"]["output_dir"]) / "image-check"
    manager = BasaltManager.from_config(config["gpu"], model=config["llm"]["model"])
    image_config = ImageGenConfig.from_dict(config["imagegen"])
    with manager.gpu_released():
        result = generate_image(prompt, out_dir / f"raw_{seed}.png", image_config, seed)
    final = finalize_image(result.path, out_dir / f"final_{seed}.jpg")
    print(f"image:   {final} ({result.model}, {result.seconds:.1f}s incl. load/unload)")
    print(f"gpu:     {manager.timings}")
    return 0


def make_instagram_client(config: dict) -> "InstagramClient":
    """Graph API client; the token is read only from the environment (.env)."""
    from insta_bot.instagram import InstagramClient

    return InstagramClient(
        user_id=require_env("IG_USER_ID"),
        access_token=require_env("IG_ACCESS_TOKEN"),
        api_version=config["instagram"]["api_version"],
    )


def make_instagram_publisher(config: dict) -> Callable[[Path, str], str]:
    """Instagram: tunnel up -> Graph API publish -> tunnel down."""
    from insta_bot.tunnel import publish_via_tunnel

    client = make_instagram_client(config)
    cloudflared = config["instagram"]["cloudflared"]

    def publish(image_path: Path, caption: str) -> str:
        return publish_via_tunnel(lambda url: client.publish_image(url, caption), image_path, cloudflared=cloudflared)

    return publish


def make_discord_publisher(config: dict) -> Callable[[Path, str], str]:
    """Discord: post image + caption to a channel via webhook (review / staging)."""
    from insta_bot.discord import DiscordWebhook

    webhook = DiscordWebhook(require_env("DISCORD_WEBHOOK_URL"), username=config["discord"]["username"])
    return webhook.publish


def make_publisher(config: dict) -> Callable[[Path, str], str]:
    """publish_fn for the pipeline: posts to every target in [publish].targets, in order."""
    factories = {"discord": make_discord_publisher, "instagram": make_instagram_publisher}
    targets = config["publish"]["targets"]
    unknown = [t for t in targets if t not in factories]
    if not targets or unknown:
        raise ValueError(f"[publish].targets must be a non-empty subset of {list(factories)}, got {targets}")
    publishers = [factories[target](config) for target in targets]  # fails early if a secret is missing

    def publish(image_path: Path, caption: str) -> str:
        return " ".join(publisher(image_path, caption) for publisher in publishers)

    return publish


def ig_check(config: dict, refresh: bool) -> int:
    """Check the Instagram token: account info and publishing quota; optionally refresh the token."""
    client = make_instagram_client(config)
    me = client.account_info()
    print(f"account: @{me.get('username')} ({me.get('account_type')}), id {me.get('user_id')}")
    print(f"quota:   {client.publishing_quota()}")
    if refresh:
        answer = client.refresh_token()
        print(f"new token valid for {int(answer.get('expires_in', 0)) // 86400} days - put it into .env:")
        print(answer.get("access_token"))
    return 0


def run(config: dict, dry_run: bool, auto: bool, brief: str = "", unload_after: bool = False) -> int:
    """Create one post: plan -> generate -> critic -> publish -> report."""
    from insta_bot.imagegen import ImageGenConfig, generate_image
    from insta_bot.pipeline import Pipeline, PipelineConfig, dry_run_publish

    image_config = ImageGenConfig.from_dict(config["imagegen"])
    pipeline_cfg = config["pipeline"]
    pipeline = Pipeline(
        PipelineConfig(
            output_dir=Path(config["paths"]["output_dir"]),
            tool_mode=config["agent"]["mode"],
            max_steps=config["agent"]["max_steps"],
            min_score=pipeline_cfg["min_score"],
            max_retries=pipeline_cfg["max_retries"],
            dry_run=dry_run,
            auto=auto or config["agent"]["auto_approve"],
            brief=brief,
            unload_after=unload_after,
            caption_style=pipeline_cfg.get("caption_style", "simple"),
        ),
        llm=LLMClient.from_config(config["llm"]),
        gpu=BasaltManager.from_config(config["gpu"], model=config["llm"]["model"]),
        render=lambda prompt, path, seed: generate_image(prompt, path, image_config, seed),
        publish_fn=dry_run_publish if dry_run else make_publisher(config),
    )
    record = pipeline.run()
    return 0 if record.status in ("published", "dry_run") else 1


def stats(config: dict, last: int) -> int:
    """Print a summary of output/runs.csv (no GPU, no network)."""
    from insta_bot.stats import format_report, read_runs

    print(format_report(read_runs(Path(config["paths"]["output_dir"]) / "runs.csv"), last=last))
    return 0


SCHEDULER_SCRIPT = Path(__file__).resolve().parent / "scripts" / "scheduler.ps1"


def schedule_command(action: str, time: str | None = None) -> list[str]:
    """Build the PowerShell call for scripts/scheduler.ps1 (Windows Task Scheduler)."""
    command = [
        "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", str(SCHEDULER_SCRIPT), action,
    ]
    if time:
        command += ["-Time", time]
    return command


def schedule(action: str, time: str | None = None) -> int:
    """Turn the daily run on/off or show its status.

    The logic lives in scheduler.ps1 (Task Scheduler is PowerShell-only); this wrapper exists so
    every command of the project is started the same way: python main.py <command>.
    """
    if sys.platform != "win32":
        print("schedule only works on Windows (Task Scheduler).")
        return 1
    return subprocess.run(schedule_command(action, time)).returncode


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and dispatch to a command."""
    parser = argparse.ArgumentParser(prog="insta-agent")
    parser.add_argument("--config", default="config.toml", help="path to config.toml")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="smoke test the LLM server (Basalt must be running)")
    gpu = sub.add_parser("gpu-check", help="measure GPU phase switching with the real Basalt")
    gpu.add_argument("--cycles", type=int, default=2)
    image = sub.add_parser("image-check", help="generate one test image with phase switching")
    image.add_argument("prompt", nargs="?", default="hyperrealistic photo of a pigeon as CEO in a board meeting")
    image.add_argument("--seed", type=int, default=42)
    ig = sub.add_parser("ig-check", help="check the Instagram token and publishing quota")
    ig.add_argument("--refresh-token", action="store_true", help="extend the long-lived token by 60 days")
    stats_parser = sub.add_parser("stats", help="summary of all runs (output/runs.csv)")
    stats_parser.add_argument("--last", type=int, default=10, help="how many recent runs to list")
    sched = sub.add_parser("schedule", help="daily run at 18:00: status / on / off / install / remove")
    sched.add_argument("action", nargs="?", default="status",
                       choices=["status", "on", "off", "install", "remove"])
    sched.add_argument("--time", help="HH:MM for install, default 18:00")
    run_parser = sub.add_parser("run", help="create (and publish) one post")
    run_parser.add_argument("--dry-run", action="store_true", help="do everything except publishing")
    run_parser.add_argument("--auto", action="store_true", help="skip the approval prompt (unattended runs)")
    run_parser.add_argument("--unload-after", action="store_true", help="unload the LLM after the run (frees the GPU)")
    run_parser.add_argument("--brief", default="", help='optional direction for the planner, e.g. "a pun"')
    args = parser.parse_args(argv)

    if args.command == "schedule":  # needs no config or secrets
        return schedule(args.action, args.time)

    load_dotenv_file()
    config = load_config(args.config)

    if args.command == "check":
        return check(config)
    if args.command == "gpu-check":
        return gpu_check(config, args.cycles)
    if args.command == "image-check":
        return image_check(config, args.prompt, args.seed)
    if args.command == "stats":
        return stats(config, args.last)
    if args.command == "ig-check":
        return ig_check(config, args.refresh_token)
    return run(config, args.dry_run, args.auto, args.brief, args.unload_after)


if __name__ == "__main__":
    sys.exit(main())
