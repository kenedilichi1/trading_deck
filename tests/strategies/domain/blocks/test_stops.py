"""Stop rules: the initial stop for a signal on bar i, for both sides."""

import math

import numpy as np
import pytest

from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import Entries
from desk.strategies.domain.blocks.stops import (
    AtrStop,
    AtrStopParams,
    ChannelOpposite,
    ChannelOppositeParams,
    FixedPips,
    FixedPipsParams,
    SwingPoint,
    SwingPointParams,
)
from tests.bar_fixtures import bars_from_closes, bars_from_ohlc
from tests.strategies.domain.blocks.block_fixtures import context

RANGE_ROWS = [(1.0, 1.0005, 0.9995, 1.0), (1.0, 1.0005, 0.9995, 1.0), (1.0, 1.001, 0.999, 1.0)]


def test_atr_stop_is_n_atr_from_the_entry() -> None:
    # Flat closes: ATR(1) on bar 2 is its high-low range, 0.002.
    stop = AtrStop(AtrStopParams(period=1, multiple=2.0)).prepare(
        context(bars_from_ohlc(RANGE_ROWS))
    )
    assert stop.initial_stop(2, Side.BUY, 1.1) == pytest.approx(1.1 - 0.004)
    assert stop.initial_stop(2, Side.SELL, 1.1) == pytest.approx(1.1 + 0.004)


def test_atr_stop_during_warm_up_is_nan() -> None:
    stop = AtrStop(AtrStopParams(period=1)).prepare(context(bars_from_ohlc(RANGE_ROWS)))
    assert math.isnan(stop.initial_stop(0, Side.BUY, 1.1))


def test_fixed_pips_uses_the_instruments_pip_size() -> None:
    bars = bars_from_closes([1.1] * 3)
    stop = FixedPips(FixedPipsParams(pips=30)).prepare(context(bars))
    assert stop.initial_stop(0, Side.BUY, 1.1) == pytest.approx(1.097)
    assert stop.initial_stop(0, Side.SELL, 1.1) == pytest.approx(1.103)
    jpy = FixedPips(FixedPipsParams(pips=30)).prepare(
        context(bars_from_closes([150.0] * 3, wick=0.05), symbol="USDJPY")
    )
    assert jpy.initial_stop(0, Side.BUY, 150.0) == pytest.approx(149.7)


SWING_ROWS = [
    (1.0, 1.010, 1.000, 1.0),
    (1.0, 1.020, 0.990, 1.0),
    (1.0, 1.005, 0.995, 1.0),
    (1.0, 1.010, 1.000, 1.0),
]


def test_swing_point_goes_beyond_the_extreme_of_the_last_n_bars() -> None:
    stop = SwingPoint(SwingPointParams(lookback=3, buffer_pips=2)).prepare(
        context(bars_from_ohlc(SWING_ROWS))
    )
    assert stop.initial_stop(3, Side.BUY, 1.0) == pytest.approx(0.99 - 0.0002)
    assert stop.initial_stop(3, Side.SELL, 1.0) == pytest.approx(1.02 + 0.0002)
    assert math.isnan(stop.initial_stop(1, Side.BUY, 1.0))


def range_entries(n: int) -> Entries:
    no = np.zeros(n, dtype=np.bool_)
    return Entries(
        long=no,
        short=no,
        range_high=np.array([np.nan, 1.01, 1.02]),
        range_low=np.array([np.nan, 0.99, 0.98]),
    )


def test_channel_opposite_uses_the_other_side_of_the_range() -> None:
    bars = bars_from_closes([1.0] * 3)
    stop = ChannelOpposite(ChannelOppositeParams(buffer_pips=2)).prepare(
        context(bars, entries=range_entries(3))
    )
    assert stop.initial_stop(2, Side.BUY, 1.03) == pytest.approx(0.98 - 0.0002)
    assert stop.initial_stop(1, Side.SELL, 0.97) == pytest.approx(1.01 + 0.0002)
    assert math.isnan(stop.initial_stop(0, Side.BUY, 1.0))


def test_channel_opposite_requires_range_levels() -> None:
    bars = bars_from_closes([1.0] * 3)
    block = ChannelOpposite(ChannelOppositeParams())
    with pytest.raises(ValueError, match="range levels"):
        block.prepare(context(bars))
    no = np.zeros(3, dtype=np.bool_)
    with pytest.raises(ValueError, match="range levels"):
        block.prepare(context(bars, entries=Entries(long=no, short=no)))
