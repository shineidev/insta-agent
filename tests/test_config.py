import os

import pytest

from harness.config import DEFAULTS, deep_merge, load_config, load_dotenv_file, require_env


def test_missing_file_returns_defaults(tmp_path):
    assert load_config(tmp_path / "nope.toml") == DEFAULTS


def test_file_overrides_defaults(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[llm]\nmodel = "gemma-4"\n[agent]\nmax_steps = 3\n')
    config = load_config(path)
    assert config["llm"]["model"] == "gemma-4"
    assert config["llm"]["base_url"] == DEFAULTS["llm"]["base_url"]
    assert config["agent"]["max_steps"] == 3


def test_example_config_is_valid():
    config = load_config("config.example.toml")
    assert set(config) >= {"llm", "agent", "paths"}


def test_deep_merge_does_not_mutate_base():
    base = {"a": {"b": 1}}
    deep_merge(base, {"a": {"b": 2}})
    assert base == {"a": {"b": 1}}


def test_env_helpers(tmp_path, monkeypatch):
    monkeypatch.delenv("IG_TEST_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="IG_TEST_TOKEN"):
        require_env("IG_TEST_TOKEN")
    env = tmp_path / ".env"
    env.write_text("# comment\nIG_TEST_TOKEN='abc'\n")
    load_dotenv_file(env)
    assert require_env("IG_TEST_TOKEN") == "abc"
    monkeypatch.delenv("IG_TEST_TOKEN")
