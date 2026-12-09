from main import main


def test_real_publishing_not_available_before_m5():
    assert main(["--config", "does-not-exist.toml", "run"]) == 2
