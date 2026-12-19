"""Resample M1 bar frames to the desk's timeframes.

M15 and H1 align to UTC. H4 and D1 align to the New York close (17:00 America/New_York,
DST-aware): a D1 bar runs from one 17:00 NY to the next, giving five bars a week, and H4
bars start at the session open plus multiples of 4h. Bars are labelled by their UTC open
time. Periods with no M1 bars are dropped, never filled.

Minutes whose FX trade date (rolling at 17:00 New York) is a Saturday or Sunday, i.e.
stray ticks after the Friday close or before the Sunday open, are dropped before
aggregating, so a week never has a stub weekend D1 bar or stray H4/H1/M15 bars.
"""

from typing import Final
from zoneinfo import ZoneInfo

import numpy as np
import numpy.typing as npt
import pandas as pd

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.bars import empty_bars, validate_bars

NEW_YORK: Final = ZoneInfo("America/New_York")
_NY_CLOSE: Final = pd.Timedelta(hours=17)
_FOUR_HOURS: Final = pd.Timedelta(hours=4)
# Shifting New York time by 7 hours puts the 17:00 roll at midnight of the trade date.
_TO_TRADE_DATE: Final = pd.Timedelta(hours=24) - _NY_CLOSE
_SATURDAY: Final = 5

_AGGREGATION: Final = {
    **{f"{side}_open": "first" for side in ("bid", "ask")},
    **{f"{side}_high": "max" for side in ("bid", "ask")},
    **{f"{side}_low": "min" for side in ("bid", "ask")},
    **{f"{side}_close": "last" for side in ("bid", "ask")},
    "volume": "sum",
}


def session_starts(times: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """The UTC open of the New York session (17:00 NY to 17:00 NY) holding each time."""
    wall_clock = times.tz_convert(NEW_YORK).tz_localize(None)
    session_wall = (wall_clock - _NY_CLOSE).floor("D") + _NY_CLOSE
    # 17:00 is never inside a New York DST transition, so localising is unambiguous.
    return session_wall.tz_localize(NEW_YORK).tz_convert("UTC")


def period_starts(times: pd.DatetimeIndex, timeframe: Timeframe) -> pd.DatetimeIndex:
    """The UTC open time of the `timeframe` bar that each time falls into."""
    if timeframe is Timeframe.M15:
        return times.floor("15min")
    if timeframe is Timeframe.H1:
        return times.floor("h")
    sessions = session_starts(times)
    if timeframe is Timeframe.D1:
        return sessions
    return sessions + ((times - sessions) // _FOUR_HOURS) * _FOUR_HOURS


def on_weekend_trade_date(times: pd.DatetimeIndex) -> npt.NDArray[np.bool_]:
    """True where the FX trade date (rolling at 17:00 New York) is a Saturday or Sunday."""
    trade_wall_clock = times.tz_convert(NEW_YORK).tz_localize(None) + _TO_TRADE_DATE
    return np.asarray(trade_wall_clock.day_of_week >= _SATURDAY)


def resample(m1: pd.DataFrame, timeframe: Timeframe) -> pd.DataFrame:
    """Aggregate a validated M1 bar frame into `timeframe` bars, skipping weekend minutes."""
    bars = validate_bars(m1)
    bars = bars[~on_weekend_trade_date(pd.DatetimeIndex(bars.index))]
    if bars.empty:
        return empty_bars()
    starts = period_starts(pd.DatetimeIndex(bars.index), timeframe).rename("time")
    out = bars.groupby(starts, sort=True).agg(_AGGREGATION)
    out.index.name = "time"
    return validate_bars(out)
