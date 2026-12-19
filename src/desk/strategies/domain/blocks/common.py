"""Small helpers shared by the building blocks."""

from typing import Annotated, Final

import numpy as np
import numpy.typing as npt
import pandas as pd
from pydantic import Field

from desk.strategies.domain.blocks.base import BoolArray, FloatArray, MarketContext

# Float comparisons on prices ("at most 1.5 pips", "reached 1R") allow this much slack,
# far below a pipette, so 1.10015 - 1.10000 counts as 1.5 pips.
EPSILON: Final = 1e-9

TimeOfDay = Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="UTC HH:MM")]
Period = Annotated[int, Field(ge=1)]
# RSI, ADX and Bollinger bands need at least two bars.
StatPeriod = Annotated[int, Field(ge=2)]
PositiveFloat = Annotated[float, Field(gt=0)]
NonNegativeFloat = Annotated[float, Field(ge=0)]
IntArray = npt.NDArray[np.int64]


def minutes(hhmm: str) -> int:
    hours, mins = hhmm.split(":")
    return int(hours) * 60 + int(mins)


def minutes_of_day(index: pd.DatetimeIndex) -> IntArray:
    """Each bar's open time of day in UTC, in minutes since midnight."""
    return np.asarray(index.hour * 60 + index.minute, dtype=np.int64)


def bid(ctx: MarketContext, field: str) -> FloatArray:
    return ctx.bars[f"bid_{field}"].to_numpy(np.float64)


def pip(ctx: MarketContext) -> float:
    return float(ctx.instrument.pip_size)


def previous(values: FloatArray) -> FloatArray:
    """The value one bar earlier (NaN on bar 0)."""
    return np.concatenate([[np.nan], values[:-1]]) if len(values) else values


def nothing(ctx: MarketContext) -> BoolArray:
    return np.zeros(len(ctx.bars), dtype=np.bool_)
