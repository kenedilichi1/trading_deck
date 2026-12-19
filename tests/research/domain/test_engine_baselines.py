"""The engine with the real baselines and the real block registry, on gappy FX-like bars
(opens away from the previous close, a varying spread, weekend gaps): every fill lies in
the bar's traded range, and nothing reads the future."""

import functools
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.research.domain.config import BacktestConfig
from desk.research.domain.engine import run_backtest
from desk.research.domain.result import BacktestResult
from desk.shared.domain.primitives import Side
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.domain.blocks.base import MarketContext, Permission
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.entry_signals import permitted_entries
from desk.strategies.domain.spec import Strategy, build_strategy, validate_spec
from desk.strategies.infrastructure.spec_file import load_spec_file
from tests.bar_fixtures import gappy_bars

EURUSD = INSTRUMENTS["EURUSD"]
BASELINES = REPO_ROOT / "strategies" / "baselines"
RUNNABLE = ["bollinger_reversion", "ema_crossover", "london_breakout", "turtle_breakout"]
BARS_PER_TIMEFRAME = {
    Timeframe.M15: 4000,
    Timeframe.H1: 3000,
    Timeframe.H4: 1500,
    Timeframe.D1: 600,
}
CONFIG = BacktestConfig()
SLIPPAGE = CONFIG.costs.slippage_pips * float(EURUSD.pip_size)
TOLERANCE = 1e-9


@functools.cache
def baseline(name: str) -> Strategy:
    report = validate_spec(load_spec_file(Path(BASELINES / f"{name}.yaml")), BLOCKS)
    assert report.spec is not None, report.errors
    return build_strategy(report.spec, BLOCKS)


@functools.cache
def bars_for(name: str, seed: int) -> pd.DataFrame:
    timeframe = baseline(name).spec.timeframe
    return gappy_bars(BARS_PER_TIMEFRAME[timeframe], timeframe, seed=seed)


@functools.cache
def full_run(name: str, seed: int) -> BacktestResult:
    return run_backtest(baseline(name), bars_for(name, seed), EURUSD, CONFIG)


def test_the_runnable_baselines_are_the_ones_without_unmet_data_needs() -> None:
    runnable = []
    for path in sorted(BASELINES.glob("*.yaml")):
        report = validate_spec(load_spec_file(path), BLOCKS)
        if not report.unmet_data:
            runnable.append(path.stem)
    assert runnable == RUNNABLE


@pytest.mark.parametrize("seed", [1, 2])
@pytest.mark.parametrize("name", RUNNABLE)
def test_every_fill_lies_within_the_bars_traded_range(name: str, seed: int) -> None:
    bars = bars_for(name, seed)
    result = full_run(name, seed)
    assert len(result.trades) >= 3, name  # guards against passing vacuously
    for trade in result.trades:
        entry, exit_ = bars.loc[trade.entry_time], bars.loc[trade.exit_time]
        if trade.side is Side.BUY:
            entry_range = (entry["ask_low"], entry["ask_high"] + SLIPPAGE)
            exit_range = (exit_["bid_low"] - SLIPPAGE, exit_["bid_high"])
        else:
            entry_range = (entry["bid_low"] - SLIPPAGE, entry["bid_high"])
            exit_range = (exit_["ask_low"], exit_["ask_high"] + SLIPPAGE)
        low, high = entry_range
        assert low - TOLERANCE <= trade.entry_price <= high + TOLERANCE, (name, trade)
        low, high = exit_range
        assert low - TOLERANCE <= trade.exit_price <= high + TOLERANCE, (name, trade)


def context(strategy: Strategy, bars: pd.DataFrame) -> MarketContext:
    return MarketContext(bars=bars, instrument=EURUSD, timeframe=strategy.spec.timeframe)


def permitted(strategy: Strategy, bars: pd.DataFrame) -> Permission:
    ctx = context(strategy, bars)
    return permitted_entries(strategy, ctx, strategy.entry.entries(ctx))


def cut_points(strategy: Strategy, bars: pd.DataFrame, rng: np.random.Generator) -> list[int]:
    """Random bars, plus bars just after the entry's raw signals: lookahead in choosing
    which signal to act on (e.g. once per day) only shows between two signals."""
    raw = strategy.entry.entries(context(strategy, bars))
    after_signals = np.flatnonzero(raw.long | raw.short) + 2
    after_signals = after_signals[after_signals < len(bars) - 1]
    picked = rng.choice(after_signals, size=min(10, len(after_signals)), replace=False)
    spread = rng.integers(len(bars) // 5, len(bars) - 1, size=6)
    return sorted({int(t) for t in (*picked, *spread)})


@pytest.mark.parametrize("name", RUNNABLE)
def test_real_baselines_never_read_the_future(name: str) -> None:
    # The signals the engine acts on, up to and including bar t, and everything the engine
    # has done by bar t's open, are the same whether or not bars after t exist.
    seed = 1
    bars = bars_for(name, seed)
    strategy = baseline(name)
    full = full_run(name, seed)
    full_signals = permitted(strategy, bars)
    assert full.trades
    for t in cut_points(strategy, bars, np.random.default_rng(7)):
        prefix = bars.iloc[: t + 1]
        signals = permitted(strategy, prefix)
        np.testing.assert_array_equal(signals.long, full_signals.long[: t + 1], err_msg=name)
        np.testing.assert_array_equal(signals.short, full_signals.short[: t + 1], err_msg=name)
        cut = run_backtest(strategy, prefix, EURUSD, CONFIG)
        before = bars.index[t]
        assert [x for x in cut.trades if x.exit_time < before] == [
            x for x in full.trades if x.exit_time < before
        ], (name, t)
        assert [s for s in cut.skipped if s.signal_time < before] == [
            s for s in full.skipped if s.signal_time < before
        ], (name, t)
        pd.testing.assert_series_equal(cut.equity.iloc[: t + 1], full.equity.iloc[: t + 1])
        assert list(cut.in_market[:t]) == list(full.in_market[:t])
