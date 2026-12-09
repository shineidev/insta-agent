import pytest

from harness.llm import LLMClient, strip_think
from tests.fakes import FakeOpenAI, reply


def make_llm(script, **kwargs):
    return LLMClient(client=FakeOpenAI(script), model="test-model", sleep=lambda s: None, **kwargs)


def test_strip_think_removes_closed_and_open_blocks():
    assert strip_think("<think>hmm</think>  Hello") == "Hello"
    assert strip_think("Answer <THINK>cut off reasoning") == "Answer"
    assert strip_think(None) == ""


def test_chat_parses_content_and_records_usage():
    llm = make_llm([reply("<think>x</think>Hi", tokens=50)])
    response = llm.chat([{"role": "user", "content": "hello"}])
    assert response.content == "Hi"
    assert response.raw_content.startswith("<think>")
    assert llm.stats.calls == 1
    assert llm.stats.completion_tokens == 50
    assert llm.stats.as_dict()["llm_calls"] == 1


def test_chat_parses_tool_calls_and_flags_bad_json():
    llm = make_llm([reply(tool_calls=[
        {"name": "ok_tool", "arguments": {"a": 1}},
        {"name": "bad_tool", "arguments": "{not json"},
    ])])
    calls = llm.chat([]).tool_calls
    assert calls[0].arguments == {"a": 1} and calls[0].parse_error is None
    assert calls[1].arguments == {} and "invalid JSON" in calls[1].parse_error


def test_chat_retries_then_succeeds():
    llm = make_llm([ConnectionError("down"), reply("ok")], max_retries=2)
    assert llm.chat([]).content == "ok"
    assert llm.stats.failed_attempts == 1


def test_chat_gives_up_after_max_retries():
    llm = make_llm([ConnectionError("a"), ConnectionError("b")], max_retries=1)
    with pytest.raises(RuntimeError, match="2 attempts"):
        llm.chat([])


def test_tools_are_only_sent_when_given():
    fake = FakeOpenAI([reply("a"), reply("b")])
    llm = LLMClient(client=fake, model="m")
    llm.chat([])
    llm.chat([], tools=[{"type": "function"}])
    assert "tools" not in fake.requests[0]
    assert fake.requests[1]["tools"] == [{"type": "function"}]
