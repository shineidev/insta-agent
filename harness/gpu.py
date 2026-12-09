"""Basalt process manager: start, health check, unload/load, stop (GPU phase switching).

The LLM and the image model never share the 12 GB GPU. Before image generation the
harness frees the VRAM, afterwards it brings the LLM back. Two strategies:

- "unload":  keep the Basalt process running, `POST /unload` then `POST /load`.
             Fast (~2-3 s unload, ~30 s model load on Giad), no process handling.
- "restart": stop the whole Basalt process and start it again.
             Slower, but guarantees that every byte of VRAM is free.

Which one is better on Giad is measured in M2; the strategy is a config value.

Note: Basalt reports `auto_load: true` - a chat request while the GPU is released
would load the model again and steal the VRAM from the image model. So nothing may
call the LLM inside `gpu_released()`. The health checks here only use `/v1/models`
and `/v1/status`, which do not trigger a load.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

HttpFn = Callable[[str, str, dict[str, Any] | None, float], dict[str, Any]]


def http_json(method: str, url: str, body: dict[str, Any] | None = None, timeout: float = 5.0) -> dict[str, Any]:
    """Tiny JSON-over-HTTP helper (stdlib only). Raises OSError on connection problems."""
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode() or "{}"
    return json.loads(raw)


class BasaltError(RuntimeError):
    """Basalt did not start, load or stop in time."""


@dataclass
class BasaltManager:
    """Controls one local Basalt server.

    `server_url` is the root without `/v1`, e.g. "http://127.0.0.1:8080".
    `command` starts the server, e.g. ["C:/AI/basalt-main/start-basalt.bat"].
    `http`, `popen`, `sleep` and `clock` can be replaced in tests.
    """

    server_url: str
    command: list[str] = field(default_factory=list)
    cwd: str | None = None
    model: str | None = None
    switch_mode: str = "unload"  # "unload" or "restart"
    start_timeout: float = 180.0
    stop_timeout: float = 30.0
    poll_interval: float = 1.0
    free_vram_mib: float = 2500.0  # after unload, wait until the GPU uses less than this
    http: HttpFn = http_json
    popen: Callable[..., Any] = subprocess.Popen
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    process: Any = None  # only set when *we* started the server
    log_path: str | None = None  # Basalt console output goes here (None = discarded)
    timings: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_config(cls, gpu_config: dict[str, Any], model: str | None = None) -> "BasaltManager":
        """Build a manager from the `[gpu]` config section."""
        return cls(
            server_url=gpu_config["server_url"],
            command=list(gpu_config.get("command", [])),
            cwd=gpu_config.get("cwd") or None,
            model=model,
            switch_mode=gpu_config.get("switch_mode", "unload"),
            start_timeout=gpu_config.get("start_timeout_seconds", 180),
            stop_timeout=gpu_config.get("stop_timeout_seconds", 30),
            free_vram_mib=gpu_config.get("free_vram_mib", 2500),
            log_path=gpu_config.get("log_path") or None,
        )

    def __post_init__(self) -> None:
        if self.switch_mode not in ("unload", "restart"):
            raise ValueError(f"switch_mode must be 'unload' or 'restart', not {self.switch_mode!r}")
        self.server_url = self.server_url.rstrip("/")

    def _log_file(self) -> Any:
        """Open the Basalt log file for appending, or DEVNULL if no log path is configured."""
        if not self.log_path:
            return subprocess.DEVNULL
        Path(self.log_path).parent.mkdir(parents=True, exist_ok=True)
        return open(self.log_path, "ab")  # noqa: SIM115 - handle is owned by the child process

    # ------------------------------------------------------------- health
    def is_up(self) -> bool:
        """True if the HTTP server answers `/v1/models`."""
        try:
            self.http("GET", f"{self.server_url}/v1/models", None, 2.0)
            return True
        except (OSError, ValueError):
            return False

    def is_loaded(self) -> bool:
        """True if a model is loaded and ready (`/v1/status` reports `loaded: true`)."""
        try:
            status = self.http("GET", f"{self.server_url}/v1/status", None, 2.0)
        except (OSError, ValueError):
            return False
        return bool(status.get("loaded"))

    def is_ready(self) -> bool:
        """True once Basalt finished its startup checks (`/v1/status` startup.state == "ready")."""
        try:
            status = self.http("GET", f"{self.server_url}/v1/status", None, 2.0)
        except (OSError, ValueError):
            return False
        return status.get("startup", {}).get("state", "ready") == "ready"

    def gpu_used_mib(self) -> float | None:
        """VRAM in use on the whole GPU as reported by Basalt (`machine.gpu.used_mib`), or None."""
        try:
            status = self.http("GET", f"{self.server_url}/v1/status", None, 2.0)
        except (OSError, ValueError):
            return None
        used = status.get("machine", {}).get("gpu", {}).get("used_mib")
        return float(used) if used is not None else None

    def vram_is_free(self) -> bool:
        """True if GPU memory use dropped below `free_vram_mib` (unknown counts as free)."""
        used = self.gpu_used_mib()
        return used is None or used < self.free_vram_mib

    def wait_until(self, check: Callable[[], bool], what: str, timeout: float) -> float:
        """Poll `check` until it is true; return the seconds it took or raise BasaltError."""
        start = self.clock()
        while not check():
            if self.clock() - start > timeout:
                raise BasaltError(f"Basalt: {what} not reached within {timeout:.0f} s")
            self.sleep(self.poll_interval)
        return self.clock() - start

    # -------------------------------------------------------- start / stop
    def start(self) -> float:
        """Make sure Basalt is running with a loaded model. Returns seconds spent."""
        start = self.clock()
        if not self.is_up():
            if not self.command:
                raise BasaltError("Basalt is not running and no start command is configured ([gpu].command).")
            # Basalt must not inherit our console handles: otherwise it dies with (or blocks) the caller.
            self.process = self.popen(
                self.command,
                cwd=self.cwd,
                stdin=subprocess.DEVNULL,
                stdout=self._log_file(),
                stderr=subprocess.STDOUT,
                **_new_process_group(),
            )
            self.wait_until(self.is_up, "HTTP server up", self.start_timeout)
        # /v1/models answers while Basalt is still "starting"; POST /load then fails with 503.
        self.wait_until(self.is_ready, "server startup finished", self.start_timeout)
        if not self.is_loaded():
            self.load()
        return self._record("start", start)

    def stop(self) -> float:
        """Free the VRAM and, if we started the process, end it. Returns seconds spent."""
        start = self.clock()
        if self.is_up():
            self.unload()
        if self.process is not None:
            _terminate_tree(self.process)
            try:
                self.process.wait(timeout=self.stop_timeout)
            except subprocess.TimeoutExpired:
                self.process.kill()
            self.process = None
        return self._record("stop", start)

    # ---------------------------------------------------------- load model
    def unload(self) -> None:
        """Unload the model; the server keeps running with (almost) no VRAM in use."""
        self.http("POST", f"{self.server_url}/unload", {}, 30.0)
        self.wait_until(lambda: not self.is_loaded(), "model unloaded", self.stop_timeout)
        # Measured on Giad: "loaded" turns false ~1 s before the VRAM is really released
        # (4.7 GB -> 1.4 GB). Waiting here prevents an out-of-memory error in the image model.
        self.wait_until(self.vram_is_free, f"VRAM below {self.free_vram_mib:.0f} MiB", self.stop_timeout)

    def load(self) -> None:
        """Load the model into a running server and wait until it is ready."""
        body = {"model": self.model} if self.model else {}
        # Basalt 0.7.2 answers POST /load only after the model is loaded (~30 s on Giad),
        # so the request timeout must be as long as the start timeout.
        self.http("POST", f"{self.server_url}/load", body, self.start_timeout)
        self.wait_until(self.is_loaded, "model loaded", self.start_timeout)

    # ------------------------------------------------------ phase switching
    def release_gpu(self) -> float:
        """Free the GPU for image generation using the configured strategy."""
        start = self.clock()
        if self.switch_mode == "restart":
            self.stop()
        elif self.is_up():
            self.unload()
        return self._record("release_gpu", start)

    def acquire_gpu(self) -> float:
        """Bring the LLM back after image generation."""
        start = self.clock()
        self.start()
        return self._record("acquire_gpu", start)

    @contextmanager
    def gpu_released(self) -> Iterator[None]:
        """`with manager.gpu_released(): generate_image()` - the LLM always comes back (try/finally)."""
        self.release_gpu()
        try:
            yield
        finally:
            self.acquire_gpu()

    def restart_seconds(self) -> float:
        """Total time of the last release + acquire pair, for the run log."""
        total = 0.0
        for kind in ("release_gpu", "acquire_gpu"):
            matching = [t["seconds"] for t in self.timings if t["event"] == kind]
            total += matching[-1] if matching else 0.0
        return round(total, 2)

    def _record(self, event: str, start: float) -> float:
        seconds = self.clock() - start
        self.timings.append({"event": event, "seconds": round(seconds, 2)})
        return seconds


def _terminate_tree(process: Any) -> None:
    """Ask the process and its children to end.

    On Windows `start-basalt.bat` runs basalt.exe as a child of cmd.exe, and
    `terminate()` would only end cmd.exe - so we use `taskkill /T` for the whole tree.
    """
    if os.name == "nt" and getattr(process, "pid", None):
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, check=False)
    else:
        process.terminate()


def _new_process_group() -> dict[str, Any]:
    """Start Basalt in its own console/process group on Windows so Ctrl+C in our console does not hit it."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {}


def default_command(basalt_dir: str | Path, config_name: str = "basalt_config.json") -> list[str]:
    """Command that starts Basalt directly (alternative to `start-basalt.bat`)."""
    basalt_dir = Path(basalt_dir)
    return [str(basalt_dir / "bin" / "basalt.exe"), "serve", "--config", str(basalt_dir / config_name)]
