import csv

from insta_bot.pipeline import RUN_LOG_FIELDS
from insta_bot.stats import format_report, read_runs, summarize
from main import main


def row(status, scores, total, topic="pigeon CEO", **extra):
    base = {field: "" for field in RUN_LOG_FIELDS}
    base.update(timestamp="2026-12-10T12:13:45", status=status, critic_scores=scores, total_seconds=str(total),
                topic=topic, llm_seconds="40", imagegen_seconds="80", basalt_restart_seconds="40",
                tokens_per_s="50", retries=str(max(len(scores.split()) - 1, 0)))
    base.update(extra)
    return base


ROWS = [
    row("failed", "", 1.2, topic="", error="HTTPError 503"),
    row("dry_run", "6 7", 312),
    row("published", "3 5 7", 507, topic="snail mail"),
    row("published", "8", 208, topic="goat"),
]


def test_summarize_counts_and_averages():
    stats = summarize(ROWS)
    assert stats.total == 4
    assert stats.by_status == {"published": 2, "failed": 1, "dry_run": 1}
    assert stats.success_rate == 75.0
    assert stats.averages["total time (s)"] == round((312 + 507 + 208) / 3, 1)  # failed run excluded
    assert stats.averages["critic score, first image"] == round((6 + 3 + 8) / 3, 1)
    assert stats.averages["critic score, posted image"] == round((7 + 7 + 8) / 3, 1)
    assert stats.first_try_approved == round(100 / 3, 1)


def test_report_lists_last_runs():
    report = format_report(ROWS, last=2)
    assert "Runs: 4" in report and "Last 2 runs" in report
    assert "snail mail" in report and "goat" in report and "HTTPError" not in report


def test_empty_log():
    assert summarize([]).total == 0
    assert "No runs yet" in format_report([])


def test_stats_command_reads_runs_csv(tmp_path, capsys):
    out = tmp_path / "output"
    out.mkdir()
    with (out / "runs.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=RUN_LOG_FIELDS)
        writer.writeheader()
        writer.writerows(ROWS)
    config = tmp_path / "config.toml"
    config.write_text(f'[paths]\noutput_dir = "{out.as_posix()}"\n', encoding="utf-8")
    assert len(read_runs(out / "runs.csv")) == 4
    assert main(["--config", str(config), "stats", "--last", "3"]) == 0
    assert "success rate: 75.0%" in capsys.readouterr().out
