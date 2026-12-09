"""Thin wrapper around an OpenAI-compatible chat API (Basalt serves one locally).

Responsibilities:
- send chat requests (optionally with tool schemas),
- retry transient failures with backoff,
- strip <think>...</think> reasoning blocks from the visible answer,
- collect usage stats (calls, seconds, tokens, tokens/s) for the run log.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
# A reply can also be cut off before </think> (e.g. max_tokens hit) - drop the open block too.
OPEN_THINK_RE = re.compile(r"<think>.*\Z", re.DOTALL | re.IGNORECASE)


def strip_think(text: str | None) -> str:
    """Remove <think> reasoning blocks and surrounding whitespace from model output."""
    if not text:
        return ""
    text = THINK_RE.sub("", text)
    text = OPEN_THINK_RE.sub("", text)
    return text.strip()


@dataclass
class ToolCall:
    """One tool call requested by the model."""

    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str = ""
    parse_error: str | None = None  # set when the model sent invalid JSON arguments


@dataclass
class LLMResponse:
    """The parts of a chat completion the agent loop cares about."""

    content: str
    tool_calls: list[ToolCall]
    prompt_tokens: int
    completion_tokens: int
    seconds: float
    raw_content: str = ""


@dataclass
class UsageStats:
    """Accumulated LLM usage for one run."""

    calls: int = 0
    seconds: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    failed_attempts: int = 0

    @property
    def tokens_per_second(self) -> float:
        """Completion tokens per second of LLM wall time (0 if nothing was measured)."""
        return self.completion_tokens / self.seconds if self.seconds > 0 else 0.0

    def as_dict(self) -> dict[str, Any]:
        """Flat dict for logs and reports."""
        return {
            "llm_calls": self.calls,
            "llm_seconds": round(self.seconds, 2),
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "tokens_per_s": round(self.tokens_per_second, 1),
            "llm_failed_attempts": self.failed_attempts,
        }


@dataclass
class LLMClient:
    """Chat client for an OpenAI-compatible server.

    `client` is anything with `client.chat.completions.create(...)`, normally
    `openai.OpenAI`. Tests pass a scripted fake instead, so no server is needed.
    """

    client: Any
    model: str
    temperature: float = 0.8
    max_tokens: int = 2048
    max_retries: int = 3
    retry_base_delay: float = 1.0
    sleep: Callable[[float], None] = time.sleep
    stats: UsageStats = field(default_factory=UsageStats)

    @classmethod
    def from_config(cls, llm_config: dict[str, Any]) -> "LLMClient":
        """Build a client for the real server from the `[llm]` config section."""
        from openai import OpenAI  # imported lazily so tests do not need a server

        client = OpenAI(
            base_url=llm_config["base_url"],
            api_key=llm_config["api_key"],
            timeout=llm_config["timeout_seconds"],
            max_retries=0,  # retries are handled here, so they show up in our stats
        )
        return cls(
            client=client,
            model=llm_config["model"],
            temperature=llm_config["temperature"],
            max_tokens=llm_config["max_tokens"],
            max_retries=llm_config["max_retries"],
        )

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> LLMResponse:
        """Send one chat request and return the parsed response.

        Retries up to `max_retries` times with exponential backoff, then re-raises.
        """
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if tools:
            kwargs["tools"] = tools

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            start = time.perf_counter()
            try:
                completion = self.client.chat.completions.create(**kwargs)
            except Exception as error:  # network errors, 5xx, timeouts, ...
                last_error = error
                self.stats.failed_attempts += 1
                if attempt < self.max_retries:
                    self.sleep(self.retry_base_delay * (2**attempt))
                continue
            seconds = time.perf_counter() - start
            return self._parse(completion, seconds)

        raise RuntimeError(f"LLM request failed after {self.max_retries + 1} attempts: {last_error}") from last_error

    def _parse(self, completion: Any, seconds: float) -> LLMResponse:
        """Convert an OpenAI-style completion object into an LLMResponse and update stats."""
        message = completion.choices[0].message
        raw_content = message.content or ""

        tool_calls: list[ToolCall] = []
        for call in message.tool_calls or []:
            raw_args = call.function.arguments or "{}"
            try:
                args = json.loads(raw_args)
                error = None if isinstance(args, dict) else "arguments must be a JSON object"
                if error:
                    args = {}
            except json.JSONDecodeError as exc:
                args, error = {}, f"invalid JSON arguments: {exc}"
            tool_calls.append(ToolCall(call.id, call.function.name, args, raw_args, error))

        usage = getattr(completion, "usage", None)
        prompt_tokens = getattr(usage, "prompt_tokens", 0) or 0
        completion_tokens = getattr(usage, "completion_tokens", 0) or 0

        self.stats.calls += 1
        self.stats.seconds += seconds
        self.stats.prompt_tokens += prompt_tokens
        self.stats.completion_tokens += completion_tokens

        return LLMResponse(
            content=strip_think(raw_content),
            tool_calls=tool_calls,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            seconds=seconds,
            raw_content=raw_content,
        )
