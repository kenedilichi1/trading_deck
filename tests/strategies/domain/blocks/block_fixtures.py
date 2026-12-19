"""Helpers for block tests: market contexts, mirrored bars and readable outputs."""

from collections.abc import Sequence

import numpy as np
import numpy.typing as npt
import pandas as pd

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import Entries, MarketContext, TradeState

Row = tuple[float, float, float, float]

MIRROR_AXIS = 2.0


def context(
    bars: pd.DataFrame,
    *,
    symbol: str = "EURUSD",
    timeframe: Timeframe = Timeframe.H1,
    entries: Entries | None = None,
    rate_differential: npt.NDArray[np.float64] | None = None,
) -> MarketContext:
    return MarketContext(
        bars=bars,
        instrument=INSTRUMENTS[symbol],
        timeframe=timeframe,
        entries=entries,
        rate_differential=rate_differential,
    )


def mirror_rows(rows: Sequence[Row]) -> list[Row]:
    """Reflect bid OHLC around 2.0: rises become falls, so long cases become short ones."""
    a = MIRROR_AXIS
    return [(a - o, a - low, a - high, a - c) for o, high, low, c in rows]


def mirror_closes(closes: Sequence[float]) -> list[float]:
    return [MIRROR_AXIS - c for c in closes]


def where(mask: npt.NDArray[np.bool_]) -> list[int]:
    return [int(i) for i in np.flatnonzero(mask)]


def trade(
    side: Side,
    *,
    entry_price: float = 1.1,
    risk: float = 0.001,
    entry_index: int = 0,
    best_price: float | None = None,
    stop: float | None = None,
    target: float | None = None,
) -> TradeState:
    initial_stop = entry_price - side.sign * risk
    return TradeState(
        side=side,
        signal_index=max(entry_index - 1, 0),
        entry_index=entry_index,
        entry_price=entry_price,
        initial_stop=initial_stop,
        stop=initial_stop if stop is None else stop,
        target=target,
        best_price=entry_price if best_price is None else best_price,
    )
