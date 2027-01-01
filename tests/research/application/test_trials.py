"""Recording runs as trials: what is written, and that a broken registry never breaks a run."""

from datetime import UTC, datetime

import pandas as pd

from desk.research.application.backtest import BacktestRun, backtest_bars, compare_with_baselines
from desk.research.application.trials import TrialRecorder
from desk.research.domain.config import BacktestConfig
from desk.research.domain.fingerprint import bars_hash
from desk.research.domain.trial import Trial
from desk.strategies.domain.spec import spec_hash
from tests.bar_fixtures import random_walk_bars
from tests.fake_blocks import FAKE_REGISTRY
from tests.research.application.test_backtest import POLICY, make_spec

NOW = datetime(2025, 3, 1, tzinfo=UTC)
BARS = random_walk_bars(1500, seed=7, freq="4h")


class MemoryStore:
    def __init__(self) -> None:
        self.trials: dict[str, Trial] = {}

    def record(self, trial: Trial) -> bool:
        new = trial.trial_id not in self.trials
        self.trials.setdefault(trial.trial_id, trial)
        return new

    def all(self) -> list[Trial]:
        return list(self.trials.values())


class BrokenStore:
    def record(self, trial: Trial) -> bool:
        raise OSError("disk full")

    def all(self) -> list[Trial]:
        return []


def _run(name: str = "candidate", fast: int = 20) -> BacktestRun:
    return backtest_bars(
        make_spec(name, fast), BARS, "EURUSD", FAKE_REGISTRY, BacktestConfig(), policy=POLICY
    )


def test_a_forex_backtest_is_recorded_with_its_provenance_and_return_stats() -> None:
    store = MemoryStore()
    run = _run()
    assert TrialRecorder(store, lambda: NOW).backtest(run) is True
    (trial,) = store.all()
    assert trial.strategy == "candidate" and trial.kinds == ("backtest",)
    assert trial.spec_hash == spec_hash(run.spec)
    assert (trial.symbol, trial.timeframe) == ("EURUSD", "H4")
    assert trial.data_hash == bars_hash(BARS)
    assert trial.data_start == BARS.index[0] and trial.data_end == BARS.index[-1]
    assert trial.recorded_at == NOW
    assert trial.periods_per_year == 252.0
    assert trial.n_obs is not None and trial.n_obs > 30
    assert trial.returns is not None and len(trial.returns) == trial.n_obs
    assert trial.settings["risk_pct"] == BacktestConfig().risk_pct and trial.params == {}


def test_the_same_run_twice_is_one_trial_and_another_setting_is_another() -> None:
    store = MemoryStore()
    recorder = TrialRecorder(store, lambda: NOW)
    recorder.backtest(_run())
    assert recorder.backtest(_run()) is False
    recorder.backtest(_run(fast=15))
    assert len(store.all()) == 2
    assert {t.strategy for t in store.all()} == {"candidate"}  # variants share the family


def test_a_failing_store_never_breaks_the_run() -> None:
    assert TrialRecorder(BrokenStore(), lambda: NOW).backtest(_run()) is False


def test_returns_from_a_given_curve_are_recorded_with_the_calendar_they_use() -> None:
    store = MemoryStore()
    returns = pd.Series(
        [0.01, -0.005, 0.002] * 20, index=pd.date_range("2024-01-01", periods=60, freq="D")
    )
    TrialRecorder(store, lambda: NOW).curve(
        _run().spec,
        "BTCUSDT",
        kind="variant",
        returns=returns,
        periods_per_year=365.0,
        data_hash="abc",
        start=BARS.index[0].to_pydatetime(),
        end=BARS.index[-1].to_pydatetime(),
        params={"n_folds": 4},
    )
    (trial,) = store.all()
    assert trial.kinds == ("variant",) and trial.periods_per_year == 365.0
    assert trial.symbol == "BTCUSDT" and trial.params == {"n_folds": 4}


def test_a_trial_without_returns_still_counts() -> None:
    store = MemoryStore()
    TrialRecorder(store, lambda: NOW).curve(
        _run().spec, "BTCUSDT", kind="ablation", returns=None, params={"without": "adx"}
    )
    (trial,) = store.all()
    assert trial.kinds == ("ablation",) and trial.sharpe is None and trial.n_obs is None


def test_baseline_runs_inside_a_comparison_are_reported_as_they_happen() -> None:
    from desk.research.application.backtest import BacktestRun

    run = _run("candidate")
    baseline = make_spec("a_baseline", fast=10)
    seen: list[BacktestRun] = []
    compare_with_baselines(
        run,
        BARS,
        [baseline],
        FAKE_REGISTRY,
        BacktestConfig(),
        policy=POLICY,
        on_run=seen.append,
    )
    assert [r.spec.name for r in seen] == ["a_baseline"]
    store = MemoryStore()
    TrialRecorder(store, lambda: NOW).backtest(seen[0], kind="baseline")
    assert store.all()[0].kinds == ("baseline",) and store.all()[0].strategy == "a_baseline"
