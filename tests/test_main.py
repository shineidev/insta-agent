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


def test_schedule_command_calls_scheduler_script():
    import main

    command = main.schedule_command("install", "19:30")
    assert command[0] == "powershell.exe"
    assert command[command.index("-File") + 1].endswith("scheduler.ps1")
    assert command[-3:] == ["install", "-Time", "19:30"]
    assert main.schedule_command("status")[-1] == "status"


def test_schedule_runs_without_config(monkeypatch):
    import main

    calls = []
    monkeypatch.setattr(main.sys, "platform", "win32")
    monkeypatch.setattr(main.subprocess, "run", lambda cmd: calls.append(cmd) or type("R", (), {"returncode": 0})())
    assert main.main(["--config", "does-not-exist.toml", "schedule", "off"]) == 0
    assert calls[0][-1] == "off"
