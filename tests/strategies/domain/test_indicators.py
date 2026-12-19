"""Indicators: hand-computed cases plus TA-Lib (a dev dependency) as the oracle.

Warm-up conventions match TA-Lib exactly, so the oracle comparisons cover the NaN
prefix too. The one deliberate difference: Donchian levels exclude the current bar
(TA-Lib's MAX/MIN include it), so they are compared with TA-Lib shifted by one bar.
"""

import numpy as np
import pytest
import talib

from desk.strategies.domain import indicators as ind
from tests.bar_fixtures import random_walk_bars

NAN = np.nan


def arr(*values: float) -> ind.FloatArray:
    return np.asarray(values, dtype=np.float64)


@pytest.fixture(scope="module")
def walk() -> tuple[ind.FloatArray, ind.FloatArray, ind.FloatArray]:
    bars = random_walk_bars(2000, seed=7)
    return (
        bars["bid_high"].to_numpy(),
        bars["bid_low"].to_numpy(),
        bars["bid_close"].to_numpy(),
    )


# --- hand-computed cases ---------------------------------------------------------


def test_sma_by_hand() -> None:
    np.testing.assert_allclose(ind.sma(arr(1, 2, 3, 4, 5), 3), arr(NAN, NAN, 2, 3, 4))


def test_ema_is_seeded_with_the_sma_of_the_first_period() -> None:
    # alpha = 2 / (3 + 1) = 0.5; seed = mean(2, 4, 6) = 4; then 6, then 5
    np.testing.assert_allclose(ind.ema(arr(2, 4, 6, 8, 4), 3), arr(NAN, NAN, 4, 6, 5))


def test_moving_average_dispatches_on_type() -> None:
    x = arr(2, 4, 6, 8, 4)
    np.testing.assert_allclose(ind.moving_average(x, 3, "sma"), ind.sma(x, 3))
    np.testing.assert_allclose(ind.moving_average(x, 3, "ema"), ind.ema(x, 3))


def test_true_range_uses_the_previous_close_and_is_undefined_on_bar_zero() -> None:
    high, low, close = arr(2, 3, 5), arr(1, 2, 4), arr(1.5, 2.5, 4.5)
    np.testing.assert_allclose(ind.true_range(high, low, close), arr(NAN, 1.5, 2.5))


def test_atr_by_hand() -> None:
    high, low, close = arr(2, 3, 5, 5), arr(1, 2, 4, 3), arr(1.5, 2.5, 4.5, 3.5)
    # TR = [nan, 1.5, 2.5, 2.0]; seed = mean(1.5, 2.5) = 2; then (2 * 1 + 2) / 2 = 2
    np.testing.assert_allclose(ind.atr(high, low, close, 2), arr(NAN, NAN, 2.0, 2.0))


def test_rsi_by_hand() -> None:
    # changes +1, -0.5, +1, -0.5; Wilder averages with period 2
    expected = arr(NAN, NAN, 100 * 0.5 / 0.75, 100 * 0.75 / 0.875, 100 * 0.375 / 0.6875)
    np.testing.assert_allclose(ind.rsi(arr(1, 2, 1.5, 2.5, 2.0), 2), expected)


def test_rsi_of_a_flat_series_is_neutral() -> None:
    assert ind.rsi(np.ones(30), 14)[-1] == 50.0


def test_adx_of_a_steady_uptrend_is_100() -> None:
    mid = 1.0 + 0.01 * np.arange(60)
    result = ind.adx(mid + 0.005, mid - 0.005, mid, 14)
    assert np.isnan(result[:27]).all()
    np.testing.assert_allclose(result[27:], 100.0)


def test_bollinger_bands_use_the_population_std() -> None:
    bands = ind.bollinger_bands(arr(1, 2, 3), 3, 2.0)
    std = np.sqrt(2 / 3)
    np.testing.assert_allclose(bands.middle, arr(NAN, NAN, 2))
    np.testing.assert_allclose(bands.upper, arr(NAN, NAN, 2 + 2 * std))
    np.testing.assert_allclose(bands.lower, arr(NAN, NAN, 2 - 2 * std))


def test_donchian_levels_cover_the_previous_n_bars_not_the_current_one() -> None:
    x = arr(1, 3, 2, 5, 4)
    np.testing.assert_allclose(ind.donchian_high(x, 2), arr(NAN, NAN, 3, 3, 5))
    np.testing.assert_allclose(ind.donchian_low(x, 2), arr(NAN, NAN, 1, 2, 2))


def test_swing_levels_cover_the_last_n_bars_including_the_current_one() -> None:
    x = arr(5, 3, 4, 2, 6)
    np.testing.assert_allclose(ind.swing_low(x, 3), arr(NAN, NAN, 3, 2, 2))
    np.testing.assert_allclose(ind.swing_high(x, 3), arr(NAN, NAN, 5, 4, 6))


def test_short_input_is_all_warm_up() -> None:
    assert np.isnan(ind.ema(arr(1, 2), 3)).all()
    assert np.isnan(ind.atr(arr(2, 3), arr(1, 2), arr(1.5, 2.5), 3)).all()
    assert np.isnan(ind.adx(arr(2, 3), arr(1, 2), arr(1.5, 2.5), 3)).all()
    assert ind.rsi(arr(), 14).shape == (0,)


@pytest.mark.parametrize(
    "call",
    [
        lambda: ind.sma(arr(1, 2), 0),
        lambda: ind.ema(arr(1, 2), 0),
        lambda: ind.rsi(arr(1, 2), 1),
        lambda: ind.atr(arr(1), arr(1), arr(1), 0),
        lambda: ind.adx(arr(1), arr(1), arr(1), 1),
        lambda: ind.bollinger_bands(arr(1, 2), 1, 2.0),
        lambda: ind.donchian_high(arr(1, 2), 0),
        lambda: ind.swing_low(arr(1, 2), 0),
    ],
)
def test_invalid_periods_are_rejected(call: object) -> None:
    with pytest.raises(ValueError, match=r"period|lookback"):
        call()  # type: ignore[operator]


# --- TA-Lib oracle on a random walk (warm-up included) -------------------------------


@pytest.mark.parametrize("period", [2, 14, 50])
def test_sma_matches_talib(walk: tuple[ind.FloatArray, ...], period: int) -> None:
    close = walk[2]
    np.testing.assert_allclose(ind.sma(close, period), talib.SMA(close, period), rtol=1e-10)


@pytest.mark.parametrize("period", [2, 20, 200])
def test_ema_matches_talib(walk: tuple[ind.FloatArray, ...], period: int) -> None:
    close = walk[2]
    np.testing.assert_allclose(ind.ema(close, period), talib.EMA(close, period), rtol=1e-10)


@pytest.mark.parametrize("period", [1, 14, 30])
def test_atr_matches_talib(walk: tuple[ind.FloatArray, ...], period: int) -> None:
    high, low, close = walk
    np.testing.assert_allclose(
        ind.atr(high, low, close, period), talib.ATR(high, low, close, period), rtol=1e-10
    )


@pytest.mark.parametrize("period", [2, 14, 30])
def test_rsi_matches_talib(walk: tuple[ind.FloatArray, ...], period: int) -> None:
    close = walk[2]
    np.testing.assert_allclose(ind.rsi(close, period), talib.RSI(close, period), rtol=1e-10)


@pytest.mark.parametrize("period", [2, 14, 30])
def test_adx_matches_talib(walk: tuple[ind.FloatArray, ...], period: int) -> None:
    high, low, close = walk
    np.testing.assert_allclose(
        ind.adx(high, low, close, period), talib.ADX(high, low, close, period), rtol=1e-10
    )


@pytest.mark.parametrize(("period", "num_std"), [(20, 2.0), (10, 1.5)])
def test_bollinger_bands_match_talib(
    walk: tuple[ind.FloatArray, ...], period: int, num_std: float
) -> None:
    close = walk[2]
    upper, middle, lower = talib.BBANDS(close, period, num_std, num_std)  # SMA middle
    bands = ind.bollinger_bands(close, period, num_std)
    np.testing.assert_allclose(bands.upper, upper, rtol=1e-9)
    np.testing.assert_allclose(bands.middle, middle, rtol=1e-9)
    np.testing.assert_allclose(bands.lower, lower, rtol=1e-9)


@pytest.mark.parametrize("lookback", [2, 20])
def test_donchian_matches_talib_shifted_by_one_bar(
    walk: tuple[ind.FloatArray, ...], lookback: int
) -> None:
    high, low, _ = walk
    shifted_max = np.concatenate([[NAN], talib.MAX(high, lookback)[:-1]])
    shifted_min = np.concatenate([[NAN], talib.MIN(low, lookback)[:-1]])
    np.testing.assert_allclose(ind.donchian_high(high, lookback), shifted_max)
    np.testing.assert_allclose(ind.donchian_low(low, lookback), shifted_min)


@pytest.mark.parametrize("lookback", [2, 10])
def test_swing_levels_match_talib(walk: tuple[ind.FloatArray, ...], lookback: int) -> None:
    high, low, _ = walk
    np.testing.assert_allclose(ind.swing_high(high, lookback), talib.MAX(high, lookback))
    np.testing.assert_allclose(ind.swing_low(low, lookback), talib.MIN(low, lookback))
