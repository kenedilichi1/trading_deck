"""Day review use case: which day to look at, and each strategy's signals on it."""

import logging
from collections.abc import Mapping, Sequence
from datetime import date

from desk.market_data.application.ports import BarStore
from desk.market_data.domain.bar import Timeframe
from desk.research.domain.day_review import (
    DayStrategyReview,
    Group,
    latest_day,
    review_strategy_day,
    unreadable_bars,
)
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.domain.spec import StrategySpec

_LOG = logging.getLogger(__name__)

# Looked at in this order when no day is asked for: the first with stored bars sets the day.
_LATEST_DAY_TIMEFRAMES = (Timeframe.H1, Timeframe.M15, Timeframe.H4, Timeframe.D1)


def latest_stored_day(symbol: str, store: BarStore) -> date | None:
    """The UTC day of the newest stored bar for `symbol`, or None when nothing is stored.

    A timeframe that cannot be read is logged and skipped."""
    for tf in _LATEST_DAY_TIMEFRAMES:
        try:
            bars = store.read(symbol, tf)
        except Exception:
            _LOG.warning("day review: cannot read %s %s bars", symbol, tf, exc_info=True)
            continue
        day = latest_day(bars)
        if day is not None:
            return day
    return None


def review_day(
    *,
    symbol: str,
    day: date,
    specs: Sequence[tuple[Group, StrategySpec]],
    store: BarStore,
    registry: Mapping[str, BlockDefinition],
) -> tuple[DayStrategyReview, ...]:
    """Evaluate every strategy independently on `day`; a failure is that strategy's review."""
    reviews: list[DayStrategyReview] = []
    for group, spec in specs:
        try:
            bars = store.read(symbol, Timeframe(spec.timeframe))
        except Exception as e:
            reviews.append(unreadable_bars(group, spec, symbol, e))
            continue
        reviews.append(
            review_strategy_day(
                group=group,
                spec=spec,
                symbol=symbol,
                target_day=day,
                bars=bars,
                registry=registry,
            )
        )
    return tuple(reviews)
