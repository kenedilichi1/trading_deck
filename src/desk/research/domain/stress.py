"""Pure cost-stress and Monte Carlo drawdown resampling for M6 research validation."""

import numpy as np
import pandas as pd

from desk.market_data.domain.instrument import Instrument
from desk.research.domain.config import BacktestConfig, CostModel
from desk.research.domain.engine import run_backtest
from desk.research.domain.result import Trade
from desk.shared.domain.record import Record
from desk.strategies.domain.spec import Strategy


class StressScenario(Record):
    name: str
    label: str
    slippage_multiplier: float
    commission_multiplier: float


DEFAULT_SCENARIOS: tuple[StressScenario, ...] = (
    StressScenario(
        name="baseline",
        label="Baseline costs",
        slippage_multiplier=1.0,
        commission_multiplier=1.0,
    ),
    StressScenario(
        name="elevated_costs",
        label="2x slippage / 1.5x commission",
        slippage_multiplier=2.0,
        commission_multiplier=1.5,
    ),
    StressScenario(
        name="news_rollover_shock",
        label="4x slippage / 2x commission (news/rollover)",
        slippage_multiplier=4.0,
        commission_multiplier=2.0,
    ),
)


class StressScenarioResult(Record):
    name: str
    label: str
    slippage_pips: float
    commission_per_lot: float
    trades: int
    win_rate_pct: float
    net_return_pct: float
    expectancy_r: float
    max_drawdown_pct: float
    profit_factor: float | None
    survives: bool


class MonteCarloSummary(Record):
    iterations: int
    trades: int
    median_max_drawdown_pct: float
    p95_max_drawdown_pct: float
    worst_max_drawdown_pct: float


def _max_drawdown_pct(
    start_equity: float, pnls: np.ndarray[tuple[int], np.dtype[np.float64]]
) -> float:
    if start_equity <= 0 or len(pnls) == 0:
        return 0.0
    equity = np.concatenate(([start_equity], start_equity + np.cumsum(pnls)))
    peaks = np.maximum.accumulate(equity)
    drawdowns = np.where(peaks > 0, (peaks - equity) / peaks * 100.0, 0.0)
    return float(np.max(drawdowns))


def monte_carlo_drawdown(
    trade_pnls: tuple[float, ...] | list[float],
    start_equity: float,
    *,
    iterations: int = 200,
    seed: int = 42,
) -> MonteCarloSummary:
    """Shuffle realised trade P&Ls deterministically to estimate drawdown distribution."""
    n = len(trade_pnls)
    if n == 0 or start_equity <= 0 or iterations <= 0:
        return MonteCarloSummary(
            iterations=0,
            trades=n,
            median_max_drawdown_pct=0.0,
            p95_max_drawdown_pct=0.0,
            worst_max_drawdown_pct=0.0,
        )
    arr = np.asarray(trade_pnls, dtype=np.float64)
    rng = np.random.default_rng(seed)
    dds = np.empty(iterations, dtype=np.float64)
    for k in range(iterations):
        dds[k] = _max_drawdown_pct(start_equity, rng.permutation(arr))
    return MonteCarloSummary(
        iterations=iterations,
        trades=n,
        median_max_drawdown_pct=round(float(np.median(dds)), 2),
        p95_max_drawdown_pct=round(float(np.percentile(dds, 95)), 2),
        worst_max_drawdown_pct=round(float(np.max(dds)), 2),
    )


def run_cost_stress_with_trades(
    strategy: Strategy,
    bars: pd.DataFrame,
    instrument: Instrument,
    config: BacktestConfig,
    *,
    scenarios: tuple[StressScenario, ...] = DEFAULT_SCENARIOS,
    mc_iterations: int = 200,
    mc_seed: int = 42,
) -> tuple[tuple[StressScenarioResult, ...], MonteCarloSummary, tuple[Trade, ...]]:
    """Run escalating cost scenarios and return Monte Carlo summary plus baseline trades."""
    results: list[StressScenarioResult] = []
    baseline_trades: tuple[Trade, ...] = ()
    baseline_pnls: list[float] = []
    for i, sc in enumerate(scenarios):
        stressed_cfg = config.model_copy(
            update={
                "costs": CostModel(
                    commission_per_lot=round(
                        config.costs.commission_per_lot * sc.commission_multiplier, 4
                    ),
                    slippage_pips=round(config.costs.slippage_pips * sc.slippage_multiplier, 4),
                )
            }
        )
        res = run_backtest(strategy, bars, instrument, stressed_cfg)
        if i == 0:
            baseline_trades = res.trades
            baseline_pnls = [float(t.pnl) for t in res.trades]
        m = res.metrics
        net_ret = round(float(m.return_pct), 2)
        pf_val = round(float(m.profit_factor), 2) if m.profit_factor is not None else None
        results.append(
            StressScenarioResult(
                name=sc.name,
                label=sc.label,
                slippage_pips=stressed_cfg.costs.slippage_pips,
                commission_per_lot=stressed_cfg.costs.commission_per_lot,
                trades=int(m.trades),
                win_rate_pct=round(float(m.win_rate_pct), 2),
                net_return_pct=net_ret,
                expectancy_r=round(float(m.average_r), 3),
                max_drawdown_pct=round(float(m.max_drawdown_pct), 2),
                profit_factor=pf_val,
                survives=int(m.trades) > 0 and net_ret >= 0.0,
            )
        )
    mc = monte_carlo_drawdown(
        baseline_pnls, config.start_equity, iterations=mc_iterations, seed=mc_seed
    )
    return tuple(results), mc, baseline_trades


def run_cost_stress(
    strategy: Strategy,
    bars: pd.DataFrame,
    instrument: Instrument,
    config: BacktestConfig,
    *,
    scenarios: tuple[StressScenario, ...] = DEFAULT_SCENARIOS,
    mc_iterations: int = 200,
    mc_seed: int = 42,
) -> tuple[tuple[StressScenarioResult, ...], MonteCarloSummary]:
    """Run a strategy across escalating cost scenarios and compute Monte Carlo drawdowns."""
    results, mc, _ = run_cost_stress_with_trades(
        strategy,
        bars,
        instrument,
        config,
        scenarios=scenarios,
        mc_iterations=mc_iterations,
        mc_seed=mc_seed,
    )
    return results, mc
