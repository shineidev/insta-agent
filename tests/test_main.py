import pytest

from main import main


def test_real_run_requires_instagram_token(monkeypatch):
    monkeypatch.delenv("IG_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("IG_USER_ID", raising=False)
    monkeypatch.chdir("/")  # no .env file here
    with pytest.raises(RuntimeError, match="IG_USER_ID|IG_ACCESS_TOKEN"):
        main(["--config", "does-not-exist.toml", "run"])
