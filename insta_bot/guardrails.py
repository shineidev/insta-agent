"""Caption guardrails, enforced in code (not only in prompts).

- 3-8 hashtags, each a single "#word"
- caption <= 2200 characters (Instagram limit), disclosure included
- AI disclosure ("AI-generated" + #aigenerated) is always present
"""

from __future__ import annotations

import re

MAX_CAPTION_CHARS = 2200
MIN_HASHTAGS, MAX_HASHTAGS = 3, 8
DISCLOSURE_TEXT = "AI-generated image."
DISCLOSURE_TAG = "#aigenerated"
HASHTAG_RE = re.compile(r"^#[A-Za-z0-9_]{1,60}$")


class CaptionError(ValueError):
    """The caption breaks a guardrail; the message is shown to the model so it can fix it."""


def normalize_hashtags(hashtags: list[str]) -> list[str]:
    """Add missing '#', drop duplicates (case-insensitive) and the disclosure tag (added later)."""
    seen: set[str] = set()
    result: list[str] = []
    for raw in hashtags:
        tag = raw.strip()
        if not tag:
            continue
        if not tag.startswith("#"):
            tag = "#" + tag
        key = tag.lower()
        if key == DISCLOSURE_TAG or key in seen:
            continue
        seen.add(key)
        result.append(tag)
    return result


def build_caption(text: str, hashtags: list[str]) -> str:
    """Return the final caption with disclosure and hashtags, or raise CaptionError."""
    text = text.strip()
    if not text:
        raise CaptionError("caption text is empty")
    tags = normalize_hashtags(hashtags)
    invalid = [t for t in tags if not HASHTAG_RE.match(t)]
    if invalid:
        raise CaptionError(f"invalid hashtags (letters, digits, _ only, no spaces): {invalid}")
    if not MIN_HASHTAGS <= len(tags) <= MAX_HASHTAGS:
        raise CaptionError(f"use {MIN_HASHTAGS}-{MAX_HASHTAGS} hashtags (excluding {DISCLOSURE_TAG}), got {len(tags)}")
    if "#" in text:
        raise CaptionError("put hashtags only in the hashtags list, not in the caption text")

    # The disclosure is appended here, so no prompt or model can remove it.
    caption = f"{text}\n\n{DISCLOSURE_TEXT}\n{' '.join(tags)} {DISCLOSURE_TAG}"
    if len(caption) > MAX_CAPTION_CHARS:
        raise CaptionError(f"caption too long: {len(caption)} > {MAX_CAPTION_CHARS} characters")
    return caption


def has_disclosure(caption: str) -> bool:
    """Final check right before publishing."""
    return DISCLOSURE_TEXT in caption and DISCLOSURE_TAG in caption.lower()
