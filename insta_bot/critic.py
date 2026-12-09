"""Critic step: the Designer looks at the generated image (vision) and rates it 1-10."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path

from harness.agent import extract_json
from harness.llm import LLMClient

from .prompts import CRITIC


@dataclass
class Review:
    """Result of one critic call."""

    score: int
    reasons: str
    improved_prompt: str
    format_error: bool = False


def image_data_url(path: str | Path) -> str:
    """Encode an image file as a base64 data URL (Basalt accepts this in `image_url`)."""
    path = Path(path)
    mime = "image/jpeg" if path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"


def review_image(llm: LLMClient, image_path: str | Path, topic: str, image_prompt: str) -> Review:
    """Ask the vision model to rate the image. Unparseable answers count as score 0 (-> retry)."""
    messages = [
        {"role": "system", "content": CRITIC},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": f"Idea: {topic}\nImage prompt used: {image_prompt}"},
                {"type": "image_url", "image_url": {"url": image_data_url(image_path)}},
            ],
        },
    ]
    reply = llm.chat(messages)
    data = extract_json(reply.content)
    try:
        score = int(data["score"])  # type: ignore[index]
    except (TypeError, KeyError, ValueError):
        return Review(0, f"critic answer was not valid JSON: {reply.content[:200]}", image_prompt, format_error=True)
    score = max(1, min(10, score))
    improved = str(data.get("improved_prompt") or image_prompt).strip()
    return Review(score, str(data.get("reasons", "")).strip(), improved)
