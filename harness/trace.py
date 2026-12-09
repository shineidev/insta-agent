"""JSONL trace: one line per event, so every run can be replayed and analysed."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


class Tracer:
    """Appends events to a JSONL file. With `path=None` it only keeps them in memory."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else None
        self.events: list[dict[str, Any]] = []
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, kind: str, **data: Any) -> None:
        """Record one event, e.g. `tracer.log("tool", name="save_idea", ok=True)`."""
        event = {"ts": round(time.time(), 3), "kind": kind, **data}
        self.events.append(event)
        if self.path:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
