"""Config loading: a TOML file merged over built-in defaults.

Secrets never live here. They are read from environment variables
(optionally loaded from a local `.env` file) with `require_env`.
"""

from __future__ import annotations

import copy
import os
import tomllib
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    "llm": {
        "base_url": "http://127.0.0.1:8080/v1",
        "api_key": "basalt",
        "model": "Qwen4-35B-A3B",
        "fallback_model": "Gemma-4-26B-A4B",
        "temperature": 0.8,
        "max_tokens": 2048,
        "timeout_seconds": 120,
        "max_retries": 3,
    },
    "agent": {
        "mode": "native",
        "max_steps": 8,
        "auto_approve": False,
    },
    "gpu": {
        "server_url": "http://127.0.0.1:8080",
        "command": [],
        "cwd": "",
        "switch_mode": "unload",
        "start_timeout_seconds": 180,
        "stop_timeout_seconds": 30,
        "free_vram_mib": 2500,
        "log_path": "output/logs/basalt.log",
    },
    "imagegen": {
        "model": "z-image-turbo",
        "width": 1088,
        "height": 1360,
        "quantization": "bnb_4bit",
        "offload": "model",
    },
    "pipeline": {
        "min_score": 7,
        "max_retries": 2,
        "caption_style": "simple",
    },
    "publish": {
        "targets": ["discord"],
    },
    "discord": {
        "username": "insta-agent",
    },
    "instagram": {
        "api_version": "v26.0",
        "cloudflared": "cloudflared",
    },
    "paths": {
        "output_dir": "output",
    },
}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Return a new dict where values from `override` replace those in `base` (recursively)."""
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config(path: str | Path = "config.toml", defaults: dict[str, Any] | None = None) -> dict[str, Any]:
    """Load a TOML config file and merge it over the defaults.

    A missing file is not an error: the defaults are returned, so tests and
    first runs work without any setup.
    """
    base = DEFAULTS if defaults is None else defaults
    config_path = Path(path)
    if not config_path.exists():
        return copy.deepcopy(base)
    with config_path.open("rb") as f:
        user_config = tomllib.load(f)
    return deep_merge(base, user_config)


def load_dotenv_file(path: str | Path = ".env") -> None:
    """Load KEY=VALUE lines from a .env file into os.environ (existing variables win).

    Tiny on purpose, so the harness has no extra dependency for this.
    """
    env_path = Path(path)
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def require_env(name: str) -> str:
    """Return an environment variable or raise a clear error if it is missing or empty."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Environment variable {name} is not set (see .env.example).")
    return value
