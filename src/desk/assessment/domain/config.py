"""Pure configuration records for confluence, counter-case checks, and the desk head."""

from typing import Self

from pydantic import Field, model_validator

from desk.shared.domain.record import Record


class CheckConfig(Record):
    """Base configuration for a counter-case check. Disabled by default until proven by ablation."""

    enabled: bool = False
    veto: bool = False
    penalty: float = Field(default=0.25, ge=0.0, le=1.0, allow_inf_nan=False)


class TrendAgainstConfig(CheckConfig):
    pass


class TooCloseToLevelConfig(CheckConfig):
    min_atr_multiple: float = Field(default=0.5, gt=0.0, allow_inf_nan=False)


class OverextendedConfig(CheckConfig):
    max_atr_multiple: float = Field(default=2.5, gt=0.0, allow_inf_nan=False)


class WrongRegimeConfig(CheckConfig):
    trend_min_adx: float = Field(default=20.0, ge=0.0, allow_inf_nan=False)
    mean_reversion_max_adx: float = Field(default=30.0, ge=0.0, allow_inf_nan=False)


class NewsDueConfig(CheckConfig):
    caution_minutes: float = Field(default=60.0, gt=0.0, allow_inf_nan=False)


class FundamentalsAgainstConfig(CheckConfig):
    opposing_threshold: float = Field(default=0.4, gt=0.0, le=1.0, allow_inf_nan=False)


class CorrelatedExposureConfig(CheckConfig):
    max_same_direction_currency_positions: int = Field(default=1, ge=1)


class PoorLiquidityConfig(CheckConfig):
    max_spread_multiple: float = Field(default=2.0, gt=0.0, allow_inf_nan=False)
    thin_hours_utc: tuple[int, ...] = (21, 22, 23, 0, 1)

    @model_validator(mode="after")
    def _hours_in_range(self) -> Self:
        invalid = [hour for hour in self.thin_hours_utc if not 0 <= hour <= 23]
        if invalid:
            raise ValueError(f"thin_hours_utc values must be in 0..23, got {invalid}")
        return self


class StrategyGoneColdConfig(CheckConfig):
    min_trades: int = Field(default=10, ge=1)
    min_win_rate: float = Field(default=0.35, ge=0.0, le=1.0, allow_inf_nan=False)
    min_expectancy_r: float = Field(default=-0.1, allow_inf_nan=False)


class HistoricalBaseRateConfig(CheckConfig):
    min_samples: int = Field(default=20, ge=1)
    min_expectancy_r: float = Field(default=0.0, allow_inf_nan=False)


class CounterCaseConfig(Record):
    """Settings for all 10 counter-case checks; every check starts disabled by default."""

    trend_against: TrendAgainstConfig = Field(default_factory=TrendAgainstConfig)
    too_close_to_level: TooCloseToLevelConfig = Field(default_factory=TooCloseToLevelConfig)
    overextended: OverextendedConfig = Field(default_factory=OverextendedConfig)
    wrong_regime: WrongRegimeConfig = Field(default_factory=WrongRegimeConfig)
    news_due: NewsDueConfig = Field(default_factory=NewsDueConfig)
    fundamentals_against: FundamentalsAgainstConfig = Field(
        default_factory=FundamentalsAgainstConfig
    )
    correlated_exposure: CorrelatedExposureConfig = Field(default_factory=CorrelatedExposureConfig)
    poor_liquidity: PoorLiquidityConfig = Field(default_factory=PoorLiquidityConfig)
    strategy_gone_cold: StrategyGoneColdConfig = Field(default_factory=StrategyGoneColdConfig)
    historical_base_rate: HistoricalBaseRateConfig = Field(default_factory=HistoricalBaseRateConfig)


class ConfluenceWeights(Record):
    """Non-negative weights for the 5 bull-case confluence sources."""

    rate_diff: float = Field(default=0.25, ge=0.0, allow_inf_nan=False)
    news_bias: float = Field(default=0.20, ge=0.0, allow_inf_nan=False)
    calendar: float = Field(default=0.15, ge=0.0, allow_inf_nan=False)
    positioning: float = Field(default=0.15, ge=0.0, allow_inf_nan=False)
    htf_trend: float = Field(default=0.25, ge=0.0, allow_inf_nan=False)


class AssessmentConfig(Record):
    """Complete desk-head assessment configuration (non-risk; separate from config/risk.yaml)."""

    confluence: ConfluenceWeights = Field(default_factory=ConfluenceWeights)
    counter_case: CounterCaseConfig = Field(default_factory=CounterCaseConfig)
    full_threshold: float = Field(default=0.0, allow_inf_nan=False)
    half_threshold: float = Field(default=-0.5, allow_inf_nan=False)

    @model_validator(mode="after")
    def _thresholds_ordered(self) -> Self:
        if self.half_threshold > self.full_threshold:
            raise ValueError("half_threshold must be <= full_threshold")
        return self
