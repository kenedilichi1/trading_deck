import numpy as np
import pandas as pd
import pytest

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.bars import validate_bars
from desk.market_data.domain.resample import period_starts
from tests.bar_fixtures import bars_from_closes, gappy_bars, random_walk_bars


def test_fixtures_produce_valid_frames() -> None:
    assert len(random_walk_bars(500, seed=1)) == 500
    bars = bars_from_closes([1.1, 1.2, 1.15], freq="4h")
    assert bars["bid_open"].iloc[1] == 1.1
    assert (bars["ask_close"] > bars["bid_close"]).all()


@pytest.mark.parametrize("timeframe", list(Timeframe))
def test_gappy_bars_gap_vary_their_spread_and_skip_weekends(timeframe: Timeframe) -> None:
    bars = gappy_bars(600, timeframe, seed=1)
    validate_bars(bars)
    assert len(bars) == 600
    index = pd.DatetimeIndex(bars.index)
    # Aligned like the desk's own bars: UTC for M15/H1, the New York close for H4/D1.
    assert (period_starts(index, timeframe) == index).all()
    # Opens differ from the previous close.
    jumps = np.abs(bars["bid_open"].to_numpy()[1:] - bars["bid_close"].to_numpy()[:-1])
    assert (jumps > 0).mean() > 0.9
    # The spread varies, at the open and at the close.
    spread = bars["ask_open"] - bars["bid_open"]
    assert spread.min() < 0.00012 < 0.0002 < spread.max()
    assert (bars["ask_close"] - bars["bid_close"]).std() > 0
    # Nothing between Friday 17:00 and Sunday 17:00 New York: weekend gaps in the index.
    ny = index.tz_convert("America/New_York")
    assert not (ny.day_of_week == 5).any()
    assert ((index[1:] - index[:-1]) > pd.Timedelta(hours=40)).sum() >= 1
