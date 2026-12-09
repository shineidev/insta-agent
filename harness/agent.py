"""The agent loop - the core of the harness.

    while step < max_steps:
        reply = model(messages)
        if reply wants tools: run them, append results, continue
        else: reply is the final answer

Two tool modes:
- native: the server supports OpenAI tool calling (reply.tool_calls)
- json:   fallback for models/servers without it; the model answers with one
          JSON object and the harness parses it itself

Guardrails live here, in code: max_steps, the approval gate for risky tools,
and optional `stop_tools` that end the loop once they succeeded.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .llm import LLMClient, ToolCall
from .tools import ToolRegistry, ToolResult
from .trace import Tracer

JSON_PROTOCOL = """

You can use these tools:
{tools}

Reply with EXACTLY ONE JSON object and nothing else:
- to call a tool:  {{"tool": "<name>", "args": {{...}}}}
- when finished:   {{"final": "<short summary>"}}
"""

FORMAT_HINT = 'Invalid format. Reply with exactly one JSON object: {"tool": ..., "args": {...}} or {"final": ...}.'
DECLINED = "error: the user declined this action. Do not retry it; stop and summarize."


@dataclass
class AgentConfig:
    """Behaviour of one agent."""

    system_prompt: str
    max_steps: int = 8
    tool_mode: str = "native"  # "native" or "json"
    auto_approve: bool = False  # True = approval gate is skipped (--auto)
    stop_tools: tuple[str, ...] = ()  # loop ends after one of these succeeded


@dataclass
class RunStats:
    """Counters for the run log."""

    steps: int = 0
    tool_calls: int = 0
    tool_errors: int = 0
    format_errors: int = 0
    approvals_declined: int = 0


@dataclass
class AgentResult:
    """What `Agent.run` returns."""

    final: str
    stop_reason: str  # "final_answer" | "stop_tool" | "max_steps"
    stats: RunStats
    last_tool_output: str | None = None
    messages: list[dict[str, Any]] = field(default_factory=list)

    @property
    def finished(self) -> bool:
        """True if the agent ended on its own (not cut off by max_steps)."""
        return self.stop_reason != "max_steps"


def ask_on_console(question: str) -> bool:
    """Default approval prompt: only an explicit 'y' allows the action."""
    return input(f"{question} [y/N] ").strip().lower() == "y"


class Agent:
    """A tool-using agent: LLM + tool registry + loop + guardrails + trace."""

    def __init__(
        self,
        llm: LLMClient,
        registry: ToolRegistry,
        config: AgentConfig,
        tracer: Tracer | None = None,
        approve: Callable[[str], bool] = ask_on_console,
        log: Callable[[str], None] = print,
    ) -> None:
        if config.tool_mode not in ("native", "json"):
            raise ValueError(f"tool_mode must be 'native' or 'json', not {config.tool_mode!r}")
        self.llm = llm
        self.registry = registry
        self.config = config
        self.tracer = tracer or Tracer()
        self.approve = approve
        self.log = log

    # ------------------------------------------------------------------ run
    def run(self, task: str) -> AgentResult:
        """Run the loop for one task and return the result with stats."""
        stats = RunStats()
        system = self.config.system_prompt
        if self.config.tool_mode == "json":
            system += JSON_PROTOCOL.format(tools=self.registry.describe_for_prompt())

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            {"role": "user", "content": task},
        ]
        self.tracer.log("task", task=task, mode=self.config.tool_mode)
        self._last_output: str | None = None
        self._stop_tool_hit = False

        for step in range(1, self.config.max_steps + 1):
            stats.steps = step
            if self.config.tool_mode == "native":
                final = self._native_step(messages, stats)
            else:
                final = self._json_step(messages, stats)

            if final is not None:
                self.tracer.log("final", step=step, text=final)
                return AgentResult(final, "final_answer", stats, self._last_output, messages)
            if self._stop_tool_hit:
                self.tracer.log("final", step=step, text="stop tool succeeded")
                return AgentResult(self._last_output or "", "stop_tool", stats, self._last_output, messages)

        self.tracer.log("stopped", reason="max_steps", max_steps=self.config.max_steps)
        return AgentResult(
            f"stopped: reached max_steps ({self.config.max_steps})", "max_steps", stats, self._last_output, messages
        )

    # ---------------------------------------------------------- native mode
    def _native_step(self, messages: list[dict[str, Any]], stats: RunStats) -> str | None:
        """One model call with native tool calling. Returns the final text or None."""
        reply = self.llm.chat(messages, tools=self.registry.schemas())
        self.tracer.log(
            "model",
            step=stats.steps,
            content=reply.content,
            tool_calls=[{"name": c.name, "args": c.arguments} for c in reply.tool_calls],
            seconds=round(reply.seconds, 2),
            completion_tokens=reply.completion_tokens,
        )

        if not reply.tool_calls:
            messages.append({"role": "assistant", "content": reply.content})
            return reply.content

        # The assistant message must carry the tool calls so the tool results can refer to them.
        messages.append(
            {
                "role": "assistant",
                "content": reply.content or None,
                "tool_calls": [_tool_call_message(c) for c in reply.tool_calls],
            }
        )
        for call in reply.tool_calls:
            if call.parse_error:
                stats.format_errors += 1
                output = f"error: {call.parse_error}"
                self.tracer.log("format_error", step=stats.steps, tool=call.name, raw=call.raw_arguments)
            else:
                output = self._run_tool(call.name, call.arguments, stats)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": output})
        return None

    # ------------------------------------------------------------ json mode
    def _json_step(self, messages: list[dict[str, Any]], stats: RunStats) -> str | None:
        """One model call in JSON fallback mode. Returns the final text or None."""
        reply = self.llm.chat(messages)
        messages.append({"role": "assistant", "content": reply.content})
        self.tracer.log(
            "model",
            step=stats.steps,
            content=reply.content,
            seconds=round(reply.seconds, 2),
            completion_tokens=reply.completion_tokens,
        )

        obj = extract_json(reply.content)
        if obj is None or not ({"tool", "final"} & obj.keys()):
            # Self-correction: tell the model what went wrong instead of crashing.
            stats.format_errors += 1
            self.tracer.log("format_error", step=stats.steps, raw=reply.content)
            messages.append({"role": "user", "content": FORMAT_HINT})
            return None
        if "final" in obj:
            return str(obj["final"])

        args = obj.get("args") or {}
        output = self._run_tool(str(obj["tool"]), args, stats)
        messages.append({"role": "user", "content": f"TOOL_RESULT {obj['tool']}: {output}"})
        return None

    # --------------------------------------------------------------- shared
    def _run_tool(self, name: str, args: dict[str, Any], stats: RunStats) -> str:
        """Approval gate + execution + bookkeeping for one tool call."""
        stats.tool_calls += 1
        tool = self.registry.get(name)
        self.log(f"  -> {name}({_short(args)})")

        # Permission layer: risky tools need a human "yes" unless auto mode is on.
        if tool and tool.requires_approval and not self.config.auto_approve:
            if not self.approve(f"Allow {name}({_short(args, 200)})?"):
                stats.approvals_declined += 1
                self.tracer.log("tool", step=stats.steps, name=name, args=args, ok=False, output=DECLINED)
                return DECLINED

        start = time.perf_counter()
        result: ToolResult = self.registry.execute(name, args)
        seconds = time.perf_counter() - start

        if not result.ok:
            stats.tool_errors += 1
        else:
            self._last_output = result.output
            if name in self.config.stop_tools:
                self._stop_tool_hit = True

        self.log(f"     {_short(result.output, 160)}")
        self.tracer.log(
            "tool", step=stats.steps, name=name, args=args, ok=result.ok, output=result.output, seconds=round(seconds, 3)
        )
        return result.output


def _tool_call_message(call: ToolCall) -> dict[str, Any]:
    """Re-encode a ToolCall the way the OpenAI API expects it in the history."""
    return {
        "id": call.id,
        "type": "function",
        "function": {"name": call.name, "arguments": call.raw_arguments or json.dumps(call.arguments)},
    }


def extract_json(text: str) -> dict[str, Any] | None:
    """Find the first valid JSON object in free text (models love extra prose and code fences)."""
    decoder = json.JSONDecoder()
    for i, char in enumerate(text):
        if char == "{":
            try:
                obj, _ = decoder.raw_decode(text[i:])
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                return obj
    return None


def _short(value: Any, limit: int = 80) -> str:
    """One-line preview for console logs."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = text.replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 3] + "..."
