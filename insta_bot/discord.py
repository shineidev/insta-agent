"""Discord publisher: posts the finished draft (image + caption) to a channel via webhook.

Used as a review / staging target before (or instead of) Instagram. A webhook needs
no bot account: Channel settings -> Integrations -> Webhooks -> New Webhook -> Copy URL.
The URL is a secret (anyone with it can post), so it is read only from the environment.
"""

from __future__ import annotations

import json
import uuid
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

PostFn = Callable[[str, bytes, str], dict[str, Any]]  # (url, body, content_type) -> JSON answer
EMBED_DESCRIPTION_LIMIT = 4096  # Discord limit; Instagram captions are at most 2200 chars anyway


class DiscordError(RuntimeError):
    """Discord rejected the webhook call."""


def multipart_body(fields: dict[str, str], file_field: str, file_path: Path) -> tuple[bytes, str]:
    """Build a multipart/form-data body by hand (stdlib only). Returns (body, content_type)."""
    boundary = uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n'
            f"Content-Type: application/json\r\n\r\n{value}\r\n".encode()
        )
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{file_path.name}"\r\n'
        f"Content-Type: image/jpeg\r\n\r\n".encode()
        + file_path.read_bytes()
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def http_post(url: str, body: bytes, content_type: str) -> dict[str, Any]:
    """POST the body and return Discord's JSON answer."""
    request = urllib.request.Request(
        url, data=body, method="POST", headers={"Content-Type": content_type, "User-Agent": "insta-agent"}
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode() or "{}")
    except urllib.error.HTTPError as error:
        raise DiscordError(f"HTTP {error.code} from Discord: {error.read().decode(errors='replace')[:300]}") from error


@dataclass
class DiscordWebhook:
    """Posts one image with its caption as an embed to a Discord channel."""

    webhook_url: str
    username: str = "insta-agent"
    post: PostFn = http_post

    def publish(self, image_path: Path, caption: str, title: str = "New post draft") -> str:
        """Send the image and caption; returns the Discord message id."""
        payload = {
            "username": self.username,
            "embeds": [
                {
                    "title": title,
                    "description": caption[:EMBED_DESCRIPTION_LIMIT],
                    "image": {"url": f"attachment://{image_path.name}"},  # show the uploaded file in the embed
                }
            ],
            "allowed_mentions": {"parse": []},  # never ping anyone
        }
        body, content_type = multipart_body({"payload_json": json.dumps(payload)}, "files[0]", image_path)
        # ?wait=true makes Discord return the created message (with its id)
        answer = self.post(f"{self.webhook_url}?wait=true", body, content_type)
        if "id" not in answer:
            raise DiscordError(f"unexpected answer from Discord: {answer}")
        return f"discord:{answer['id']}"
