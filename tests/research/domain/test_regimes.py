"""Tests for pure causal regime classification and trade breakdown."""

from datetime import UTC, datetime

import pytest

from desk.research.domain.regimes import classify_session, compute_regime_breakdown
from desk.research.domain.result import Trade
from desk.shared.domain.primitives import Side
from tests.bar_fixtures import random_walk_bars


def _make_trade(signal_time: datetime, pnl: float, r_multiple: float) -> Trade:
    return Trade(
        side=Side.BUY,
        signal_time=signal_time,
        entry_time=signal_time,
        entry_price=1.1000,
        exit_time=signal_time,
        exit_price=1.1010 if pnl > 0 else 1.0990,
        units=10_000,
        initial_stop=1.0990,
        exit_reason="target" if pnl > 0 else "stop",
        commission=0.7,
        pnl=pnl,
        r_multiple=r_multiple,
    )


@pytest.mark.parametrize(
    ("hour", "expected"),
    [
        (0, "asian"),
        (6, "asian"),
        (7, "london"),
        (12, "london"),
        (13, "ny"),
        (20, "ny"),
        (21, "rollover"),
        (23, "rollover"),
    ],
)
def test_classify_session_utc_hours(hour: int, expected: str) -> None:
    ts = datetime(2026, 1, 5, hour, 15, tzinfo=UTC)
    assert classify_session(ts) == expected


def test_compute_regime_breakdown_empty_trades_returns_all_buckets() -> None:
    bars = random_walk_bars(100, seed=1, volatility=0.0008, freq="1h")
    stats = compute_regime_breakdown((), bars)
    assert len(stats) == 8
    assert all(s.trades == 0 for s in stats)
    assert all(s.profit_factor is None for s in stats)


def test_compute_regime_breakdown_groups_trades_and_metrics() -> None:
    bars = random_walk_bars(150, seed=3, volatility=0.0008, freq="1h")
    t1 = bars.index[60].to_pydatetime()
    t2 = bars.index[70].to_pydatetime()
    t3 = bars.index[80].to_pydatetime()
    trades = [
        _make_trade(t1, pnl=100.0, r_multiple=1.5),
        _make_trade(t2, pnl=-50.0, r_multiple=-1.0),
        _make_trade(t3, pnl=25.0, r_multiple=0.5),
    ]
    stats = compute_regime_breakdown(trades, bars)
    by_dim: dict[str, int] = {}
    for s in stats:
        by_dim[s.dimension] = by_dim.get(s.dimension, 0) + s.trades
    assert by_dim["session"] == 3
    assert by_dim["trend"] == 3
    assert by_dim["volatility"] == 3
