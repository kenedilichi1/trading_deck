"""The trial record: what one research run leaves behind for the honesty numbers."""

import math
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pandas as pd
import pytest

from desk.research.domain.metrics import compute_metrics, daily_returns
from desk.research.domain.trial import (
    MAX_STORED_RETURNS,
    Trial,
    make_trial,
    return_stats,
)
from desk.strategies.domain.spec import StrategySpec, spec_hash

NOW = datetime(2025, 1, 2, 3, 4, tzinfo=UTC)


def _spec_data() -> dict[str, Any]:
    return {
        "name": "ema_cross_trend",
        "version": 1,
        "source": "example",
        "pairs": ["EURUSD"],
        "timeframe": "H4",
        "direction": "both",
        "entry": {"block": "ma_cross", "params": {"fast": 20, "slow": 50, "ma_type": "ema"}},
        "filters": [{"block": "trend_filter", "params": {"period": 200, "ma_type": "sma"}}],
        "stop": {"block": "atr_stop", "params": {"period": 14, "multiple": 2.0}},
        "exits": [{"block": "opposite_signal", "params": {}}],
    }


def _trial(**overrides: object) -> Trial:
    args: dict[str, object] = {
        "strategy": "s",
        "spec_hash": "abc",
        "symbol": "EURUSD",
        "timeframe": "H1",
        "kind": "backtest",
        "data_hash": "d1",
        "recorded_at": NOW,
        "returns": pd.Series(
            [0.01, -0.02, 0.03, 0.0, 0.01], index=pd.date_range("2024-01-01", periods=5)
        ),
        "periods_per_year": 252.0,
    }
    return make_trial(**{**args, **overrides})  # type: ignore[arg-type]


def test_return_stats_of_a_symmetric_sample() -> None:
    # [-1, 0, 1]: mean 0; population m2 = 2/3, m4 = 2/3, so raw kurtosis = (2/3) / (4/9) = 1.5
    stats = return_stats([-1.0, 0.0, 1.0])
    assert stats is not None
    assert stats.n_obs == 3
    assert stats.sharpe == 0.0
    assert stats.skew == pytest.approx(0.0, abs=1e-12)
    assert stats.kurtosis == pytest.approx(1.5)


def test_return_stats_of_a_skewed_sample() -> None:
    # [0, 0, 0, 4]: mean 1, sample std 2 (variance 12/3), so Sharpe 0.5;
    # population m2 = 3, m3 = 6, m4 = 21: skew 6 / 3^1.5 = 1.1547, raw kurtosis 21 / 9 = 2.3333
    stats = return_stats([0.0, 0.0, 0.0, 4.0])
    assert stats is not None
    assert stats.sharpe == pytest.approx(0.5)
    assert stats.skew == pytest.approx(6 / 3**1.5)
    assert stats.kurtosis == pytest.approx(21 / 9)


@pytest.mark.parametrize("returns", [[], [0.01], [0.01, 0.01, 0.01], [0.0, math.nan, 0.1]])
def test_return_stats_are_none_when_there_is_nothing_to_estimate(returns: list[float]) -> None:
    assert return_stats(returns) is None


def test_a_trial_carries_the_run_and_its_stats() -> None:
    trial = _trial()
    assert trial.strategy == "s" and trial.symbol == "EURUSD" and trial.kinds == ("backtest",)
    assert trial.n_obs == 5
    assert trial.sharpe is not None and trial.periods_per_year == 252.0
    assert trial.returns == (0.01, -0.02, 0.03, 0.0, 0.01)
    assert trial.returns_key


def test_the_trial_id_is_what_was_varied_not_when_or_on_what_data() -> None:
    a = _trial()
    for same in (
        {"recorded_at": datetime(2026, 1, 1, tzinfo=UTC)},
        {"data_hash": "d2"},
        {"start": datetime(2024, 1, 1, tzinfo=UTC), "end": datetime(2025, 1, 1, tzinfo=UTC)},
        {"kind": "baseline"},
        {"settings": {"start_equity": 50_000.0, "risk_pct": 2.0}},
    ):
        assert _trial(**same).trial_id == a.trial_id, same
    for changed in (
        {"spec_hash": "other"},
        {"symbol": "GBPUSD"},
        {"timeframe": "H4"},
        {"strategy": "t"},
        {"params": {"without": "adx"}},
    ):
        assert _trial(**changed).trial_id != a.trial_id, changed


def test_a_trial_keeps_its_sizing_settings_out_of_its_identity() -> None:
    trial = _trial(settings={"risk_pct": 0.5, "start_equity": 10_000.0})
    assert trial.settings == {"risk_pct": 0.5, "start_equity": 10_000.0}


def test_scaled_returns_have_the_same_signature_and_different_returns_do_not() -> None:
    dates = pd.date_range("2024-01-01", periods=6)
    base = pd.Series([0.01, -0.02, 0.03, 0.0, 0.01, -0.01], index=dates)
    a = _trial(returns=base)
    assert _trial(returns=base * 5).returns_signature == a.returns_signature
    assert _trial(returns=base + 0.001).returns_signature != a.returns_signature
    assert a.returns_signature


def test_a_run_without_returns_is_still_a_trial() -> None:
    trial = _trial(returns=None)
    assert trial.n_obs is None and trial.sharpe is None and trial.returns is None
    assert trial.returns_key is None


def test_long_return_series_keep_their_stats_but_not_the_series() -> None:
    rng = np.random.default_rng(0)
    trial = _trial(returns=list(rng.normal(0, 0.01, MAX_STORED_RETURNS + 1)))
    assert trial.n_obs == MAX_STORED_RETURNS + 1
    assert trial.returns is None


def test_the_spec_hash_follows_the_content_not_the_order_of_keys() -> None:
    data = _spec_data()
    same = dict(reversed(list(data.items())))
    assert spec_hash(StrategySpec.model_validate(data)) == spec_hash(
        StrategySpec.model_validate(same)
    )
    changed = {**data, "version": 2}
    assert spec_hash(StrategySpec.model_validate(changed)) != spec_hash(
        StrategySpec.model_validate(data)
    )


def test_daily_returns_of_an_equity_curve_are_per_fx_trade_date() -> None:
    # The curve starts with the starting equity, then one value per bar close. Two closes on
    # one trade date (17:00 New York is 22:00 UTC in January) count as one daily return.
    index = pd.DatetimeIndex(
        [
            "2024-01-08 00:00",
            "2024-01-08 12:00",
            "2024-01-08 16:00",
            "2024-01-09 12:00",
            "2024-01-10 12:00",
        ],
        tz="UTC",
        name="time",
    )
    equity = pd.Series([1000.0, 1005.0, 1010.0, 1020.1, 1030.301], index=index)
    returns = daily_returns(equity)
    assert list(returns.round(6)) == [0.01, 0.01, 0.01]
    assert len(returns) == 3


def test_daily_returns_match_the_reported_sharpe() -> None:
    index = pd.DatetimeIndex(
        pd.date_range("2024-01-08 12:00", periods=8, freq="1D", tz="UTC"), name="time"
    )
    equity = pd.Series([1000, 1010, 1005, 1020, 1015, 1030, 1040, 1035], index=index, dtype=float)
    returns = daily_returns(equity).to_numpy()
    expected = returns.mean() / returns.std(ddof=1) * math.sqrt(252)
    metrics = compute_metrics([], equity, np.zeros(len(equity), dtype=bool))
    assert metrics.sharpe == pytest.approx(expected)


def test_a_flat_return_series_is_counted_as_observed_but_has_no_sharpe() -> None:
    trial = _trial(returns=pd.Series([0.0] * 40, index=pd.date_range("2024-01-01", periods=40)))
    assert trial.n_obs == 40 and trial.sharpe is None and trial.returns is not None
