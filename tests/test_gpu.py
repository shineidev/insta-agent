"""GPU manager tests against a fake Basalt server (no process, no GPU)."""

import subprocess

import pytest

from harness.gpu import BasaltError, BasaltManager


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeBasalt:
    """Simulates the Basalt HTTP API and a process. Loading takes `load_ticks` health polls."""

    def __init__(self, up=False, loaded=False, load_ticks=3, up_ticks=2, vram_lag_ticks=0):
        self.up, self.loaded = up, loaded
        self.load_ticks, self.up_ticks = load_ticks, up_ticks
        self.loading = 0
        self.booting = 0
        self.calls = []
        self.terminated = False
        self.vram_lag_ticks = vram_lag_ticks  # status polls until VRAM is really free after unload
        self.vram_lag = 0
        self.starting_ticks = 0  # status polls that still report startup.state == "starting"

    # --- HTTP
    def http(self, method, url, body, timeout):
        path = url.split("8080", 1)[1]
        self.calls.append((method, path))
        if self.booting:
            self.booting -= 1
            if self.booting == 0:
                self.up = True
        if not self.up:
            raise ConnectionRefusedError("down")
        if self.loading:
            self.loading -= 1
            if self.loading == 0:
                self.loaded = True
        if path == "/unload":
            self.loaded = False
            self.vram_lag = self.vram_lag_ticks
        elif path == "/load":
            self.loading = self.load_ticks
        elif path == "/v1/status":
            if self.loaded or self.vram_lag:
                self.vram_lag = max(0, self.vram_lag - 1)
                used = 10800.0
            else:
                used = 1400.0
            state = "starting" if self.starting_ticks else "ready"
            self.starting_ticks = max(0, self.starting_ticks - 1)
            return {"loaded": self.loaded, "machine": {"gpu": {"used_mib": used}}, "startup": {"state": state}}
        return {}

    # --- process
    def popen(self, command, cwd=None, **kwargs):
        self.booting = self.up_ticks
        return self

    def terminate(self):
        self.terminated = True
        self.up = self.loaded = False

    def wait(self, timeout=None):
        return 0

    def kill(self):
        raise AssertionError("kill should not be needed")


def make_manager(fake, **kwargs):
    clock = FakeClock()
    return BasaltManager(
        server_url="http://127.0.0.1:8080",
        command=["basalt.exe", "serve"],
        http=fake.http,
        popen=fake.popen,
        sleep=clock.sleep,
        clock=clock,
        poll_interval=1.0,
        **kwargs,
    )


def test_start_reuses_running_loaded_server():
    fake = FakeBasalt(up=True, loaded=True)
    manager = make_manager(fake)
    manager.start()
    assert manager.process is None
    assert ("POST", "/load") not in fake.calls


def test_start_launches_process_and_waits_for_model():
    fake = FakeBasalt()
    manager = make_manager(fake)
    seconds = manager.start()
    assert manager.process is fake
    assert fake.up and fake.loaded
    assert seconds > 0
    assert manager.timings[-1]["event"] == "start"


def test_start_without_command_fails_clearly():
    manager = make_manager(FakeBasalt(), )
    manager.command = []
    with pytest.raises(BasaltError, match="no start command"):
        manager.start()


def test_start_times_out():
    fake = FakeBasalt(up_ticks=10_000)
    manager = make_manager(fake, start_timeout=5)
    with pytest.raises(BasaltError, match="HTTP server up"):
        manager.start()


def test_unload_mode_keeps_process():
    fake = FakeBasalt(up=True, loaded=True)
    manager = make_manager(fake, switch_mode="unload")
    with manager.gpu_released():
        assert fake.up and not fake.loaded  # VRAM free, server still running
    assert fake.loaded
    assert not fake.terminated
    assert manager.restart_seconds() > 0


def test_restart_mode_stops_and_restarts_process():
    fake = FakeBasalt()
    manager = make_manager(fake, switch_mode="restart")
    manager.start()
    with manager.gpu_released():
        assert fake.terminated and not fake.up
    assert fake.up and fake.loaded


def test_llm_comes_back_even_if_image_generation_fails():
    fake = FakeBasalt(up=True, loaded=True)
    manager = make_manager(fake)
    with pytest.raises(RuntimeError):
        with manager.gpu_released():
            raise RuntimeError("diffusers crashed")
    assert fake.loaded


def test_stop_kills_after_timeout():
    class Stubborn(FakeBasalt):
        killed = False

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("basalt", timeout)

        def kill(self):
            self.killed = True

    fake = Stubborn()
    manager = make_manager(fake)
    manager.start()
    manager.stop()
    assert fake.killed and manager.process is None


def test_invalid_switch_mode():
    with pytest.raises(ValueError):
        BasaltManager(server_url="http://x", switch_mode="sleep")


def test_unload_waits_until_vram_is_really_free():
    fake = FakeBasalt(up=True, loaded=True, vram_lag_ticks=3)
    manager = make_manager(fake)
    manager.release_gpu()
    assert manager.gpu_used_mib() < manager.free_vram_mib


def test_unload_times_out_if_vram_stays_used():
    fake = FakeBasalt(up=True, loaded=True, vram_lag_ticks=10_000)
    manager = make_manager(fake, stop_timeout=5)
    with pytest.raises(BasaltError, match="VRAM below"):
        manager.release_gpu()


def test_started_basalt_does_not_inherit_console(tmp_path):
    fake = FakeBasalt()
    seen = {}
    original = fake.popen

    def popen(command, **kwargs):
        seen.update(kwargs)
        return original(command, **kwargs)

    fake.popen = popen
    manager = make_manager(fake)
    manager.popen = popen
    manager.log_path = str(tmp_path / "logs" / "basalt.log")
    manager.start()
    assert seen["stdin"] == subprocess.DEVNULL
    assert seen["stdout"].name.endswith("basalt.log")
    seen["stdout"].close()


def test_start_waits_for_startup_ready_before_load():
    fake = FakeBasalt(up=True, loaded=False)
    fake.starting_ticks = 3
    original = fake.http

    def http(method, url, body, timeout):
        if url.endswith("/load"):
            assert fake.starting_ticks == 0, "POST /load sent while Basalt was still starting (503)"
        return original(method, url, body, timeout)

    manager = make_manager(fake)
    manager.http = http
    manager.start()
    assert fake.loaded
