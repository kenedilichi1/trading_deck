"""Turning an entry's raw signals into permitted ones: filters, direction, once per day."""

from collections.abc import Sequence

import numpy as np
import pandas as pd

from desk.strategies.domain.blocks.base import Entries
from desk.strategies.domain.entry_signals import first_per_utc_day, permitted_entries
from tests.bar_fixtures import bars_from_closes
from tests.fake_blocks import ScriptedEntry, ScriptedFilter
from tests.research.domain.test_engine import make_strategy
from tests.strategies.domain.blocks.block_fixtures import context, where

# Two UTC days of 6-hourly bars: 0-3 on day 1, 4-7 on day 2.
BARS = bars_from_closes([1.0] * 8, freq="6h")


def bools(*indices: int, n: int = 8) -> np.ndarray[tuple[int], np.dtype[np.bool_]]:
    out = np.zeros(n, dtype=np.bool_)
    out[list(indices)] = True
    return out


def entries(long: Sequence[int], short: Sequence[int] = (), *, once: bool = False) -> Entries:
    return Entries(long=bools(*long), short=bools(*short), max_one_per_day=once)


def test_first_per_utc_day_keeps_the_first_signal_of_each_day() -> None:
    index = pd.DatetimeIndex(BARS.index)
    assert where(first_per_utc_day(bools(1, 2, 3, 5, 7), index)) == [1, 5]
    assert where(first_per_utc_day(bools(), index)) == []


def test_filters_and_direction_apply_to_every_signal() -> None:
    strategy = make_strategy(
        ScriptedEntry(),
        filters=[ScriptedFilter(long=tuple(bool(b) for b in bools(2, 3, 5)))],
        direction="long",
    )
    out = permitted_entries(strategy, context(BARS), entries([1, 2, 5], [1, 2]))
    assert where(out.long) == [2, 5]
    assert where(out.short) == []


def test_without_the_once_per_day_rule_every_permitted_signal_stays() -> None:
    strategy = make_strategy(ScriptedEntry())
    out = permitted_entries(strategy, context(BARS), entries([1, 2, 3], [5, 6]))
    assert where(out.long) == [1, 2, 3]
    assert where(out.short) == [5, 6]


def test_once_per_day_counts_only_permitted_signals() -> None:
    # The day's first long break (bar 1) is filtered out: the next permitted one (bar 2)
    # is the day's signal. Each side counts separately.
    blocked_first = tuple(bool(b) for b in ~bools(1))
    strategy = make_strategy(ScriptedEntry(), filters=[ScriptedFilter(long=blocked_first)])
    out = permitted_entries(strategy, context(BARS), entries([1, 2, 3, 5, 6], [2, 3], once=True))
    assert where(out.long) == [2, 5]
    assert where(out.short) == [2]


def test_once_per_day_comes_after_the_direction() -> None:
    strategy = make_strategy(ScriptedEntry(), direction="short")
    out = permitted_entries(strategy, context(BARS), entries([1], [2, 3], once=True))
    assert where(out.long) == []
    assert where(out.short) == [2]
