from datetime import UTC, datetime
from typing import Any

import pandas as pd
import pytest

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.research.application.backtest import (
    DataNotAvailable,
    NoBars,
    backtest_bars,
    backtest_spec,
    compare_with_baselines,
)
from desk.research.domain.config import BacktestConfig
from desk.research.domain.engine import run_backtest
from desk.research.domain.fingerprint import bars_hash
from desk.strategies.domain.spec import InvalidSpec, StrategySpec, build_strategy
from tests.bar_fixtures import random_walk_bars
from tests.fake_blocks import FAKE_REGISTRY
from tests.strategies.domain.test_spec import valid_raw

BARS = random_walk_bars(800, seed=7, freq="4h")


def make_spec(name: str = "candidate", fast: int = 20, **changes: Any) -> StrategySpec:
    raw = valid_raw()
    raw["name"] = name
    raw["entry"]["params"]["fast"] = fast
    raw["exits"] = [{"block": "time_stop", "params": {"bars": 6}}]
    raw.update(changes)
    return StrategySpec.model_validate(raw)


class FakeStore:
    """Returns its whole frame whatever the range, so the use case must slice it itself."""

    def __init__(self, frames: dict[tuple[str, Timeframe], pd.DataFrame]) -> None:
        self.frames = frames
        self.calls: list[tuple[str, Timeframe, datetime | None, datetime | None]] = []

    def read(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        self.calls.append((symbol, timeframe, start, end))
        return self.frames.get((symbol, timeframe), BARS.iloc[:0])


def test_backtest_bars_runs_the_engine_and_records_provenance() -> None:
    spec, config = make_spec(), BacktestConfig()
    run = backtest_bars(spec, BARS, "EURUSD", FAKE_REGISTRY, config)
    direct = run_backtest(build_strategy(spec, FAKE_REGISTRY), BARS, INSTRUMENTS["EURUSD"], config)
    assert run.result.trades == direct.trades
    assert run.result.trades  # the fixture produces trades
    assert (run.spec, run.pair, run.config) == (spec, "EURUSD", config)
    assert run.data_hash == bars_hash(BARS)
    assert (run.first_bar, run.last_bar, run.bars) == (BARS.index[0], BARS.index[-1], 800)


def test_backtest_spec_reads_the_store_and_slices_start_inclusive_end_exclusive() -> None:
    store = FakeStore({("EURUSD", Timeframe.H4): BARS})
    start, end = BARS.index[100].to_pydatetime(), BARS.index[500].to_pydatetime()
    run = backtest_spec(
        make_spec(), store, FAKE_REGISTRY, BacktestConfig(), pair="EURUSD", start=start, end=end
    )
    assert store.calls == [("EURUSD", Timeframe.H4, start, end)]
    assert (run.first_bar, run.last_bar, run.bars) == (BARS.index[100], BARS.index[499], 400)
    assert (run.start, run.end) == (start, end)
    assert run.data_hash == bars_hash(BARS.iloc[100:500])


def test_same_inputs_same_results() -> None:
    store = FakeStore({("EURUSD", Timeframe.H4): BARS})
    a = backtest_spec(make_spec(), store, FAKE_REGISTRY, BacktestConfig(), pair="EURUSD")
    b = backtest_spec(make_spec(), store, FAKE_REGISTRY, BacktestConfig(), pair="EURUSD")
    assert a.result.trades == b.result.trades
    assert a.result.metrics == b.result.metrics
    assert a.data_hash == b.data_hash


def test_no_bars_says_what_to_fetch() -> None:
    store = FakeStore({})
    with pytest.raises(NoBars, match=r"no EURUSD H4 bars.*desk data fetch"):
        backtest_spec(make_spec(), store, FAKE_REGISTRY, BacktestConfig(), pair="EURUSD")


def test_unknown_pair() -> None:
    with pytest.raises(KeyError, match="XAUUSD"):
        backtest_bars(make_spec(), BARS, "XAUUSD", FAKE_REGISTRY, BacktestConfig())


def test_unmet_data_needs_are_refused_with_the_reason() -> None:
    spec = make_spec(filters=[{"block": "carry_filter", "params": {}}])
    with pytest.raises(DataNotAvailable, match="rate_differential"):
        backtest_bars(spec, BARS, "EURUSD", FAKE_REGISTRY, BacktestConfig())


def test_invalid_spec_is_refused() -> None:
    spec = make_spec(entry={"block": "nope"})
    with pytest.raises(InvalidSpec):
        backtest_bars(spec, BARS, "EURUSD", FAKE_REGISTRY, BacktestConfig())


# --- comparison with the baselines -------------------------------------------------------


def test_compares_with_the_best_matching_baseline_on_the_same_bars() -> None:
    config = BacktestConfig()
    candidate = backtest_bars(make_spec(fast=20), BARS, "EURUSD", FAKE_REGISTRY, config)
    baselines = [
        make_spec("base_a", fast=10),
        make_spec("base_b", fast=30),
        make_spec("other_tf", fast=5, timeframe="D1"),
        make_spec("other_pair", fast=5, pairs=["GBPUSD"]),
        make_spec("needs_rates", fast=5, filters=[{"block": "carry_filter", "params": {}}]),
        make_spec("candidate", fast=5),  # the candidate itself, when it is a baseline
    ]
    comparison = compare_with_baselines(candidate, BARS, baselines, FAKE_REGISTRY, config)

    nets = {
        name: backtest_bars(
            make_spec(name, fast=f), BARS, "EURUSD", FAKE_REGISTRY, config
        ).result.metrics.net_pnl
        for name, f in (("base_a", 10), ("base_b", 30))
    }
    best = max(nets, key=lambda n: nets[n])
    assert comparison.baseline == best
    assert comparison.baseline_net_pnl == pytest.approx(nets[best])
    assert comparison.candidate_net_pnl == pytest.approx(candidate.result.metrics.net_pnl)
    assert comparison.beats == (candidate.result.metrics.net_pnl > nets[best])
    word = "BEATS" if comparison.beats else "does NOT beat"
    assert comparison.verdict.startswith(
        f"candidate {word} the best baseline, {best}, on EURUSD H4"
    )


def test_verdict_wording() -> None:
    config = BacktestConfig()
    candidate = backtest_bars(make_spec(), BARS, "EURUSD", FAKE_REGISTRY, config)
    none = compare_with_baselines(candidate, BARS, [], FAKE_REGISTRY, config)
    assert (none.baseline, none.beats) == (None, None)
    assert none.verdict == "no baseline on EURUSD H4 to compare with (none on this timeframe)"


def test_period_is_reported_in_utc() -> None:
    run = backtest_bars(make_spec(), BARS, "EURUSD", FAKE_REGISTRY, BacktestConfig())
    assert run.first_bar.tzinfo is not None
    assert run.first_bar == datetime(2024, 1, 1, tzinfo=UTC)
