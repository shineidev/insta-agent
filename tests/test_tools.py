from harness.tools import ToolRegistry


def make_registry():
    registry = ToolRegistry()

    @registry.register()
    def save_idea(topic: str, hashtags: list[str], score: int = 5, note: str | None = None) -> dict:
        """Save a post idea.

        Args:
            topic: the absurd scene, max 12 words
            hashtags: 3-8 hashtags
            score: how funny it is

        Returns:
            the saved idea
        """
        return {"topic": topic, "hashtags": hashtags, "score": score}

    @registry.register(requires_approval=True)
    def explode() -> str:
        """Always fails."""
        raise ValueError("boom")

    return registry


def test_schema_from_type_hints_and_docstring():
    schema = {s["function"]["name"]: s["function"] for s in make_registry().schemas()}
    fn = schema["save_idea"]
    assert fn["description"] == "Save a post idea."
    params = fn["parameters"]
    assert params["required"] == ["topic", "hashtags"]
    assert params["properties"]["hashtags"] == {"type": "array", "items": {"type": "string"}, "description": "3-8 hashtags"}
    assert params["properties"]["score"]["default"] == 5
    assert params["properties"]["note"]["type"] == "string"
    assert "max 12 words" in params["properties"]["topic"]["description"]


def test_execute_success_serializes_to_json():
    result = make_registry().execute("save_idea", {"topic": "pigeon CEO", "hashtags": ["#a"]})
    assert result.ok
    assert '"pigeon CEO"' in result.output


def test_execute_returns_errors_instead_of_raising():
    registry = make_registry()
    cases = [
        ("nope", {}, "unknown tool"),
        ("save_idea", {"topic": "x"}, "missing required"),
        ("save_idea", {"topic": "x", "hashtags": [], "extra": 1}, "unknown argument"),
        ("save_idea", {"topic": 3, "hashtags": []}, "must be of type string"),
        ("explode", {}, "ValueError: boom"),
    ]
    for name, args, expected in cases:
        result = registry.execute(name, args)
        assert not result.ok and expected in result.output, (name, result.output)


def test_requires_approval_flag():
    registry = make_registry()
    assert registry.get("explode").requires_approval
    assert not registry.get("save_idea").requires_approval
