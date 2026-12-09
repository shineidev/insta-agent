"""Agent loop tests with a scripted fake model - no GPU or server needed."""

import json

import pytest

from harness.agent import Agent, AgentConfig, extract_json
from harness.llm import LLMClient
from harness.tools import ToolRegistry
from harness.trace import Tracer
from tests.fakes import FakeOpenAI, call, reply


def make_registry(published: list):
    registry = ToolRegistry()

    @registry.register()
    def get_recent_posts() -> list[str]:
        """Return recent post topics."""
        return ["pigeon CEO"]

    @registry.register()
    def save_idea(topic: str) -> str:
        """Save an idea.

        Args:
            topic: the scene
        """
        return f"saved:{topic}"

    @registry.register(requires_approval=True)
    def publish_post(draft_id: str) -> str:
        """Publish a draft.

        Args:
            draft_id: id of the draft
        """
        published.append(draft_id)
        return "media_123"

    return registry


def make_agent(script, tmp_path, published=None, **config):
    fake = FakeOpenAI(script)
    llm = LLMClient(client=fake, model="m")
    agent = Agent(
        llm,
        make_registry(published if published is not None else []),
        AgentConfig("You are a test agent.", **config),
        tracer=Tracer(tmp_path / "trace.jsonl"),
        approve=lambda question: True,
        log=lambda line: None,
    )
    return agent, fake


def test_native_run_until_final_answer(tmp_path):
    agent, fake = make_agent(
        [call("get_recent_posts", {}), call("save_idea", {"topic": "cat mayor"}), reply("Done: cat mayor")], tmp_path
    )
    result = agent.run("plan a post")
    assert result.final == "Done: cat mayor"
    assert result.stop_reason == "final_answer"
    assert result.stats.steps == 3 and result.stats.tool_calls == 2 and result.stats.tool_errors == 0
    # The tool result must be sent back with the matching tool_call_id.
    last_messages = fake.requests[2]["messages"]
    assert last_messages[-1] == {"role": "tool", "tool_call_id": "c1", "content": "saved:cat mayor"}
    assert last_messages[-2]["tool_calls"][0]["function"]["name"] == "save_idea"


def test_trace_is_written_as_jsonl(tmp_path):
    agent, _ = make_agent([call("save_idea", {"topic": "x"}), reply("ok")], tmp_path)
    agent.run("go")
    kinds = [json.loads(line)["kind"] for line in (tmp_path / "trace.jsonl").read_text().splitlines()]
    assert kinds == ["task", "model", "tool", "model", "final"]


def test_stop_tool_ends_loop_early(tmp_path):
    agent, fake = make_agent([call("save_idea", {"topic": "frog judge"})], tmp_path, stop_tools=("save_idea",))
    result = agent.run("go")
    assert result.stop_reason == "stop_tool"
    assert result.final == "saved:frog judge"
    assert len(fake.requests) == 1


def test_tool_error_and_bad_arguments_are_counted(tmp_path):
    agent, _ = make_agent(
        [call("save_idea", {}), call("save_idea", "{broken"), reply("gave up")], tmp_path
    )
    result = agent.run("go")
    assert result.stats.tool_errors == 1
    assert result.stats.format_errors == 1


def test_json_mode_with_self_correction(tmp_path):
    agent, fake = make_agent(
        [
            reply("Sure! Let me think..."),  # no JSON -> format error + hint
            reply('```json\n{"tool": "save_idea", "args": {"topic": "goose DJ"}}\n```'),
            reply('{"final": "done"}'),
        ],
        tmp_path,
        tool_mode="json",
    )
    result = agent.run("go")
    assert result.final == "done"
    assert result.stats.format_errors == 1
    assert "save_idea" in fake.requests[0]["messages"][0]["content"]  # tools described in system prompt
    assert "tools" not in fake.requests[0]
    assert fake.requests[2]["messages"][-1]["content"] == "TOOL_RESULT save_idea: saved:goose DJ"


def test_approval_gate_blocks_risky_tool(tmp_path):
    published = []
    agent, _ = make_agent([call("publish_post", {"draft_id": "d1"}), reply("declined")], tmp_path, published)
    agent.approve = lambda question: False
    result = agent.run("go")
    assert published == []
    assert result.stats.approvals_declined == 1


def test_auto_approve_skips_gate(tmp_path):
    published = []
    agent, _ = make_agent(
        [call("publish_post", {"draft_id": "d1"}), reply("posted")], tmp_path, published, auto_approve=True
    )
    agent.approve = lambda question: pytest.fail("must not ask in auto mode")
    agent.run("go")
    assert published == ["d1"]


def test_max_steps_stops_loop(tmp_path):
    agent, _ = make_agent([call("get_recent_posts", {}, f"c{i}") for i in range(3)], tmp_path, max_steps=3)
    result = agent.run("go")
    assert result.stop_reason == "max_steps" and not result.finished


def test_invalid_tool_mode_rejected(tmp_path):
    with pytest.raises(ValueError):
        make_agent([], tmp_path, tool_mode="xml")


def test_extract_json_finds_first_object():
    assert extract_json('blah {"final": 1} {"x": 2}') == {"final": 1}
    assert extract_json("no json here") is None
