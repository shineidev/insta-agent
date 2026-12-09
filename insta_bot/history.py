"""Topic history (`output/history.json`): the agent's long-term memory against repeats."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

STOPWORDS = {"a", "an", "the", "as", "in", "on", "of", "at", "and", "with", "to", "who", "is", "for", "his", "her"}


def _words(text: str) -> set[str]:
    """Content words of a topic, lowercased, without stopwords and trailing plural 's'."""
    words = re.findall(r"[a-z]+", text.lower())
    return {w.rstrip("s") for w in words if w not in STOPWORDS and len(w) > 2}


def similarity(a: str, b: str) -> float:
    """Jaccard overlap of content words (0 = nothing shared, 1 = same words)."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


class History:
    """Past posts, newest last. Stored as a JSON list of dicts."""

    def __init__(self, path: str | Path, duplicate_threshold: float = 0.5) -> None:
        self.path = Path(path)
        self.duplicate_threshold = duplicate_threshold

    def load(self) -> list[dict[str, Any]]:
        """All entries (empty list if the file does not exist yet)."""
        if not self.path.exists():
            return []
        return json.loads(self.path.read_text(encoding="utf-8"))

    def recent_topics(self, n: int = 20) -> list[str]:
        """The last `n` topics, newest first."""
        return [entry["topic"] for entry in reversed(self.load()[-n:])]

    def find_similar(self, topic: str) -> str | None:
        """Return an earlier topic that is too similar, or None."""
        for old in self.recent_topics(n=200):
            if similarity(topic, old) >= self.duplicate_threshold:
                return old
        return None

    def add(self, topic: str, status: str, **extra: Any) -> None:
        """Append an entry. Only published / dry-run posts count as used topics."""
        entries = self.load()
        entries.append({"topic": topic, "status": status, "date": datetime.now().isoformat(timespec="seconds"), **extra})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")
