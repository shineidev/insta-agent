"""The concrete tools of the three agent roles.

All tools share one `RunState` object: what the Planner saves, the Designer reads,
and so on. File paths are never chosen by the model - the tools decide where things
are written (always inside `output/`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from harness.tools import ToolRegistry

from .guardrails import build_caption, has_disclosure
from .history import History


@dataclass
class RunState:
    """Everything one run produces, filled step by step by the roles and the pipeline."""

    run_id: str
    output_dir: Path
    topic: str | None = None
    concept: str | None = None
    image_prompt: str | None = None
    final_image: Path | None = None
    caption: str | None = None
    draft_id: str | None = None
    media_id: str | None = None
    critic_scores: list[int] = field(default_factory=list)


# Hard limits for the caption text written by the model (before hashtags + disclosure),
# per caption style. Long explanations are not read to the end (Tobias, 2026-12-10).
MAX_CAPTION_TEXT_CHARS = {"simple": 450, "professor": 800}

PublishFn = Callable[[Path, str], str]  # (image_path, caption) -> media id


def planner_tools(state: RunState, history: History) -> ToolRegistry:
    """Tools for the Planner: look at history, save one new idea."""
    registry = ToolRegistry()

    @registry.register()
    def get_recent_posts(limit: int = 20) -> list[str]:
        """Return the topics of the most recent posts, newest first.

        Args:
            limit: how many topics to return (max 50)
        """
        return history.recent_topics(min(max(limit, 1), 50))

    @registry.register()
    def save_idea(topic: str, concept: str) -> str:
        """Save the idea for today's post. Rejected if the topic is too similar to an earlier one.

        Args:
            topic: the absurd scene in max 12 words, e.g. "pigeon as CEO in a board meeting"
            concept: 2-3 sentences describing the scene, the joke and the mood
        """
        if len(topic.split()) > 12:
            raise ValueError("topic must be at most 12 words")
        similar = history.find_similar(topic)
        if similar:
            raise ValueError(f"duplicate: too similar to earlier topic '{similar}'. Pick a different idea.")
        state.topic, state.concept = topic.strip(), concept.strip()
        return f"idea saved: {state.topic}"

    return registry


def designer_tools(state: RunState) -> ToolRegistry:
    """Tools for the Designer: save the image prompt."""
    registry = ToolRegistry()

    @registry.register()
    def save_image_prompt(image_prompt: str) -> str:
        """Save the text-to-image prompt for today's post.

        Args:
            image_prompt: one English paragraph, 60-120 words
        """
        words = len(image_prompt.split())
        if words < 15:
            raise ValueError(f"prompt too short ({words} words), describe subject, setting and photo style")
        if words > 200:
            raise ValueError(f"prompt too long ({words} words), keep it under 200")
        state.image_prompt = image_prompt.strip()
        return "image prompt saved"

    return registry


def publisher_tools(state: RunState, publish_fn: PublishFn, caption_style: str = "simple") -> ToolRegistry:
    """Tools for the Publisher: save a draft (guardrails), publish it (approval gate)."""
    registry = ToolRegistry()
    drafts_dir = state.output_dir / "drafts"
    max_chars = MAX_CAPTION_TEXT_CHARS[caption_style]

    @registry.register()
    def save_draft(caption: str, hashtags: list[str]) -> str:
        """Save the post draft. The AI disclosure is added automatically. Returns the draft id.

        Args:
            caption: punchline + deadpan over-explanation of the joke, English, no hashtags
            hashtags: 3-8 hashtags, e.g. ["#absurd", "#pigeon"]
        """
        if state.final_image is None:
            raise RuntimeError("no approved image yet")
        if len(caption) > max_chars:
            raise ValueError(
                f"caption too long: {len(caption)} > {max_chars} characters. "
                "Shorten the explanation, keep only the funniest details."
            )
        full_caption = build_caption(caption, hashtags)  # raises CaptionError -> model sees why
        state.caption = full_caption
        state.draft_id = f"{state.run_id}"
        drafts_dir.mkdir(parents=True, exist_ok=True)
        draft = {"id": state.draft_id, "topic": state.topic, "image": str(state.final_image), "caption": full_caption}
        (drafts_dir / f"{state.draft_id}.json").write_text(json.dumps(draft, indent=2, ensure_ascii=False), encoding="utf-8")
        return state.draft_id

    # requires_approval: the harness asks the human before this runs (unless --auto).
    @registry.register(requires_approval=True)
    def publish_post() -> str:
        """Publish the saved draft (image + caption) to Instagram. Returns the media id."""
        if state.draft_id is None or state.caption is None or state.final_image is None:
            raise ValueError("no draft saved yet, call save_draft first")
        if not has_disclosure(state.caption):  # last line of defence for AI labeling
            raise RuntimeError("caption lost the AI disclosure, refusing to publish")
        state.media_id = publish_fn(state.final_image, state.caption)
        return state.media_id

    return registry
