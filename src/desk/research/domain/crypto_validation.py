"""Pure-domain crypto walk-forward validation, Monte Carlo bands, and red-team stress testing.

Provides deterministic, zero-lookahead out-of-sample walk-forward validation, bootstrap
expectancy and permutation drawdown distributions (feeding M10's underperformance breaker),
and red-team cost / adverse-funding stress testing for crypto strategies.
"""

import math
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Final

import numpy as np
import pandas as pd
from pydantic import Field

from desk.market_data.domain.funding import FundingRate
from desk.market_data.domain.instrument import Instrument
from desk.research.domain.crypto_backtest import (
    CryptoBacktestConfig,
    CryptoCostModel,
    CryptoTrade,
    run_crypto_backtest,
)
from desk.research.domain.crypto_benchmark import (
    compare_against_benchmark,
    crypto_sharpe,
    run_buy_and_hold_benchmark,
)
from desk.research.domain.sizing import quote_to_account
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime
from desk.strategies.domain.session import EntryIntent, StrategySession
from desk.strategies.domain.spec import Strategy

FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]

_MIN_OOS_BARS_PER_FOLD: Final = 10
_MIN_PROMOTION_OOS_TRADES: Final = 10
_SURVIVAL_MAX_DRAWDOWN_PCT: Final = 15.0
_MAX_STRESS_FEE_RATE: Final = Decimal("0.05")
_MAX_STRESS_SLIPPAGE_BPS: Final = Decimal("500")
_BPS_PER_UNIT: Final = Decimal("10000")
_REQUIRED_STRESS_SCENARIOS: Final = ("baseline", "elevated_costs")


class CryptoWalkForwardFold(Record):
    """Out-of-sample performance metrics for a single chronological walk-forward fold."""

    fold_index: int = Field(ge=1)
    oos_start: UtcDatetime
    oos_end: UtcDatetime
    oos_bars: int = Field(ge=1)
    trades: int = Field(ge=0)
    net_pnl: FiniteFloat
    return_pct: FiniteFloat
    sharpe: FiniteFloat
    max_drawdown_pct: FiniteFloat = Field(ge=0.0)
    win_rate_pct: FiniteFloat = Field(ge=0.0, le=100.0)
    expectancy_r: FiniteFloat
    total_fees: FiniteFloat = Field(ge=0.0)
    total_funding_pnl: FiniteFloat
    benchmark_return_pct: FiniteFloat
    beats_benchmark: bool


class CryptoMonteCarloBand(Record):
    """Bootstrap expectancy band and permutation max-drawdown distribution."""

    iterations: int = Field(ge=0)
    trades: int = Field(ge=0)
    mean_expectancy_r: FiniteFloat
    p05_expectancy_r: FiniteFloat
    median_expectancy_r: FiniteFloat
    p95_expectancy_r: FiniteFloat
    median_max_drawdown_pct: FiniteFloat = Field(ge=0.0)
    p95_max_drawdown_pct: FiniteFloat = Field(ge=0.0)
    worst_max_drawdown_pct: FiniteFloat = Field(ge=0.0)


class CryptoWalkForwardResult(Record):
    """Aggregated out-of-sample walk-forward results across all folds."""

    folds: tuple[CryptoWalkForwardFold, ...]
    total_oos_trades: int = Field(ge=0)
    oos_net_pnl: FiniteFloat
    oos_return_pct: FiniteFloat
    oos_expectancy_r: FiniteFloat
    oos_win_rate_pct: FiniteFloat = Field(ge=0.0, le=100.0)
    oos_max_drawdown_pct: FiniteFloat = Field(ge=0.0)
    positive_folds: int = Field(ge=0)
    monte_carlo: CryptoMonteCarloBand


class CryptoStressScenario(Record):
    """Cost and adverse-funding multiplier specification for red-team stress testing."""

    name: str = Field(min_length=1)
    label: str = Field(min_length=1)
    fee_multiplier: Decimal = Field(gt=0, allow_inf_nan=False)
    slippage_multiplier: Decimal = Field(gt=0, allow_inf_nan=False)
    adverse_funding_multiplier: Decimal = Field(ge=1, allow_inf_nan=False)


DEFAULT_CRYPTO_STRESS_SCENARIOS: Final[tuple[CryptoStressScenario, ...]] = (
    CryptoStressScenario(
        name="baseline",
        label="Baseline costs (1.0x fees, 1.0x slippage, 1.0x funding)",
        fee_multiplier=Decimal("1.0"),
        slippage_multiplier=Decimal("1.0"),
        adverse_funding_multiplier=Decimal("1.0"),
    ),
    CryptoStressScenario(
        name="elevated_costs",
        label="Elevated costs (1.5x fees, 2.0x slippage, 1.5x adverse funding)",
        fee_multiplier=Decimal("1.5"),
        slippage_multiplier=Decimal("2.0"),
        adverse_funding_multiplier=Decimal("1.5"),
    ),
    CryptoStressScenario(
        name="volatility_shock",
        label="Volatility shock (2.0x fees, 4.0x slippage, 2.0x adverse funding)",
        fee_multiplier=Decimal("2.0"),
        slippage_multiplier=Decimal("4.0"),
        adverse_funding_multiplier=Decimal("2.0"),
    ),
)


class CryptoStressScenarioResult(Record):
    """Net-of-costs backtest outcome under a single red-team stress scenario."""

    name: str
    label: str
    taker_fee_bps: FiniteFloat = Field(ge=0.0)
    slippage_bps: FiniteFloat = Field(ge=0.0)
    adverse_funding_multiplier: FiniteFloat = Field(ge=1.0)
    trades: int = Field(ge=0)
    net_pnl: FiniteFloat
    return_pct: FiniteFloat
    sharpe: FiniteFloat
    max_drawdown_pct: FiniteFloat = Field(ge=0.0)
    win_rate_pct: FiniteFloat = Field(ge=0.0, le=100.0)
    expectancy_r: FiniteFloat
    total_fees: FiniteFloat = Field(ge=0.0)
    total_funding_pnl: FiniteFloat
    survives: bool


class CryptoValidationReport(Record):
    """Combined walk-forward, Monte Carlo, and stress-test promotion gate report."""

    walk_forward: CryptoWalkForwardResult
    stress_scenarios: tuple[CryptoStressScenarioResult, ...]
    promotion_gate_passed: bool
    gate_reasons: tuple[str, ...]


def bootstrap_crypto_monte_carlo(
    trade_pnls: Sequence[float],
    trade_r_multiples: Sequence[float],
    start_equity: float,
    *,
    iterations: int = 500,
    seed: int = 42,
) -> CryptoMonteCarloBand:
    """Compute deterministic permutation drawdowns and bootstrap R-multiple expectancy bands."""
    if len(trade_pnls) != len(trade_r_multiples):
        raise ValueError(
            f"trade_pnls length ({len(trade_pnls)}) must match trade_r_multiples length"
            f" ({len(trade_r_multiples)})"
        )
    if not math.isfinite(start_equity):
        raise ValueError(f"start_equity must be finite, got {start_equity!r}")

    pnls_arr = np.asarray(trade_pnls, dtype=np.float64)
    r_arr = np.asarray(trade_r_multiples, dtype=np.float64)
    if not bool(np.all(np.isfinite(pnls_arr))):
        raise ValueError("trade_pnls must contain only finite values")
    if not bool(np.all(np.isfinite(r_arr))):
        raise ValueError("trade_r_multiples must contain only finite values")

    n = len(pnls_arr)
    if n == 0 or start_equity <= 0.0 or iterations <= 0:
        return CryptoMonteCarloBand(
            iterations=0,
            trades=n,
            mean_expectancy_r=0.0,
            p05_expectancy_r=0.0,
            median_expectancy_r=0.0,
            p95_expectancy_r=0.0,
            median_max_drawdown_pct=0.0,
            p95_max_drawdown_pct=0.0,
            worst_max_drawdown_pct=0.0,
        )

    rng = np.random.default_rng(seed)

    dds = np.empty(iterations, dtype=np.float64)
    for k in range(iterations):
        dds[k] = _sequence_max_drawdown_pct(start_equity, rng.permutation(pnls_arr))

    boot_indices = rng.integers(0, n, size=(iterations, n))
    boot_means = r_arr[boot_indices].mean(axis=1)

    return CryptoMonteCarloBand(
        iterations=iterations,
        trades=n,
        mean_expectancy_r=float(np.mean(boot_means)),
        p05_expectancy_r=float(np.percentile(boot_means, 5)),
        median_expectancy_r=float(np.median(boot_means)),
        p95_expectancy_r=float(np.percentile(boot_means, 95)),
        median_max_drawdown_pct=float(np.median(dds)),
        p95_max_drawdown_pct=float(np.percentile(dds, 95)),
        worst_max_drawdown_pct=float(np.max(dds)),
    )


def run_crypto_walk_forward(
    strategy: Strategy,
    bars: pd.DataFrame,
    instrument: Instrument,
    config: CryptoBacktestConfig,
    *,
    funding_rates: Sequence[FundingRate] = (),
    n_folds: int = 3,
    mc_iterations: int = 500,
    mc_seed: int = 42,
) -> CryptoWalkForwardResult:
    """Run causal, non-overlapping chronological walk-forward validation on crypto bars."""
    if n_folds < 2:
        raise ValueError(f"n_folds must be at least 2, got {n_folds}")
    if bars.empty:
        raise ValueError("no bars to run walk-forward validation")
    if instrument.market_kind == "fx":
        raise ValueError(f"crypto walk-forward does not accept fx instrument {instrument.symbol!r}")
    if not isinstance(bars.index, pd.DatetimeIndex):
        raise ValueError("bars must have a DatetimeIndex")

    ordered_funding = _validate_funding_rates(funding_rates, instrument.symbol)
    warmup = StrategySession(strategy, instrument, strategy.spec.timeframe).warmup_bars
    usable = len(bars) - warmup
    min_usable = n_folds * _MIN_OOS_BARS_PER_FOLD
    if usable < min_usable:
        needed = warmup + min_usable
        raise ValueError(
            f"insufficient bars for {n_folds}-fold walk-forward: need at least {needed} bars"
            f" ({warmup} warmup + {min_usable} OOS), got {len(bars)}"
        )

    base_size, remainder = divmod(usable, n_folds)
    boundaries: list[tuple[int, int]] = []
    cursor = warmup
    for k in range(n_folds):
        size = base_size + (1 if k < remainder else 0)
        boundaries.append((cursor, cursor + size))
        cursor += size

    duration = strategy.spec.timeframe.duration
    folds: list[CryptoWalkForwardFold] = []
    all_oos_trades: list[CryptoTrade] = []
    stitched_segments: list[np.ndarray[tuple[int], np.dtype[np.float64]]] = [
        np.array([config.start_equity], dtype=np.float64)
    ]
    running_equity = float(config.start_equity)

    for fold_idx, (fold_start, fold_end) in enumerate(boundaries, start=1):
        slice_start = max(0, fold_start - warmup)
        oos_offset = fold_start - slice_start
        fold_bars = bars.iloc[slice_start:fold_end]
        oos_bars = bars.iloc[fold_start:fold_end]

        fold_first_ts = _as_utc(fold_bars.index[0].to_pydatetime())
        fold_last_ts = _as_utc(fold_bars.index[-1].to_pydatetime())
        oos_start = _as_utc(oos_bars.index[0].to_pydatetime())
        oos_end = _as_utc(oos_bars.index[-1].to_pydatetime())

        fold_funding = tuple(
            fr
            for fr in ordered_funding
            if fold_first_ts <= _as_utc(fr.funding_time) <= fold_last_ts
        )

        # Suppress warmup-period entries so warmup bars warm indicators only without
        # contaminating OOS starting equity or blocking OOS signals with carried positions.
        signal_cutoff = oos_offset - 1

        def _oos_only_multiplier(intent: EntryIntent, *, _cutoff: int = signal_cutoff) -> Decimal:
            return Decimal(0) if intent.signal_index < _cutoff else Decimal(1)

        res = run_crypto_backtest(
            strategy,
            fold_bars,
            instrument,
            config,
            funding_rates=fold_funding,
            entry_multiplier=_oos_only_multiplier,
        )
        oos_trades = tuple(t for t in res.trades if _as_utc(t.entry_time) >= oos_start)

        oos_index = pd.DatetimeIndex(oos_bars.index)
        oos_times = pd.DatetimeIndex([oos_index[0], *(oos_index + duration)], name="time")
        raw_equity = res.equity.to_numpy(dtype=np.float64)
        oos_equity_vals = np.concatenate([[config.start_equity], raw_equity[oos_offset + 1 :]])
        oos_equity = pd.Series(oos_equity_vals, index=oos_times, name="equity", dtype=np.float64)

        fold_net_pnl = float(sum(t.pnl for t in oos_trades))
        fold_return_pct = (fold_net_pnl / config.start_equity) * 100.0
        fold_sharpe = crypto_sharpe(oos_equity)
        fold_max_dd = _max_drawdown_pct(oos_equity_vals)
        fold_win_rate = (
            float(sum(1 for t in oos_trades if t.pnl > 0.0) / len(oos_trades) * 100.0)
            if oos_trades
            else 0.0
        )
        fold_expectancy_r = (
            float(np.mean([t.r_multiple for t in oos_trades])) if oos_trades else 0.0
        )
        fold_total_fees = float(sum(t.fees for t in oos_trades))
        fold_total_funding = float(sum(t.funding_pnl for t in oos_trades))

        bench = run_buy_and_hold_benchmark(
            oos_bars,
            instrument,
            start_equity=config.start_equity,
            fee_rate=config.costs.taker_fee_rate,
            slippage_bps=config.costs.slippage_bps,
        )
        cmp = compare_against_benchmark(
            strategy_return_pct=fold_return_pct,
            strategy_sharpe=fold_sharpe,
            strategy_max_drawdown_pct=fold_max_dd,
            benchmark=bench,
        )

        folds.append(
            CryptoWalkForwardFold(
                fold_index=fold_idx,
                oos_start=oos_start,
                oos_end=oos_end,
                oos_bars=len(oos_bars),
                trades=len(oos_trades),
                net_pnl=fold_net_pnl,
                return_pct=fold_return_pct,
                sharpe=fold_sharpe,
                max_drawdown_pct=fold_max_dd,
                win_rate_pct=fold_win_rate,
                expectancy_r=fold_expectancy_r,
                total_fees=fold_total_fees,
                total_funding_pnl=fold_total_funding,
                benchmark_return_pct=bench.return_pct,
                beats_benchmark=cmp.beats_benchmark,
            )
        )
        all_oos_trades.extend(oos_trades)

        fold_delta = oos_equity_vals[1:] - config.start_equity
        shifted = running_equity + fold_delta
        stitched_segments.append(shifted)
        if len(shifted) > 0:
            running_equity = float(shifted[-1])

    total_oos_trades = len(all_oos_trades)
    oos_net_pnl = float(sum(t.pnl for t in all_oos_trades))
    oos_return_pct = (oos_net_pnl / config.start_equity) * 100.0
    oos_expectancy_r = (
        float(np.mean([t.r_multiple for t in all_oos_trades])) if all_oos_trades else 0.0
    )
    oos_win_rate_pct = (
        float(sum(1 for t in all_oos_trades if t.pnl > 0.0) / total_oos_trades * 100.0)
        if total_oos_trades
        else 0.0
    )
    oos_max_drawdown_pct = _max_drawdown_pct(np.concatenate(stitched_segments))
    positive_folds = sum(1 for f in folds if f.net_pnl > 0.0)
    monte_carlo = bootstrap_crypto_monte_carlo(
        [t.pnl for t in all_oos_trades],
        [t.r_multiple for t in all_oos_trades],
        config.start_equity,
        iterations=mc_iterations,
        seed=mc_seed,
    )

    return CryptoWalkForwardResult(
        folds=tuple(folds),
        total_oos_trades=total_oos_trades,
        oos_net_pnl=oos_net_pnl,
        oos_return_pct=oos_return_pct,
        oos_expectancy_r=oos_expectancy_r,
        oos_win_rate_pct=oos_win_rate_pct,
        oos_max_drawdown_pct=oos_max_drawdown_pct,
        positive_folds=positive_folds,
        monte_carlo=monte_carlo,
    )


def run_crypto_stress_test(
    strategy: Strategy,
    bars: pd.DataFrame,
    instrument: Instrument,
    config: CryptoBacktestConfig,
    *,
    funding_rates: Sequence[FundingRate] = (),
    scenarios: Sequence[CryptoStressScenario] = DEFAULT_CRYPTO_STRESS_SCENARIOS,
) -> tuple[CryptoStressScenarioResult, ...]:
    """Run red-team fee, slippage, and adverse-funding stress scenarios on a crypto strategy."""
    if bars.empty:
        raise ValueError("no bars to run stress test")
    if instrument.market_kind == "fx":
        raise ValueError(f"crypto stress test does not accept fx instrument {instrument.symbol!r}")

    rate = quote_to_account(instrument, config.account_currency)
    duration = strategy.spec.timeframe.duration
    results: list[CryptoStressScenarioResult] = []

    for scenario in scenarios:
        maker_fee = min(_MAX_STRESS_FEE_RATE, config.costs.maker_fee_rate * scenario.fee_multiplier)
        taker_fee = min(_MAX_STRESS_FEE_RATE, config.costs.taker_fee_rate * scenario.fee_multiplier)
        slip_bps = min(
            _MAX_STRESS_SLIPPAGE_BPS, config.costs.slippage_bps * scenario.slippage_multiplier
        )
        stressed_cfg = config.model_copy(
            update={
                "costs": CryptoCostModel(
                    maker_fee_rate=maker_fee,
                    taker_fee_rate=taker_fee,
                    slippage_bps=slip_bps,
                )
            }
        )
        res = run_crypto_backtest(
            strategy, bars, instrument, stressed_cfg, funding_rates=funding_rates
        )
        adverse_mult = float(scenario.adverse_funding_multiplier)

        if adverse_mult == 1.0 or not res.trades:
            m = res.metrics
            trades_count = m.trades
            net_pnl = m.net_pnl
            return_pct = m.return_pct
            sharpe = m.sharpe
            max_dd = m.max_drawdown_pct
            win_rate_pct = m.win_rate_pct
            expectancy_r = m.average_r
            total_fees = m.total_fees
            total_funding_pnl = m.total_funding_pnl
        else:
            adj_equity = res.equity.copy()
            adj_pnls: list[float] = []
            adj_rs: list[float] = []
            adj_fundings: list[float] = []
            for trade in res.trades:
                if trade.funding_pnl < 0.0:
                    extra_adverse = trade.funding_pnl * (adverse_mult - 1.0)
                    adj_funding = trade.funding_pnl * adverse_mult
                    cutoff = pd.Timestamp(trade.exit_time) + duration
                    adj_equity.loc[adj_equity.index >= cutoff] += extra_adverse
                else:
                    extra_adverse = 0.0
                    adj_funding = trade.funding_pnl
                adj_pnl = trade.pnl + extra_adverse
                risk = (
                    abs(trade.entry_price - trade.initial_stop)
                    * float(trade.qty)
                    * rate(trade.entry_price)
                )
                adj_r = adj_pnl / risk if risk > 0.0 else trade.r_multiple
                adj_pnls.append(adj_pnl)
                adj_rs.append(adj_r)
                adj_fundings.append(adj_funding)

            trades_count = len(res.trades)
            net_pnl = float(sum(adj_pnls))
            return_pct = (net_pnl / config.start_equity) * 100.0
            sharpe = crypto_sharpe(adj_equity)
            max_dd = _max_drawdown_pct(adj_equity.to_numpy(dtype=np.float64))
            win_rate_pct = float(sum(1 for p in adj_pnls if p > 0.0) / trades_count * 100.0)
            expectancy_r = float(np.mean(adj_rs))
            total_fees = res.metrics.total_fees
            total_funding_pnl = float(sum(adj_fundings))

        survives = trades_count > 0 and net_pnl > 0.0 and max_dd <= _SURVIVAL_MAX_DRAWDOWN_PCT
        results.append(
            CryptoStressScenarioResult(
                name=scenario.name,
                label=scenario.label,
                taker_fee_bps=float(taker_fee * _BPS_PER_UNIT),
                slippage_bps=float(slip_bps),
                adverse_funding_multiplier=adverse_mult,
                trades=trades_count,
                net_pnl=net_pnl,
                return_pct=return_pct,
                sharpe=sharpe,
                max_drawdown_pct=max_dd,
                win_rate_pct=win_rate_pct,
                expectancy_r=expectancy_r,
                total_fees=total_fees,
                total_funding_pnl=total_funding_pnl,
                survives=survives,
            )
        )

    return tuple(results)


def run_crypto_validation(
    strategy: Strategy,
    bars: pd.DataFrame,
    instrument: Instrument,
    config: CryptoBacktestConfig,
    *,
    funding_rates: Sequence[FundingRate] = (),
    n_folds: int = 3,
    scenarios: Sequence[CryptoStressScenario] = DEFAULT_CRYPTO_STRESS_SCENARIOS,
    mc_iterations: int = 500,
    mc_seed: int = 42,
    max_allowed_drawdown_pct: float = 15.0,
) -> CryptoValidationReport:
    """Run walk-forward, Monte Carlo, and stress validation and evaluate Rule 9 promotion gates."""
    if not math.isfinite(max_allowed_drawdown_pct) or max_allowed_drawdown_pct <= 0.0:
        raise ValueError(
            "max_allowed_drawdown_pct must be finite and positive,"
            f" got {max_allowed_drawdown_pct!r}"
        )

    walk_forward = run_crypto_walk_forward(
        strategy,
        bars,
        instrument,
        config,
        funding_rates=funding_rates,
        n_folds=n_folds,
        mc_iterations=mc_iterations,
        mc_seed=mc_seed,
    )
    stress_scenarios = run_crypto_stress_test(
        strategy,
        bars,
        instrument,
        config,
        funding_rates=funding_rates,
        scenarios=scenarios,
    )

    reasons: list[str] = []
    if walk_forward.total_oos_trades < _MIN_PROMOTION_OOS_TRADES:
        reasons.append(
            f"insufficient OOS trades: {walk_forward.total_oos_trades} <"
            f" {_MIN_PROMOTION_OOS_TRADES} minimum"
        )
    if walk_forward.oos_net_pnl <= 0.0:
        reasons.append(f"non-positive OOS net PnL: {walk_forward.oos_net_pnl:.2f}")
    if walk_forward.oos_expectancy_r <= 0.0:
        reasons.append(f"non-positive OOS expectancy: {walk_forward.oos_expectancy_r:.4f}R")

    required_positive_folds = math.ceil(len(walk_forward.folds) / 2)
    if walk_forward.positive_folds < required_positive_folds:
        reasons.append(
            f"too few profitable OOS folds: {walk_forward.positive_folds}/{len(walk_forward.folds)}"
            f" (need at least {required_positive_folds})"
        )

    if walk_forward.monte_carlo.p95_max_drawdown_pct > max_allowed_drawdown_pct:
        reasons.append(
            f"Monte Carlo p95 max drawdown {walk_forward.monte_carlo.p95_max_drawdown_pct:.2f}%"
            f" exceeds limit {max_allowed_drawdown_pct:.2f}%"
        )

    by_name = {s.name: s for s in stress_scenarios}
    for required_name in _REQUIRED_STRESS_SCENARIOS:
        scenario_result = by_name.get(required_name)
        if scenario_result is None:
            reasons.append(f"required stress scenario '{required_name}' was not evaluated")
        elif not scenario_result.survives:
            reasons.append(
                f"stress scenario '{required_name}' failed survival check"
                f" (trades={scenario_result.trades}, net_pnl={scenario_result.net_pnl:.2f},"
                f" max_dd={scenario_result.max_drawdown_pct:.2f}%)"
            )

    passed = len(reasons) == 0
    gate_reasons = ("all walk-forward and stress gates passed",) if passed else tuple(reasons)
    return CryptoValidationReport(
        walk_forward=walk_forward,
        stress_scenarios=stress_scenarios,
        promotion_gate_passed=passed,
        gate_reasons=gate_reasons,
    )


def _as_utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _validate_funding_rates(
    funding_rates: Sequence[FundingRate], symbol: str
) -> tuple[FundingRate, ...]:
    seen: set[datetime] = set()
    for fr in funding_rates:
        if fr.symbol != symbol:
            raise ValueError(
                f"funding rate symbol {fr.symbol!r} does not match instrument {symbol!r}"
            )
        ts = _as_utc(fr.funding_time)
        if ts in seen:
            raise ValueError(f"duplicate funding rate timestamp {ts.isoformat()} for {symbol!r}")
        seen.add(ts)
    return tuple(sorted(funding_rates, key=lambda fr: _as_utc(fr.funding_time)))


def _max_drawdown_pct(values: np.ndarray[tuple[int], np.dtype[np.float64]]) -> float:
    if len(values) == 0:
        return 0.0
    peaks = np.maximum.accumulate(values)
    drawdowns = np.where(peaks > 0.0, (peaks - values) / peaks * 100.0, 0.0)
    return float(np.max(drawdowns))


def _sequence_max_drawdown_pct(
    start_equity: float, pnls: np.ndarray[tuple[int], np.dtype[np.float64]]
) -> float:
    if start_equity <= 0.0 or len(pnls) == 0:
        return 0.0
    equity = np.concatenate(([start_equity], start_equity + np.cumsum(pnls)))
    return _max_drawdown_pct(equity)
