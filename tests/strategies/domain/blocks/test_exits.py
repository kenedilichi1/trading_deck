"""Exit rules propose an instruction at the close of bar i; the engine applies it."""

import numpy as np
import pytest

from desk.market_data.domain.bar import Timeframe
from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import NO_CHANGE, Entries, ExitInstruction
from desk.strategies.domain.blocks.exits import (
    AtrTrailing,
    AtrTrailingParams,
    BandMidTarget,
    BandMidTargetParams,
    BreakevenAfterR,
    BreakevenAfterRParams,
    ChannelTrailing,
    ChannelTrailingParams,
    FixedRrTarget,
    FixedRrTargetParams,
    OppositeSignal,
    OppositeSignalParams,
    SessionEnd,
    SessionEndParams,
    TimeStop,
    TimeStopParams,
)
from tests.bar_fixtures import bars_from_closes, bars_from_ohlc
from tests.strategies.domain.blocks.block_fixtures import context, mirror_closes, trade

FLAT = bars_from_closes([1.1] * 30)

# --- fixed_rr_target ----------------------------------------------------------------


def test_fixed_rr_target_is_n_times_the_initial_risk() -> None:
    exit_ = FixedRrTarget(FixedRrTargetParams(r_multiple=2.0)).prepare(context(FLAT))
    long = exit_.on_close(3, trade(Side.BUY, entry_price=1.1, risk=0.001))
    short = exit_.on_close(3, trade(Side.SELL, entry_price=1.1, risk=0.001))
    assert long.target == pytest.approx(1.102)
    assert short.target == pytest.approx(1.098)
    assert not long.close and long.stop is None
    assert long.reason == "fixed_rr_target"


# --- atr_trailing -------------------------------------------------------------------

RANGE_ROWS = [(1.0, 1.0005, 0.9995, 1.0), (1.0, 1.0005, 0.9995, 1.0), (1.0, 1.001, 0.999, 1.0)]


def test_atr_trailing_proposes_a_stop_n_atr_behind_the_best_price() -> None:
    exit_ = AtrTrailing(AtrTrailingParams(period=1, multiple=3.0)).prepare(
        context(bars_from_ohlc(RANGE_ROWS))
    )
    long = exit_.on_close(2, trade(Side.BUY, best_price=1.105))
    short = exit_.on_close(2, trade(Side.SELL, best_price=1.095))
    assert long.stop == pytest.approx(1.105 - 0.006)  # ATR(1) on bar 2 = 0.002
    assert short.stop == pytest.approx(1.095 + 0.006)
    assert not long.close and long.target is None


def test_atr_trailing_during_warm_up_changes_nothing() -> None:
    exit_ = AtrTrailing(AtrTrailingParams(period=1)).prepare(context(bars_from_ohlc(RANGE_ROWS)))
    assert exit_.on_close(0, trade(Side.BUY)) == NO_CHANGE


# --- channel_trailing ---------------------------------------------------------------

TRAIL_ROWS = [
    (1.000, 1.01, 0.990, 1.000),
    (1.000, 1.02, 0.995, 1.010),
    (1.010, 1.02, 0.980, 0.985),  # closes below the previous 2 lows (0.99): longs out
    (0.985, 1.03, 0.980, 1.025),  # closes above the previous 2 highs (1.02): shorts out
]


@pytest.mark.parametrize(("side", "closes_at"), [(Side.BUY, [2]), (Side.SELL, [3])])
def test_channel_trailing_closes_when_the_close_breaks_the_previous_n_bars(
    side: Side, closes_at: list[int]
) -> None:
    exit_ = ChannelTrailing(ChannelTrailingParams(lookback=2)).prepare(
        context(bars_from_ohlc(TRAIL_ROWS))
    )
    result = [i for i in range(4) if exit_.on_close(i, trade(side)).close]
    assert result == closes_at


# --- opposite_signal ----------------------------------------------------------------


def test_opposite_signal_closes_on_the_other_sides_entry() -> None:
    entries = Entries(long=np.array([False, True, False]), short=np.array([False, False, True]))
    exit_ = OppositeSignal(OppositeSignalParams()).prepare(
        context(bars_from_closes([1.1] * 3), entries=entries)
    )
    assert [i for i in range(3) if exit_.on_close(i, trade(Side.BUY)).close] == [2]
    assert [i for i in range(3) if exit_.on_close(i, trade(Side.SELL)).close] == [1]
    assert exit_.on_close(2, trade(Side.BUY)).reason == "opposite_signal"


def test_opposite_signal_requires_entry_signals() -> None:
    with pytest.raises(ValueError, match="entry signals"):
        OppositeSignal(OppositeSignalParams()).prepare(context(FLAT))


# --- time_stop ----------------------------------------------------------------------


@pytest.mark.parametrize("side", [Side.BUY, Side.SELL])
def test_time_stop_closes_after_n_bars_open(side: Side) -> None:
    exit_ = TimeStop(TimeStopParams(bars=3)).prepare(context(FLAT))
    open_trade = trade(side, entry_index=5)  # bars 5, 6, 7 are its first three bars
    assert [i for i in range(5, 10) if exit_.on_close(i, open_trade).close] == [7, 8, 9]


# --- session_end --------------------------------------------------------------------


@pytest.mark.parametrize("side", [Side.BUY, Side.SELL])
def test_session_end_closes_when_the_next_bar_would_open_at_or_after_the_time(
    side: Side,
) -> None:
    exit_ = SessionEnd(SessionEndParams(time="03:00")).prepare(context(FLAT))
    closes = [i for i in range(24) if exit_.on_close(i, trade(side)).close]
    assert closes == list(range(2, 23))  # bar 23 is followed by 00:00 the next day


def test_session_end_uses_the_timeframe_to_find_the_next_open() -> None:
    bars = bars_from_closes([1.1] * 3, start="2024-01-01 22:00", freq="4h")
    exit_ = SessionEnd(SessionEndParams(time="03:00")).prepare(
        context(bars, timeframe=Timeframe.H4)
    )
    assert not exit_.on_close(0, trade(Side.BUY)).close  # next bar opens 02:00
    assert exit_.on_close(1, trade(Side.BUY)).close  # next bar opens 06:00


# --- band_mid_target ----------------------------------------------------------------


def test_band_mid_target_targets_the_middle_band_while_price_is_below_it() -> None:
    exit_ = BandMidTarget(BandMidTargetParams(period=3)).prepare(
        context(bars_from_closes([1.0, 1.01, 0.98, 0.97]))
    )
    result = exit_.on_close(3, trade(Side.BUY))
    assert result.target == pytest.approx((1.01 + 0.98 + 0.97) / 3)
    assert not result.close
    assert exit_.on_close(1, trade(Side.BUY)) == NO_CHANGE  # warm-up


def test_band_mid_target_closes_when_price_has_already_reached_the_middle() -> None:
    exit_ = BandMidTarget(BandMidTargetParams(period=3)).prepare(
        context(bars_from_closes([1.0, 1.0, 1.0, 1.03]))
    )
    assert exit_.on_close(3, trade(Side.BUY)).close


def test_band_mid_target_short_side_mirrors_the_long_side() -> None:
    below = BandMidTarget(BandMidTargetParams(period=3)).prepare(
        context(bars_from_closes(mirror_closes([1.0, 1.01, 0.98, 0.97])))
    )
    assert below.on_close(3, trade(Side.SELL)).target == pytest.approx(
        2.0 - (1.01 + 0.98 + 0.97) / 3
    )
    reached = BandMidTarget(BandMidTargetParams(period=3)).prepare(
        context(bars_from_closes(mirror_closes([1.0, 1.0, 1.0, 1.03])))
    )
    assert reached.on_close(3, trade(Side.SELL)).close


# --- breakeven_after_r --------------------------------------------------------------


@pytest.mark.parametrize(
    ("side", "best", "moves"),
    [
        (Side.BUY, 1.1009, False),
        (Side.BUY, 1.101, True),  # exactly 1R
        (Side.BUY, 1.1050, True),
        (Side.SELL, 1.0991, False),
        (Side.SELL, 1.099, True),
    ],
)
def test_breakeven_after_r_moves_the_stop_to_entry_once_price_reaches_n_r(
    side: Side, best: float, moves: bool
) -> None:
    exit_ = BreakevenAfterR(BreakevenAfterRParams(r_multiple=1.0)).prepare(context(FLAT))
    result = exit_.on_close(3, trade(side, entry_price=1.1, risk=0.001, best_price=best))
    expected = ExitInstruction(stop=1.1, reason="breakeven_after_r") if moves else NO_CHANGE
    assert result == expected
