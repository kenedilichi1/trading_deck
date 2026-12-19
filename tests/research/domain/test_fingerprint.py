import pandas as pd

from desk.research.domain.fingerprint import bars_hash
from tests.bar_fixtures import random_walk_bars


def test_same_bars_same_hash() -> None:
    a = bars_hash(random_walk_bars(100, seed=4))
    assert a == bars_hash(random_walk_bars(100, seed=4))
    assert len(a) == 64
    assert int(a, 16) >= 0


def test_any_price_or_time_change_changes_the_hash() -> None:
    bars = random_walk_bars(100, seed=4)
    values = bars.to_numpy(copy=True)
    values[50, 0] += 0.00001
    moved = pd.DataFrame(values, index=bars.index, columns=bars.columns)
    shifted = bars.copy()
    shifted.index = bars.index + pd.Timedelta(minutes=1)
    assert len({bars_hash(bars), bars_hash(moved), bars_hash(shifted)}) == 3


def test_truncation_changes_the_hash() -> None:
    bars = random_walk_bars(100, seed=4)
    assert bars_hash(bars) != bars_hash(bars.iloc[:99])
