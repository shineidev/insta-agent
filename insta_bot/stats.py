"""Summary of all runs (`output/runs.csv`) for `main.py stats`.

Pure functions on the CSV rows, so they are easy to test and to explain:
read_runs() -> summarize() -> format_report().
"""

from __future__ import annotations

import csv
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

SUCCESS = ("published", "dry_run")  # a post was produced (dry_run = everything except sending)


def read_runs(path: Path) -> list[dict[str, str]]:
    """Return all rows of runs.csv (empty list if there were no runs yet)."""
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _number(value: str | None) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


def _average(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


def _scores(row: dict[str, str]) -> list[int]:
    return [int(s) for s in (row.get("critic_scores") or "").split() if s.isdigit()]


@dataclass
class RunStats:
    """Aggregated numbers over all runs."""

    total: int = 0
    by_status: dict[str, int] = field(default_factory=dict)
    success_rate: float | None = None  # in percent
    averages: dict[str, float | None] = field(default_factory=dict)
    first_try_approved: float | None = None  # percent of runs whose first image passed the critic


def summarize(rows: list[dict[str, str]]) -> RunStats:
    """Aggregate the run log: counts per status, success rate, averages over successful runs."""
    stats = RunStats(total=len(rows))
    if not rows:
        return stats
    stats.by_status = dict(Counter(row.get("status", "?") for row in rows).most_common())
    successful = [row for row in rows if row.get("status") in SUCCESS]
    stats.success_rate = round(100 * len(successful) / len(rows), 1)

    # Timing averages only over successful runs: a failed run (e.g. Basalt not ready) would distort them.
    columns = {
        "total_seconds": "total time (s)",
        "llm_seconds": "LLM time (s)",
        "imagegen_seconds": "image generation (s)",
        "basalt_restart_seconds": "GPU switching (s)",
        "tokens_per_s": "tokens/s (whole LLM time)",
        "retries": "critic retries",
    }
    for column, label in columns.items():
        values = [v for v in (_number(row.get(column)) for row in successful) if v is not None]
        stats.averages[label] = _average(values)

    first = [scores[0] for scores in map(_scores, rows) if scores]
    final = [scores[-1] for scores in map(_scores, successful) if scores]
    stats.averages["critic score, first image"] = _average([float(s) for s in first])
    stats.averages["critic score, posted image"] = _average([float(s) for s in final])
    with_scores = [scores for scores in map(_scores, rows) if scores]
    if with_scores:
        passed = sum(1 for scores in with_scores if len(scores) == 1 and row_passed(scores))
        stats.first_try_approved = round(100 * passed / len(with_scores), 1)
    return stats


def row_passed(scores: list[int], min_score: int = 7) -> bool:
    """True if the last critic score reached the threshold."""
    return bool(scores) and scores[-1] >= min_score


def format_report(rows: list[dict[str, str]], last: int = 10) -> str:
    """Human-readable report: overview, averages and a table of the last runs."""
    if not rows:
        return "No runs yet (output/runs.csv is missing or empty)."
    stats = summarize(rows)
    lines = [f"Runs: {stats.total}   success rate: {stats.success_rate}% (published + dry_run)"]
    lines.append("Status: " + ", ".join(f"{status} {count}" for status, count in stats.by_status.items()))
    if stats.first_try_approved is not None:
        lines.append(f"First image approved by the critic: {stats.first_try_approved}%")
    lines.append("")
    lines.append("Averages (successful runs):")
    for label, value in stats.averages.items():
        lines.append(f"  {label:<28} {'-' if value is None else value}")
    lines.append("")
    lines.append(f"Last {min(last, len(rows))} runs:")
    lines.append(f"  {'date':<16} {'status':<10} {'critic':<8} {'sec':>6}  topic")
    for row in rows[-last:]:
        date = (row.get("timestamp") or "")[:16].replace("T", " ")
        seconds = _number(row.get("total_seconds"))
        lines.append(
            f"  {date:<16} {row.get('status', ''):<10} {row.get('critic_scores', '') or '-':<8} "
            f"{'-' if seconds is None else round(seconds):>6}  {(row.get('topic') or row.get('error') or '')[:60]}"
        )
    return "\n".join(lines)
