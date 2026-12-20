"""The owner's risk policy. Construction fails on any unknown key, missing key or
inconsistent limit, so a typo can never silently relax a rule."""

from decimal import Decimal
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from desk.market_data.domain.instrument import INSTRUMENTS
from desk.shared.domain.record import Record

Percent = Field(gt=0, le=100, allow_inf_nan=False)


class PerTrade(Record):
    risk_pct: Decimal = Percent
    max_risk_pct: Decimal = Percent
    require_stop_loss: Literal[True]

    @model_validator(mode="after")
    def _risk_within_ceiling(self) -> Self:
        if self.risk_pct > self.max_risk_pct:
            raise ValueError("per_trade.risk_pct exceeds per_trade.max_risk_pct")
        return self


class LossLimits(Record):
    daily_pct: Decimal = Percent
    weekly_pct: Decimal = Percent
    max_drawdown_pct: Decimal = Percent

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if not self.daily_pct <= self.weekly_pct <= self.max_drawdown_pct:
            raise ValueError("loss limits must satisfy daily <= weekly <= max_drawdown")
        return self


class Exposure(Record):
    max_risk_per_currency_pct: Decimal = Percent
    max_open_trades: int = Field(ge=1)


class NewsBlackout(Record):
    impact: Literal["low", "medium", "high"]
    minutes_before: int = Field(ge=0)
    minutes_after: int = Field(ge=0)


class Shock(Record):
    severe_blocks_new_trades: Literal[True]
    elevated_size_multiplier: Decimal = Field(ge=0, le=1, allow_inf_nan=False)


class Leverage(Record):
    # None until the owner sets it: the risk manager then refuses every trade.
    max_leverage: Decimal | None = Field(default=None, gt=0, le=500, allow_inf_nan=False)


class KillSwitch(Record):
    flag_file: Path


class RiskPolicy(Record):
    account_mode: Literal["demo", "live"]
    allowed_pairs: tuple[str, ...] = Field(min_length=1)
    per_trade: PerTrade
    loss_limits: LossLimits
    exposure: Exposure
    news_blackout: NewsBlackout
    shock: Shock
    kill_switch: KillSwitch
    leverage: Leverage = Leverage()

    @model_validator(mode="after")
    def _pairs_are_known(self) -> Self:
        unknown = sorted(set(self.allowed_pairs) - set(INSTRUMENTS))
        if unknown:
            raise ValueError(f"unknown pairs in allowed_pairs: {unknown}")
        return self

    @model_validator(mode="after")
    def _currency_cap_covers_one_trade(self) -> Self:
        if self.exposure.max_risk_per_currency_pct < self.per_trade.risk_pct:
            raise ValueError("exposure cap per currency is smaller than one trade's risk")
        return self
