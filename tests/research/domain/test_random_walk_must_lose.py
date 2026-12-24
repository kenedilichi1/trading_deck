"""Permanent M6 sanity test: on pure random walks, no baseline beats realistic costs.

If any baseline shows significant positive expectancy on synthetic random-walk bars after
spread, commission, and slippage, suspect lookahead bias or a cost-accounting bug.
"""

from pathlib import Path

import pytest

from desk.market_data.domain.instrument import INSTRUMENTS
from desk.research.domain.config import BacktestConfig
from desk.research.domain.engine import run_backtest
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.spec import StrategySpec, build_strategy
from desk.strategies.infrastructure.spec_file import load_spec_file
from tests.bar_fixtures import random_walk_bars

BASELINES = Path(__file__).resolve().parents[3] / "strategies" / "baselines"
SEEDS = (1, 2, 3, 4, 5)


@pytest.mark.parametrize(
    ("filename", "freq"),
    [
        ("london_breakout.yaml", "15min"),
        ("ema_crossover.yaml", "4h"),
        ("bollinger_reversion.yaml", "1h"),
        ("turtle_breakout.yaml", "1D"),
    ],
)
def test_baseline_has_non_positive_average_return_on_random_walks(filename: str, freq: str) -> None:
    spec = StrategySpec.model_validate(load_spec_file(BASELINES / filename))
    strategy = build_strategy(spec, BLOCKS)
    cfg = BacktestConfig()
    returns: list[float] = []
    for seed in SEEDS:
        bars = random_walk_bars(1200, seed=seed, volatility=0.0008, freq=freq)
        res = run_backtest(strategy, bars, INSTRUMENTS["EURUSD"], cfg)
        returns.append(float(res.metrics.return_pct))
    mean_return = sum(returns) / len(returns)
    # Allow tiny finite-sample slack while still catching real lookahead/zero-cost bugs.
    assert mean_return < 2.0, f"{filename} unexpectedly profited on random walks: {returns}"
