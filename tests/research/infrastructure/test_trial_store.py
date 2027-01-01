from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from desk.research.domain.trial import Trial, TrialKind, make_trial
from desk.research.infrastructure.trial_store import JsonlTrialStore


def _trial(
    strategy: str = "s",
    *,
    data_hash: str = "d1",
    kind: TrialKind = "backtest",
    symbol: str = "EURUSD",
    at: int = 1,
) -> Trial:
    return make_trial(
        strategy=strategy,
        spec_hash="h",
        symbol=symbol,
        timeframe="H1",
        kind=kind,
        recorded_at=datetime(2025, 1, at, tzinfo=UTC),
        data_hash=data_hash,
        returns=pd.Series([0.01, -0.01, 0.02], index=pd.date_range("2024-01-01", periods=3)),
        periods_per_year=252.0,
        settings={"risk_pct": 0.5},
    )


def test_a_missing_file_has_no_trials(tmp_path: Path) -> None:
    assert JsonlTrialStore(tmp_path / "runtime" / "t.jsonl").all() == []


def test_a_recorded_trial_is_read_back_whole(tmp_path: Path) -> None:
    store = JsonlTrialStore(tmp_path / "runtime" / "t.jsonl")  # the folder is made on demand
    trial = _trial()
    assert store.record(trial) is True
    assert JsonlTrialStore(tmp_path / "runtime" / "t.jsonl").all() == [trial]


def test_recording_the_same_result_twice_keeps_one_line(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    store = JsonlTrialStore(path)
    assert store.record(_trial()) is True
    assert store.record(_trial(at=2)) is False  # only the time differs
    assert JsonlTrialStore(path).record(_trial()) is False  # another instance, same file
    assert len(path.read_text().splitlines()) == 1


def test_a_rerun_on_new_data_updates_the_same_trial_and_the_file_only_grows(
    tmp_path: Path,
) -> None:
    path = tmp_path / "t.jsonl"
    store = JsonlTrialStore(path)
    store.record(_trial(data_hash="d1"))
    first_line = path.read_text().splitlines()[0]
    assert store.record(_trial(data_hash="d2", at=2)) is True
    lines = path.read_text().splitlines()
    assert lines[0] == first_line and len(lines) == 2  # append-only
    (latest,) = store.all()  # one trial: the latest result
    assert latest.data_hash == "d2"


def test_kinds_accumulate_across_runs_of_the_same_trial(tmp_path: Path) -> None:
    store = JsonlTrialStore(tmp_path / "t.jsonl")
    store.record(_trial(kind="backtest"))
    assert store.record(_trial(kind="baseline")) is True  # nothing else changed, but a new kind
    assert store.record(_trial(kind="baseline")) is False
    (trial,) = store.all()
    assert trial.kinds == ("backtest", "baseline")


def test_different_symbols_are_different_trials(tmp_path: Path) -> None:
    store = JsonlTrialStore(tmp_path / "t.jsonl")
    store.record(_trial(symbol="EURUSD"))
    store.record(_trial(symbol="GBPUSD"))
    assert len(store.all()) == 2


def test_a_torn_last_line_is_skipped_and_does_not_block_new_trials(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    store = JsonlTrialStore(path)
    store.record(_trial(symbol="EURUSD"))
    with path.open("a") as f:
        f.write('{"trial_id":"half-writ')  # a crash mid-write, no newline
    assert [t.symbol for t in store.all()] == ["EURUSD"]
    assert store.record(_trial(symbol="GBPUSD")) is True
    assert [t.symbol for t in store.all()] == ["EURUSD", "GBPUSD"]
