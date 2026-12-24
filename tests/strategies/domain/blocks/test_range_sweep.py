"""Unit tests for the range_sweep entry block (Asian range liquidity sweep)."""

import numpy as np
import pandas as pd
import pytest

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.strategies.domain.blocks.base import MarketContext
from desk.strategies.domain.blocks.entries import RangeSweep, RangeSweepParams


def _ctx_with_bars(rows: list[tuple[str, float, float, float, float]]) -> MarketContext:
    idx = pd.DatetimeIndex([pd.Timestamp(t, tz="UTC") for t, *_ in rows], name="time")
    frame = pd.DataFrame(
        {
            "bid_open": [o for _, o, _, _, _ in rows],
            "bid_high": [h for _, _, h, _, _ in rows],
            "bid_low": [lo for _, _, _, lo, _ in rows],
            "bid_close": [c for _, _, _, _, c in rows],
            "ask_open": [o + 0.0001 for _, o, _, _, _ in rows],
            "ask_high": [h + 0.0001 for _, _, h, _, _ in rows],
            "ask_low": [lo + 0.0001 for _, _, _, lo, _ in rows],
            "ask_close": [c + 0.0001 for _, _, _, _, c in rows],
            "volume": np.full(len(rows), 100),
        },
        index=idx,
    )
    return MarketContext(bars=frame, instrument=INSTRUMENTS["EURUSD"], timeframe=Timeframe.M15)


def test_range_sweep_fires_long_and_short_on_wick_rejection() -> None:
    rows = [
        # Asian range [00:00, 07:00): high = 1.1020, low = 1.1000
        ("2026-01-05 01:00", 1.1010, 1.1020, 1.1000, 1.1012),
        # 07:15: sweeps low to 1.0997 (-3 pips < -1 pip) and closes back inside at 1.1003 -> LONG
        ("2026-01-05 07:15", 1.1002, 1.1005, 1.0997, 1.1003),
        # 07:30: sweeps high to 1.1023 (+3 pips > +1 pip) and closes back inside at 1.1017 -> SHORT
        ("2026-01-05 07:30", 1.1018, 1.1023, 1.1015, 1.1017),
        # 07:45: sweeps high to 1.1023 and CLOSES outside at 1.1022 -> NO short signal
        ("2026-01-05 07:45", 1.1019, 1.1023, 1.1018, 1.1022),
        # 10:15: after entry_until -> NO signal even if it sweeps
        ("2026-01-05 10:15", 1.1002, 1.1005, 1.0995, 1.1004),
    ]
    block = RangeSweep(
        RangeSweepParams(
            range_start="00:00", range_end="07:00", entry_until="10:00", min_sweep_pips=1.0
        )
    )
    out = block.entries(_ctx_with_bars(rows))
    assert out.long.tolist() == [False, True, False, False, False]
    assert out.short.tolist() == [False, False, True, False, False]
    assert out.max_one_per_day is True


def test_range_sweep_ignores_tiny_sweep_below_min_pips() -> None:
    rows = [
        ("2026-01-05 01:00", 1.1010, 1.1020, 1.1000, 1.1012),
        # Sweeps low by only 0.5 pips (< 1.0 min_sweep_pips) -> NO signal
        ("2026-01-05 07:15", 1.1002, 1.1005, 1.09995, 1.1003),
    ]
    block = RangeSweep(RangeSweepParams(min_sweep_pips=1.0))
    out = block.entries(_ctx_with_bars(rows))
    assert out.long.tolist() == [False, False]
    assert out.short.tolist() == [False, False]


def test_range_sweep_rejects_unordered_times() -> None:
    with pytest.raises(ValueError, match="range_start < range_end < entry_until"):
        RangeSweepParams(range_start="07:00", range_end="07:00", entry_until="10:00")
