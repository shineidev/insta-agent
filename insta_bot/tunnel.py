"""Temporary public URL for the outbox, only while publishing.

A local static file server exposes *only* `output/outbox/`, and a Cloudflare Quick
Tunnel (`cloudflared tunnel --url ...`) gives it a random public https URL. Both
are always shut down again (context manager with try/finally).
"""

from __future__ import annotations

import functools
import http.server
import re
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

TUNNEL_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


class TunnelError(RuntimeError):
    """cloudflared did not come up in time."""


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    """Static file handler that serves one folder and does not spam the console."""

    def list_directory(self, path: Any) -> None:  # type: ignore[override]
        # No directory listings: only exact file names can be fetched.
        self.send_error(404)
        return None

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass


@contextmanager
def serve_folder(folder: str | Path, port: int = 0) -> Iterator[int]:
    """Serve `folder` on 127.0.0.1 in a background thread; yields the port."""
    handler = functools.partial(QuietHandler, directory=str(folder))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def wait_for_tunnel_url(lines: Callable[[], str], timeout: float, clock: Callable[[], float] = time.monotonic) -> str:
    """Read cloudflared's output line by line until the public URL appears."""
    start = clock()
    while clock() - start < timeout:
        line = lines()
        if not line:
            time.sleep(0.1)
            continue
        match = TUNNEL_URL_RE.search(line)
        if match:
            return match.group(0)
    raise TunnelError(f"no trycloudflare.com URL from cloudflared within {timeout:.0f} s")


@contextmanager
def public_outbox(
    outbox: str | Path,
    cloudflared: str = "cloudflared",
    timeout: float = 60.0,
    popen: Callable[..., Any] = subprocess.Popen,
) -> Iterator[str]:
    """Yield a public base URL for the outbox; server and tunnel are always stopped."""
    with serve_folder(outbox) as port:
        process = popen(
            [cloudflared, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,  # cloudflared prints the URL to stderr
            text=True,
        )
        try:
            url = wait_for_tunnel_url(process.stderr.readline, timeout)
            yield url
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


def wait_until_reachable(url: str, timeout: float = 60.0, fetch: Callable[[str], int] | None = None) -> None:
    """A fresh trycloudflare.com hostname needs a few seconds before it resolves: check it ourselves
    before Meta tries to download the image."""
    fetch = fetch or _http_status
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        try:
            if fetch(url) == 200:
                return
        except OSError:
            pass
        time.sleep(2)
    raise TunnelError(f"{url} not reachable within {timeout:.0f} s")


def _http_status(url: str) -> int:
    import urllib.request

    with urllib.request.urlopen(url, timeout=10) as response:
        return response.status


def publish_via_tunnel(
    publish: Callable[[str], str],
    image_path: Path,
    fetch: Callable[[str], int] | None = None,
    **tunnel_kwargs: Any,
) -> str:
    """Open the tunnel, wait until the image is reachable, call `publish(public_url)`, close the tunnel."""
    with public_outbox(image_path.parent, **tunnel_kwargs) as base_url:
        image_url = f"{base_url}/{image_path.name}"
        wait_until_reachable(image_url, fetch=fetch)
        return publish(image_url)
