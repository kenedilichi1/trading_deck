from pathlib import Path

import pytest

from desk.entrypoints import cli


@pytest.fixture(autouse=True)
def private_trial_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """`desk backtest` records trials; in tests they go to a temporary file, never runtime/."""
    path = tmp_path / "trial-registry" / "research_trials.jsonl"
    monkeypatch.setattr(cli, "TRIALS_PATH", path, raising=False)
    return path
