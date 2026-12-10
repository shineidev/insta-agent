"""Instagram publisher (Instagram API with Instagram Login, host graph.instagram.com).

Publishing a single image takes three calls:
    1. POST /<IG_ID>/media          image_url, caption, is_ai_generated -> container id
    2. GET  /<CONTAINER_ID>         ?fields=status_code until FINISHED
    3. POST /<IG_ID>/media_publish  creation_id                          -> media id

Meta downloads the image itself, so `image_url` must be publicly reachable while
steps 1-2 run (see tunnel.py). The token is only read from the environment.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

HttpFn = Callable[[str, str, dict[str, str]], dict[str, Any]]


class InstagramError(RuntimeError):
    """The Graph API returned an error or the container never finished."""


def graph_request(method: str, url: str, params: dict[str, str]) -> dict[str, Any]:
    """Send a form-encoded request and return the JSON answer (stdlib only)."""
    data = urllib.parse.urlencode(params).encode()
    if method == "GET":
        url, data = f"{url}?{data.decode()}", None
    request = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as error:
        body = error.read().decode(errors="replace")
        raise InstagramError(f"HTTP {error.code} from Graph API: {body[:500]}") from error


@dataclass
class InstagramClient:
    """Minimal Graph API client for publishing single images."""

    user_id: str
    access_token: str
    api_version: str = "v26.0"
    host: str = "https://graph.instagram.com"
    poll_interval: float = 10.0
    poll_timeout: float = 300.0  # Meta recommends polling at most 5 minutes
    http: HttpFn = graph_request
    sleep: Callable[[float], None] = time.sleep
    calls: list[str] = field(default_factory=list)

    def _url(self, path: str) -> str:
        return f"{self.host}/{self.api_version}/{path.lstrip('/')}"

    def _call(self, method: str, path: str, **params: str) -> dict[str, Any]:
        self.calls.append(f"{method} {path}")
        answer = self.http(method, self._url(path), {**params, "access_token": self.access_token})
        if "error" in answer:
            raise InstagramError(f"Graph API error on {path}: {answer['error']}")
        return answer

    def create_container(self, image_url: str, caption: str) -> str:
        """Step 1: create the media container. Always flagged as AI-generated."""
        answer = self._call(
            "POST", f"{self.user_id}/media", image_url=image_url, caption=caption, is_ai_generated="true"
        )
        return str(answer["id"])

    def wait_until_finished(self, container_id: str) -> None:
        """Step 2: poll the container until Meta has downloaded and processed the image."""
        waited = 0.0
        while True:
            status = self._call("GET", container_id, fields="status_code").get("status_code")
            if status == "FINISHED":
                return
            if status in ("ERROR", "EXPIRED"):
                raise InstagramError(f"container {container_id} ended with status {status}")
            if waited >= self.poll_timeout:
                raise InstagramError(f"container {container_id} not finished after {self.poll_timeout:.0f} s")
            self.sleep(self.poll_interval)
            waited += self.poll_interval

    def publish_container(self, container_id: str) -> str:
        """Step 3: publish the finished container, returns the media id."""
        return str(self._call("POST", f"{self.user_id}/media_publish", creation_id=container_id)["id"])

    def publish_image(self, image_url: str, caption: str) -> str:
        """All three steps for one image."""
        container_id = self.create_container(image_url, caption)
        self.wait_until_finished(container_id)
        return self.publish_container(container_id)

    def account_info(self) -> dict[str, Any]:
        """Username, account type and id of the token's account (`/me`)."""
        return self._call("GET", "me", fields="user_id,username,account_type")

    def publishing_quota(self) -> dict[str, Any]:
        """How many API posts were used in the last 24 h (`content_publishing_limit`)."""
        answer = self._call("GET", f"{self.user_id}/content_publishing_limit", fields="quota_usage,config")
        data = answer.get("data") or [{}]
        return data[0]

    def refresh_token(self) -> dict[str, Any]:
        """Extend a long-lived token by 60 days (it must be at least 24 h old and still valid)."""
        url = f"{self.host}/refresh_access_token"
        return self.http("GET", url, {"grant_type": "ig_refresh_token", "access_token": self.access_token})
