"""Tool registry: turns plain Python functions into tools the model can call.

The model never runs code itself. It only sees a JSON schema per tool and
answers with "call tool X with args Y". The harness looks the tool up here,
validates the arguments and executes the real Python function.

Based on the concept prototype; extended with list types, basic type checks
and a structured ToolResult.
"""

from __future__ import annotations

import inspect
import json
import types
import typing
from dataclasses import dataclass
from typing import Any, Callable, get_type_hints

_PY_TO_JSON: dict[Any, str] = {str: "string", int: "integer", float: "number", bool: "boolean", dict: "object"}


def _json_type(hint: Any) -> dict[str, Any]:
    """Map a Python type hint to a (small) JSON schema fragment."""
    origin = typing.get_origin(hint)
    if origin in (typing.Union, types.UnionType):
        # Optional[X] / X | None -> schema of X (None just means "may be omitted").
        non_none = [a for a in typing.get_args(hint) if a is not type(None)]
        return _json_type(non_none[0]) if non_none else {"type": "string"}
    if origin is list or hint is list:
        args = typing.get_args(hint)
        item = _json_type(args[0]) if args else {"type": "string"}
        return {"type": "array", "items": item}
    if origin is dict:
        return {"type": "object"}
    return {"type": _PY_TO_JSON.get(hint, "string")}


def _parse_docstring(doc: str) -> tuple[str, dict[str, str]]:
    """Split a docstring into a description and per-argument descriptions.

    Expected (Google) format:
        Short description of the tool.

        Args:
            name: what this argument means
    """
    description_lines: list[str] = []
    arg_docs: dict[str, str] = {}
    section = "description"
    for line in doc.splitlines():
        stripped = line.strip()
        if stripped in ("Args:", "Arguments:"):
            section = "args"
        elif stripped in ("Returns:", "Raises:", "Example:", "Examples:"):
            section = "other"
        elif section == "args" and ":" in stripped:
            name, text = stripped.split(":", 1)
            arg_docs[name.strip()] = text.strip()
        elif section == "description" and stripped:
            description_lines.append(stripped)
    return " ".join(description_lines), arg_docs


def _matches(value: Any, json_type: str) -> bool:
    """Light type check so obvious model mistakes produce a readable error."""
    if json_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if json_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    expected = {"string": str, "boolean": bool, "array": list, "object": dict}.get(json_type)
    return expected is None or isinstance(value, expected)


@dataclass
class ToolResult:
    """Outcome of one tool execution. `output` is what the model sees."""

    ok: bool
    output: str


@dataclass
class Tool:
    """A registered tool: the Python function plus its JSON schema."""

    name: str
    description: str
    func: Callable[..., Any]
    parameters: dict[str, Any]
    requires_approval: bool = False

    def schema(self) -> dict[str, Any]:
        """OpenAI-style function schema that is sent to the model."""
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": self.parameters},
        }


class ToolRegistry:
    """Holds the tools of one agent and executes them safely."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def add(self, func: Callable[..., Any], requires_approval: bool = False, name: str | None = None) -> Tool:
        """Register a function as a tool; the schema comes from type hints and docstring."""
        hints = get_type_hints(func)
        description, arg_docs = _parse_docstring(inspect.getdoc(func) or "")
        properties: dict[str, Any] = {}
        required: list[str] = []

        for pname, param in inspect.signature(func).parameters.items():
            prop = _json_type(hints.get(pname, str))
            if pname in arg_docs:
                prop["description"] = arg_docs[pname]
            if param.default is inspect.Parameter.empty:
                required.append(pname)
            elif param.default is not None:
                prop["default"] = param.default
            properties[pname] = prop

        tool = Tool(
            name=name or func.__name__,
            description=description,
            func=func,
            parameters={"type": "object", "properties": properties, "required": required},
            requires_approval=requires_approval,
        )
        self._tools[tool.name] = tool
        return tool

    def register(self, requires_approval: bool = False) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator form of `add`."""

        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            self.add(func, requires_approval=requires_approval)
            return func

        return decorator

    def get(self, name: str) -> Tool | None:
        """Return the tool with this name, or None."""
        return self._tools.get(name)

    def names(self) -> list[str]:
        """Names of all registered tools."""
        return list(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        """All tool schemas, for native tool calling."""
        return [tool.schema() for tool in self._tools.values()]

    def describe_for_prompt(self) -> str:
        """Plain-text tool list for the JSON fallback mode (no native tool calling)."""
        return "\n".join(
            f"- {t.name}: {t.description} | args: {json.dumps(t.parameters['properties'])}"
            for t in self._tools.values()
        )

    def validate(self, name: str, args: dict[str, Any]) -> str | None:
        """Return an error message if the call is invalid, else None."""
        tool = self.get(name)
        if tool is None:
            return f"unknown tool '{name}'. Available: {', '.join(self._tools)}"
        if not isinstance(args, dict):
            return "arguments must be a JSON object"
        missing = [a for a in tool.parameters["required"] if a not in args]
        if missing:
            return f"missing required argument(s): {', '.join(missing)}"
        properties = tool.parameters["properties"]
        unknown = [a for a in args if a not in properties]
        if unknown:
            return f"unknown argument(s): {', '.join(unknown)}. Allowed: {', '.join(properties)}"
        for arg_name, value in args.items():
            expected = properties[arg_name]["type"]
            if value is not None and not _matches(value, expected):
                return f"argument '{arg_name}' must be of type {expected}, got {type(value).__name__}"
        return None

    def execute(self, name: str, args: dict[str, Any]) -> ToolResult:
        """Validate and run a tool. Errors are returned (not raised) so the model can react."""
        error = self.validate(name, args)
        if error:
            return ToolResult(False, f"error: {error}")
        try:
            result = self._tools[name].func(**args)
        except Exception as exc:  # noqa: BLE001 - every failure goes back to the model
            return ToolResult(False, f"error: {type(exc).__name__}: {exc}")
        output = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
        return ToolResult(True, output)
