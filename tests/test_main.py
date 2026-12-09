from main import main


def test_run_not_available_before_m4(capsys):
    assert main(["--config", "does-not-exist.toml", "run", "--dry-run"]) == 2
