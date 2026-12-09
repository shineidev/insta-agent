"""Scripted fake of the `openai` client, so tests run offline without Basalt."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any


def reply(content: str | None = None, tool_calls: list[dict[str, Any]] | None = None, tokens: int = 10) -> Any:
    """Build an object shaped like an OpenAI ChatCompletion."""
    calls = None
    if tool_calls:
        calls = [
            SimpleNamespace(
                id=c.get("id", f"call_{i}"),
                type="function",
                function=SimpleNamespace(
                    name=c["name"],
                    arguments=c["arguments"] if isinstance(c["arguments"], str) else json.dumps(c["arguments"]),
                ),
            )
            for i, c in enumerate(tool_calls)
        ]
    message = SimpleNamespace(content=content, tool_calls=calls)
    usage = SimpleNamespace(prompt_tokens=20, completion_tokens=tokens)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage)


def call(name: str, arguments: Any, call_id: str = "c1") -> Any:
    """Shortcut: a reply with exactly one native tool call."""
    return reply(tool_calls=[{"id": call_id, "name": name, "arguments": arguments}])


class FakeOpenAI:
    """Returns scripted replies in order. An Exception in the script is raised instead.

    `requests` keeps every request so tests can inspect what the agent sent.
    """

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.requests: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        # Deep copy via JSON so later mutation of the message list does not change the record.
        self.requests.append(json.loads(json.dumps(kwargs, default=str)))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
