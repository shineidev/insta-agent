import pytest

from main import main


@pytest.fixture
def no_secrets(monkeypatch):
    for name in ("IG_ACCESS_TOKEN", "IG_USER_ID", "DISCORD_WEBHOOK_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir("/")  # no .env file here


def test_real_run_requires_discord_webhook_by_default(no_secrets):
    with pytest.raises(RuntimeError, match="DISCORD_WEBHOOK_URL"):
        main(["--config", "does-not-exist.toml", "run"])


def test_instagram_target_requires_token(no_secrets, tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[publish]\ntargets = ["instagram"]\n')
    with pytest.raises(RuntimeError, match="IG_USER_ID|IG_ACCESS_TOKEN"):
        main(["--config", str(config), "run"])
