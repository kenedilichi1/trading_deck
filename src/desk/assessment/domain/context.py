"""Pure point-in-time context passed to confluence and the counter-case engine."""

from typing import Literal

from pydantic import Field

from desk.intelligence.domain.macro import IntelligenceSnapshot
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime
from desk.trading.domain.position import Position

StrategyStyle = Literal["trend", "mean_reversion", "breakout", "other"]


class AssessmentContext(Record):
    """Point-in-time market, intelligence, and strategy stats for assessing one signal."""

    now: UtcDatetime
    snapshot: IntelligenceSnapshot | None = None
    htf_trend_direction: int | None = Field(default=None, ge=-1, le=1)
    atr: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    nearest_level_distance: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    # Signed distance (price - ma): positive above moving average, negative below.
    ma_distance: float | None = Field(default=None, allow_inf_nan=False)
    adx: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    strategy_style: StrategyStyle = "other"
    minutes_to_next_news: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    open_positions: tuple[Position, ...] = ()
    spread_multiple: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    recent_win_rate: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    recent_trade_count: int = Field(default=0, ge=0)
    recent_expectancy_r: float | None = Field(default=None, allow_inf_nan=False)
    hour_base_rate_expectancy_r: float | None = Field(default=None, allow_inf_nan=False)
    hour_sample_count: int = Field(default=0, ge=0)
