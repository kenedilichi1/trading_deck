"""Tests for M6 cost-stress and Monte Carlo drawdown resampling."""

from pathlib import Path

from desk.market_data.domain.instrument import INSTRUMENTS
from desk.research.domain.config import BacktestConfig
from desk.research.domain.stress import monte_carlo_drawdown, run_cost_stress
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.spec import StrategySpec, build_strategy
from desk.strategies.infrastructure.spec_file import load_spec_file
from tests.bar_fixtures import random_walk_bars

BASELINES = Path(__file__).resolve().parents[3] / "strategies" / "baselines"


def test_monte_carlo_drawdown_is_deterministic_and_ordered() -> None:
    pnls = [100.0, -60.0, 80.0, -120.0, 50.0, -40.0, 90.0, -70.0]
    a = monte_carlo_drawdown(pnls, 10_000.0, iterations=150, seed=7)
    b = monte_carlo_drawdown(pnls, 10_000.0, iterations=150, seed=7)
    assert a == b
    assert a.trades == len(pnls)
    assert 0.0 <= a.median_max_drawdown_pct <= a.p95_max_drawdown_pct <= a.worst_max_drawdown_pct


def test_monte_carlo_handles_empty_trades() -> None:
    summary = monte_carlo_drawdown([], 10_000.0)
    assert summary.iterations == 0
    assert summary.worst_max_drawdown_pct == 0.0


def test_run_cost_stress_escalates_costs_monotonically() -> None:
    spec = StrategySpec.model_validate(load_spec_file(BASELINES / "ema_crossover.yaml"))
    strategy = build_strategy(spec, BLOCKS)
    bars = random_walk_bars(600, seed=11, volatility=0.0012, freq="4h")
    results, mc = run_cost_stress(strategy, bars, INSTRUMENTS["EURUSD"], BacktestConfig())
    assert [r.name for r in results] == ["baseline", "elevated_costs", "news_rollover_shock"]
    assert results[0].slippage_pips < results[1].slippage_pips < results[2].slippage_pips
    assert (
        results[0].commission_per_lot
        < results[1].commission_per_lot
        < results[2].commission_per_lot
    )
    assert mc.trades == results[0].trades


def test_run_cost_stress_marks_zero_trade_scenario_as_not_surviving() -> None:
    spec = StrategySpec.model_validate(load_spec_file(BASELINES / "ema_crossover.yaml"))
    strategy = build_strategy(spec, BLOCKS)
    bars = random_walk_bars(40, seed=1, volatility=0.0001, freq="4h")
    results, _ = run_cost_stress(strategy, bars, INSTRUMENTS["EURUSD"], BacktestConfig())
    assert all(r.trades == 0 for r in results)
    assert all(r.survives is False for r in results)
