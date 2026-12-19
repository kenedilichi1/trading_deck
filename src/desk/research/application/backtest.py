"""Backtest use cases: run a spec on stored or given bars, and compare it with the baselines."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from desk.market_data.domain.instrument import get_instrument
from desk.research.application.ports import BarReader
from desk.research.domain.config import BacktestConfig
from desk.research.domain.engine import run_backtest
from desk.research.domain.fingerprint import bars_hash
from desk.research.domain.result import BacktestResult
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.domain.spec import StrategySpec, build_strategy, check_spec


class NoBars(Exception):
    pass


class DataNotAvailable(Exception):
    """The spec needs data the desk doesn't have yet (e.g. rate_differential before M4)."""


@dataclass(frozen=True)
class BacktestRun:
    spec: StrategySpec
    pair: str
    config: BacktestConfig
    start: datetime | None  # the range asked for: start inclusive, end exclusive
    end: datetime | None
    first_bar: datetime
    last_bar: datetime
    bars: int
    data_hash: str
    result: BacktestResult


@dataclass(frozen=True)
class BaselineComparison:
    candidate: str
    pair: str
    timeframe: str
    currency: str
    candidate_net_pnl: float
    baseline: str | None  # the best baseline by net P&L; None when none matches
    baseline_net_pnl: float | None
    beats: bool | None

    @property
    def verdict(self) -> str:
        where = f"on {self.pair} {self.timeframe}"
        if self.baseline is None or self.baseline_net_pnl is None:
            return f"no baseline {where} to compare with (none on this timeframe)"
        word = "BEATS" if self.beats else "does NOT beat"
        return (
            f"{self.candidate} {word} the best baseline, {self.baseline}, {where}:"
            f" net P&L {self.candidate_net_pnl:,.2f} vs {self.baseline_net_pnl:,.2f}"
            f" {self.currency} (net of costs, same bars)"
        )


def backtest_bars(
    spec: StrategySpec,
    bars: pd.DataFrame,
    pair: str,
    registry: Mapping[str, BlockDefinition],
    config: BacktestConfig,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
) -> BacktestRun:
    """Run `spec` on a validated bar frame of `pair` at the spec's timeframe."""
    instrument = get_instrument(pair)
    unmet = check_spec(spec, registry).unmet_data
    if unmet:
        raise DataNotAvailable(
            f"{spec.name} needs {', '.join(unmet)} data, which is not available yet (M4)"
        )
    strategy = build_strategy(spec, registry)
    if bars.empty:
        raise NoBars(f"no {pair} {spec.timeframe} bars to backtest")
    index = bars.index
    assert isinstance(index, pd.DatetimeIndex)
    return BacktestRun(
        spec=spec,
        pair=pair,
        config=config,
        start=start,
        end=end,
        first_bar=index[0].to_pydatetime(),
        last_bar=index[-1].to_pydatetime(),
        bars=len(bars),
        data_hash=bars_hash(bars),
        result=run_backtest(strategy, bars, instrument, config),
    )


def read_bars(
    store: BarReader,
    pair: str,
    spec: StrategySpec,
    start: datetime | None = None,
    end: datetime | None = None,
) -> pd.DataFrame:
    """Bars of `pair` at the spec's timeframe with open time in [start, end)."""
    bars = store.read(pair, spec.timeframe, start, end)
    index = bars.index
    keep = pd.Series(True, index=index)
    if start is not None:
        keep &= index >= pd.Timestamp(start)
    if end is not None:
        keep &= index < pd.Timestamp(end)
    bars = bars.loc[keep.to_numpy()]
    if bars.empty:
        raise NoBars(
            f"no {pair} {spec.timeframe} bars in the range asked for;"
            f" fetch them first with `desk data fetch --symbol {pair}`"
        )
    return bars


def backtest_spec(
    spec: StrategySpec,
    store: BarReader,
    registry: Mapping[str, BlockDefinition],
    config: BacktestConfig,
    *,
    pair: str,
    start: datetime | None = None,
    end: datetime | None = None,
) -> BacktestRun:
    bars = read_bars(store, pair, spec, start, end)
    return backtest_bars(spec, bars, pair, registry, config, start=start, end=end)


def compare_with_baselines(
    run: BacktestRun,
    bars: pd.DataFrame,
    baselines: Sequence[StrategySpec],
    registry: Mapping[str, BlockDefinition],
    config: BacktestConfig,
) -> BaselineComparison:
    """Run each baseline with the run's pair and timeframe on the same bars; the best by net
    P&L is the one to beat. Baselines needing unavailable data are left out."""
    nets: dict[str, float] = {}
    for baseline in baselines:
        if not _comparable(baseline, run, registry):
            continue
        result = backtest_bars(baseline, bars, run.pair, registry, config)
        nets[baseline.name] = result.result.metrics.net_pnl
    best = max(sorted(nets), key=lambda name: nets[name], default=None)
    candidate_net = run.result.metrics.net_pnl
    return BaselineComparison(
        candidate=run.spec.name,
        pair=run.pair,
        timeframe=str(run.spec.timeframe),
        currency=config.account_currency,
        candidate_net_pnl=candidate_net,
        baseline=best,
        baseline_net_pnl=None if best is None else nets[best],
        beats=None if best is None else candidate_net > nets[best],
    )


def _comparable(
    baseline: StrategySpec, run: BacktestRun, registry: Mapping[str, BlockDefinition]
) -> bool:
    report = check_spec(baseline, registry)
    return (
        report.ok
        and not report.unmet_data
        and baseline.name != run.spec.name
        and baseline.timeframe is run.spec.timeframe
        and run.pair in baseline.pairs
    )
