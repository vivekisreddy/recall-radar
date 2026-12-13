"""The command line, end to end against the test database."""

from pathlib import Path

import pytest

from recall_radar import cli

SAMPLES = Path(__file__).resolve().parents[2] / "research/api-exploration/data/samples"


def test_seed_extract_stats(db, capsys):
    cli.main(["seed", str(SAMPLES)])
    assert "seeded: 60 new" in capsys.readouterr().out  # 20 per agency
    cli.main(["extract", "--dry-run"])
    out = capsys.readouterr().out
    assert "pending: 40 recalls" in out and "claude-haiku-5-5 batch" in out

    cli.main(["extract", "--extractor", "regex"])
    assert "regex-v1: 40 recalls" in capsys.readouterr().out

    cli.main(["stats"])
    out = capsys.readouterr().out
    assert "structured recalls: 60 / 20,000 gate -> not yet" in out


def test_eval_regex(db, capsys, tmp_path):
    report = tmp_path / "r.json"
    cli.main(["eval", "--extractor", "regex", "--save", "--report", str(report)])
    out = capsys.readouterr().out
    assert "extractor: regex-v1" in out and report.exists()


def test_claude_without_key_exits_cleanly(db, monkeypatch):
    from recall_radar.config import get_settings

    monkeypatch.setattr(get_settings(), "anthropic_api_key", None)
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"):
        cli.main(["extract", "--limit", "1"])
