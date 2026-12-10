"""Static checks for the Windows scheduler scripts (PowerShell cannot run in CI)."""

from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def test_daily_run_is_unattended_and_frees_the_gpu():
    text = (SCRIPTS / "run_daily.ps1").read_text(encoding="utf-8")
    assert '"--auto"' in text and '"--unload-after"' in text
    assert "--dry-run" in text  # -DryRun switch for testing the setup


def test_scheduler_has_simple_on_off_switches():
    text = (SCRIPTS / "scheduler.ps1").read_text(encoding="utf-8")
    for action in ("install", "on", "off", "status", "remove"):
        assert f'"{action}"' in text
    assert '[string]$Time = "18:00"' in text
    # Console command only: no desktop shortcuts or .cmd wrappers any more.
    assert "CreateShortcut" not in text
    assert not list(SCRIPTS.glob("scheduler-*.cmd"))
