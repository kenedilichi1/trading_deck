"""Random-entry benchmark and filter ablation study for crypto strategies (pure domain).

- `run_random_entry_benchmark`: compares a strategy against N seeded random-entry trials
  with the same direction, trade count, stop rule, exit rules, and realistic costs.
- `run_ablation_study`: evaluates the full strategy vs dropping each filter one at a time
  on the provided out-of-sample bar slice, net of costs.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd
from pydantic import Field

from desk.market_data.domain.funding import FundingRate
from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS, Instrument
from desk.research.domain.crypto_backtest import (
    CryptoBacktestConfig,
    CryptoBacktestResult,
    CryptoCostModel,
    run_crypto_backtest,
)
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.strategies.domain.blocks.base import (
    BlockDefinition,
    BoolArray,
    Entries,
    FloatArray,
    MarketContext,
)
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.spec import Strategy, StrategySpec, build_strategy


class RandomEntryBenchmarkResult(Record):
    """Comparison of a strategy's net performance against seeded random-entry trials."""

    strategy_return_pct: float
    strategy_expectancy_r: float
    random_median_return_pct: float
    random_p90_return_pct: float
    random_median_expectancy_r: float
    beats_random_median: bool
    beats_random_p90: bool
    trials: int = Field(ge=1)


class AblationItem(Record):
    """Out-of-sample impact of removing a single filter from a strategy."""

    block_name: str
    full_return_pct: float
    without_return_pct: float
    delta_return_pct: float
    full_max_drawdown_pct: float
    without_max_drawdown_pct: float
    full_trades: int = Field(ge=0)
    without_trades: int = Field(ge=0)
    helped: bool
    reason: str


class AblationReport(Record):
    """Full filter ablation report for a strategy on a bar slice."""

    strategy_name: str
    symbol: str
    full_return_pct: float
    full_max_drawdown_pct: float
    full_trades: int = Field(ge=0)
    items: tuple[AblationItem, ...]


@dataclass(frozen=True)
class _ScriptedEntries:
    """Deterministic entry trigger firing on pre-sampled random bar indices."""

    long_mask: BoolArray
    short_mask: BoolArray
    range_high: FloatArray | None = None
    range_low: FloatArray | None = None

    def entries(self, ctx: MarketContext) -> Entries:
        return Entries(
            long=self.long_mask,
            short=self.short_mask,
            range_high=self.range_high,
            range_low=self.range_low,
        )


def _resolve_strategy(
    spec_or_strategy: StrategySpec | Strategy,
    instrument: Instrument,
    registry: Mapping[str, BlockDefinition],
) -> Strategy:
    if isinstance(spec_or_strategy, Strategy):
        return spec_or_strategy
    instruments = {**CRYPTO_INSTRUMENTS, instrument.symbol: instrument}
    return build_strategy(spec_or_strategy, registry, instruments=instruments)


def _resolve_config(
    config: CryptoBacktestConfig | None,
    instrument: Instrument,
) -> CryptoBacktestConfig:
    if config is not None:
        return config
    costs = (
        CryptoCostModel.gateio_spot()
        if instrument.market_kind == "crypto_spot"
        else CryptoCostModel.gateio_perp()
    )
    return CryptoBacktestConfig(costs=costs)


def run_random_entry_benchmark(
    bars: pd.DataFrame,
    spec: StrategySpec | Strategy,
    *,
    instrument: Instrument,
    config: CryptoBacktestConfig | None = None,
    funding_rates: Sequence[FundingRate] = (),
    n_trials: int = 20,
    seed: int = 42,
    registry: Mapping[str, BlockDefinition] = BLOCKS,
) -> RandomEntryBenchmarkResult:
    """Compare `spec` against `n_trials` seeded random-entry trials using the same
    direction, trade count, stop block, exit blocks, and realistic costs."""
    if n_trials < 1:
        raise ValueError(f"n_trials must be >= 1, got {n_trials}")
    if bars.empty:
        raise ValueError("no bars for random-entry benchmark")
    if instrument.market_kind == "fx":
        raise ValueError(
            f"random-entry crypto benchmark does not accept fx instrument {instrument.symbol!r}"
        )

    strategy = _resolve_strategy(spec, instrument, registry)
    cfg = _resolve_config(config, instrument)

    strat_res = run_crypto_backtest(strategy, bars, instrument, cfg, funding_rates=funding_rates)
    strat_ret = strat_res.metrics.return_pct
    strat_exp = strat_res.metrics.average_r
    n_long = sum(1 for t in strat_res.trades if t.side is Side.BUY)
    n_short = sum(1 for t in strat_res.trades if t.side is Side.SELL)
    total_trades = n_long + n_short

    if total_trades == 0 or len(bars) < 3:
        return RandomEntryBenchmarkResult(
            strategy_return_pct=strat_ret,
            strategy_expectancy_r=strat_exp,
            random_median_return_pct=0.0,
            random_p90_return_pct=0.0,
            random_median_expectancy_r=0.0,
            beats_random_median=False,
            beats_random_p90=False,
            trials=n_trials,
        )

    # Preserve breakout range_levels if the stop rule requires them (e.g. channel_opposite).
    base_ctx = MarketContext(bars=bars, instrument=instrument, timeframe=strategy.spec.timeframe)
    base_entries = strategy.entry.entries(base_ctx)

    # Sample from eligible bars (from first strategy signal bar or bar 0 up to len(bars) - 2).
    n_bars = len(bars)
    index = pd.DatetimeIndex(bars.index)
    first_signal_time = min(t.signal_time for t in strat_res.trades)
    start_idx = int(index.searchsorted(pd.Timestamp(first_signal_time), side="left"))
    start_idx = max(0, min(start_idx, n_bars - 2))
    eligible = np.arange(start_idx, n_bars - 1, dtype=np.int64)

    trial_returns: list[float] = []
    trial_expectancies: list[float] = []
    for trial in range(n_trials):
        rng = np.random.default_rng(seed + trial)
        long_mask = np.zeros(n_bars, dtype=np.bool_)
        short_mask = np.zeros(n_bars, dtype=np.bool_)

        if n_long > 0 and len(eligible) > 0:
            k_long = min(n_long, len(eligible))
            picks = rng.choice(eligible, size=k_long, replace=False)
            long_mask[picks] = True
        if n_short > 0 and len(eligible) > 0:
            remaining = eligible[~long_mask[eligible]]
            if len(remaining) > 0:
                k_short = min(n_short, len(remaining))
                picks = rng.choice(remaining, size=k_short, replace=False)
                short_mask[picks] = True

        random_strategy = Strategy(
            spec=strategy.spec,
            entry=_ScriptedEntries(
                long_mask=long_mask,
                short_mask=short_mask,
                range_high=base_entries.range_high,
                range_low=base_entries.range_low,
            ),
            filters=(),
            stop=strategy.stop,
            exits=strategy.exits,
        )
        res = run_crypto_backtest(
            random_strategy, bars, instrument, cfg, funding_rates=funding_rates
        )
        trial_returns.append(res.metrics.return_pct)
        trial_expectancies.append(res.metrics.average_r)

    median_ret = float(np.median(trial_returns))
    p90_ret = float(np.percentile(trial_returns, 90))
    median_exp = float(np.median(trial_expectancies))

    return RandomEntryBenchmarkResult(
        strategy_return_pct=strat_ret,
        strategy_expectancy_r=strat_exp,
        random_median_return_pct=median_ret,
        random_p90_return_pct=p90_ret,
        random_median_expectancy_r=median_exp,
        beats_random_median=(strat_ret > median_ret and strat_exp > median_exp),
        beats_random_p90=(strat_ret > p90_ret),
        trials=n_trials,
    )


def run_ablation_study(
    bars: pd.DataFrame,
    spec: StrategySpec | Strategy,
    *,
    instrument: Instrument,
    filter_indices: Sequence[int] | None = None,
    config: CryptoBacktestConfig | None = None,
    funding_rates: Sequence[FundingRate] = (),
    registry: Mapping[str, BlockDefinition] = BLOCKS,
    on_variant: Callable[[str, CryptoBacktestResult], None] | None = None,
) -> AblationReport:
    """Evaluate the full strategy vs dropping each filter one at a time, net of costs.
    `on_variant` is given each reduced strategy's block name and full backtest result."""
    if bars.empty:
        raise ValueError("no bars for ablation study")
    if instrument.market_kind == "fx":
        raise ValueError(f"ablation study does not accept fx instrument {instrument.symbol!r}")

    strategy = _resolve_strategy(spec, instrument, registry)
    cfg = _resolve_config(config, instrument)
    n_filters = len(strategy.filters)

    if filter_indices is None:
        indices = list(range(n_filters))
    else:
        indices = list(filter_indices)
        for idx in indices:
            if idx < 0 or idx >= n_filters:
                raise ValueError(
                    f"filter_index {idx} out of range for strategy with {n_filters} filters"
                )

    full_res = run_crypto_backtest(strategy, bars, instrument, cfg, funding_rates=funding_rates)
    full_ret = full_res.metrics.return_pct
    full_dd = full_res.metrics.max_drawdown_pct
    full_trades = full_res.metrics.trades

    items: list[AblationItem] = []
    for idx in indices:
        block_name = strategy.spec.filters[idx].block
        reduced_filters = strategy.filters[:idx] + strategy.filters[idx + 1 :]
        reduced_strategy = Strategy(
            spec=strategy.spec,
            entry=strategy.entry,
            filters=reduced_filters,
            stop=strategy.stop,
            exits=strategy.exits,
        )
        without_res = run_crypto_backtest(
            reduced_strategy, bars, instrument, cfg, funding_rates=funding_rates
        )
        if on_variant is not None:
            on_variant(block_name, without_res)
        without_ret = without_res.metrics.return_pct
        without_dd = without_res.metrics.max_drawdown_pct
        without_trades = without_res.metrics.trades
        delta = full_ret - without_ret

        helped = delta > 0.0 or (delta == 0.0 and full_dd < without_dd)
        if delta > 0.0:
            reason = (
                f"improved net return by +{delta:.2f}% "
                f"(DD {without_dd:.2f}%->{full_dd:.2f}%, trades {without_trades}->{full_trades})"
            )
        elif delta < 0.0:
            reason = (
                f"reduced net return by {delta:.2f}% "
                f"(DD {without_dd:.2f}%->{full_dd:.2f}%, trades {without_trades}->{full_trades})"
            )
        elif full_dd < without_dd:
            reason = (
                f"reduced max drawdown from {without_dd:.2f}% to {full_dd:.2f}% at equal return"
            )
        else:
            reason = "no measurable impact on return or drawdown"

        items.append(
            AblationItem(
                block_name=block_name,
                full_return_pct=full_ret,
                without_return_pct=without_ret,
                delta_return_pct=delta,
                full_max_drawdown_pct=full_dd,
                without_max_drawdown_pct=without_dd,
                full_trades=full_trades,
                without_trades=without_trades,
                helped=helped,
                reason=reason,
            )
        )

    return AblationReport(
        strategy_name=strategy.spec.name,
        symbol=instrument.symbol,
        full_return_pct=full_ret,
        full_max_drawdown_pct=full_dd,
        full_trades=full_trades,
        items=tuple(items),
    )
