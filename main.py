"""insta-agent command line.

    python main.py check              # is Basalt reachable? chat + native tool call smoke test
    python main.py run --dry-run      # (M4) full pipeline without publishing
    python main.py run [--auto]       # (M5) full pipeline with publishing
"""

from __future__ import annotations

import argparse
import sys

from harness.agent import Agent, AgentConfig
from harness.config import load_config, load_dotenv_file
from harness.llm import LLMClient
from harness.tools import ToolRegistry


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


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and dispatch to a command."""
    parser = argparse.ArgumentParser(prog="insta-agent")
    parser.add_argument("--config", default="config.toml", help="path to config.toml")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="smoke test the LLM server (Basalt must be running)")
    run = sub.add_parser("run", help="create (and publish) one post")
    run.add_argument("--dry-run", action="store_true", help="do everything except publishing")
    run.add_argument("--auto", action="store_true", help="skip the approval prompt (unattended runs)")
    args = parser.parse_args(argv)

    load_dotenv_file()
    config = load_config(args.config)

    if args.command == "check":
        return check(config)
    print("The 'run' command arrives with milestone M4 (pipeline).", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
