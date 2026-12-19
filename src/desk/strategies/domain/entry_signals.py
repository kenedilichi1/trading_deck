"""From an entry trigger's raw signals to the signals a strategy may act on.

Pure and causal, so the backtest engine and the live loop (M2) share it: the result at
bar i depends only on bars[0..i].
1. Every filter must permit the side.
2. The spec's direction removes the other side.
3. If the entry asks for it (`Entries.max_one_per_day`), only the first signal left per
   side per UTC day is kept. Counting after the filters means a filtered first break
   doesn't use up the day.
"""

import numpy as np
import pandas as pd

from desk.strategies.domain.blocks.base import BoolArray, Entries, MarketContext, Permission
from desk.strategies.domain.spec import Strategy


def first_per_utc_day(signals: BoolArray, index: pd.DatetimeIndex) -> BoolArray:
    """True only on the first True of each UTC day."""
    signals = np.asarray(signals, dtype=np.bool_)
    day = index.normalize().to_numpy()
    count = pd.Series(signals).groupby(day).cumsum().to_numpy(np.int64)
    return np.asarray(signals & (count == 1), dtype=np.bool_)


def entry_permissions(strategy: Strategy, ctx: MarketContext, entries: Entries) -> Permission:
    """The long and short signals left after the filters and the spec's direction, before
    the once-per-day rule (which needs memory across bars: see StrategySession)."""
    go_long = np.asarray(entries.long, dtype=np.bool_).copy()
    go_short = np.asarray(entries.short, dtype=np.bool_).copy()
    for f in strategy.filters:
        permission = f.permits(ctx)
        go_long &= np.asarray(permission.long, dtype=np.bool_)
        go_short &= np.asarray(permission.short, dtype=np.bool_)
    if strategy.spec.direction == "long":
        go_short[:] = False
    elif strategy.spec.direction == "short":
        go_long[:] = False
    return Permission(long=go_long, short=go_short)


def permitted_entries(strategy: Strategy, ctx: MarketContext, entries: Entries) -> Permission:
    """The long and short signals left after filters, direction and once-per-day."""
    permission = entry_permissions(strategy, ctx, entries)
    if not entries.max_one_per_day:
        return permission
    index = pd.DatetimeIndex(ctx.bars.index)
    return Permission(
        long=first_per_utc_day(permission.long, index),
        short=first_per_utc_day(permission.short, index),
    )
