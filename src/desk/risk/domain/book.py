"""The RiskBook aggregate: one account's baselines for the loss limits.

The day starts at 17:00 New York (the FX trade date, as in market_data's calendar) and the
week at the Sunday 17:00 New York open, whose trade date is Monday. The book is persisted
after every update, so the limits survive restarts. A baseline is the equity seen at the
first update after its roll, which on a quiet open is the equity at the roll itself.
"""

from collections.abc import Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Self

import pandas as pd

from desk.market_data.domain.calendar import trade_dates
from desk.risk.domain.policy import RiskPolicy
from desk.shared.domain.money import Money
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime
from desk.trading.domain.account import AccountState


def trade_date_of(now: datetime) -> date:
    """The FX trade date of an instant; exactly 17:00 New York starts the next one."""
    stamp: pd.Timestamp = trade_dates(pd.DatetimeIndex([now]))[0]
    return stamp.date()


def week_start_of(trade_date: date) -> date:
    """The Monday trade date that opens the trade date's week (Saturday and Sunday trade
    dates, when the market is shut, belong to the week before)."""
    return trade_date - timedelta(days=trade_date.weekday())


def _floor_after_loss(base: Money, pct: Decimal) -> Money:
    return base * ((100 - pct) / 100)


def reconstruct_roll_equity(current_equity: Money, realised_pnls: Sequence[Money]) -> Money:
    """Reconstruct account equity at a missed roll boundary by removing post-roll realised P&L."""
    total_pnl = Money.zero(current_equity.currency)
    for pnl in realised_pnls:
        total_pnl = total_pnl + pnl
    return current_equity - total_pnl


class RiskBook(Record):
    account_id: str
    trade_date: date
    day_start_equity: Money
    week_start: date  # the Monday trade date opening the week
    week_start_equity: Money
    peak_equity: Money
    last_update: UtcDatetime

    @classmethod
    def start(cls, account: AccountState, now: datetime) -> Self:
        """A new book with every baseline at the current equity."""
        today = trade_date_of(now)
        return cls(
            account_id=account.account_id,
            trade_date=today,
            day_start_equity=account.equity,
            week_start=week_start_of(today),
            week_start_equity=account.equity,
            peak_equity=account.equity,
            last_update=now,
        )

    def update(self, account: AccountState, now: datetime) -> Self:
        """Roll the day and the week if `now` is past their boundaries, and raise the peak."""
        if account.account_id != self.account_id:
            raise ValueError(
                f"risk book of {self.account_id!r} can't take the account state of"
                f" {account.account_id!r}"
            )
        if now < self.last_update:
            raise ValueError(f"update at {now} is earlier than the last update {self.last_update}")
        equity = account.equity
        changes: dict[str, object] = {
            "peak_equity": max(self.peak_equity, equity),  # CurrencyMismatch on a new currency
            "last_update": now,
        }
        today = trade_date_of(now)
        if today > self.trade_date:
            changes |= {"trade_date": today, "day_start_equity": equity}
        week = week_start_of(today)
        if week > self.week_start:
            changes |= {"week_start": week, "week_start_equity": equity}
        # Validated again (not model_copy) so `now` is normalised to UTC like any field.
        return type(self).model_validate(dict(self) | changes)

    def recover_from_fills(
        self,
        account: AccountState,
        now: datetime,
        *,
        day_realised_pnls: Sequence[Money],
        week_realised_pnls: Sequence[Money],
    ) -> Self:
        """Roll baselines on restart, reconstructing missed day/week starts from post-roll P&L."""
        if account.account_id != self.account_id:
            raise ValueError(
                f"risk book of {self.account_id!r} can't take the account state of"
                f" {account.account_id!r}"
            )
        if now < self.last_update:
            raise ValueError(f"update at {now} is earlier than the last update {self.last_update}")
        equity = account.equity
        today = trade_date_of(now)
        week = week_start_of(today)
        peak = max(self.peak_equity, equity)
        changes: dict[str, object] = {"last_update": now}
        if today > self.trade_date:
            day_base = reconstruct_roll_equity(equity, day_realised_pnls)
            peak = max(peak, day_base)
            changes |= {"trade_date": today, "day_start_equity": day_base}
        if week > self.week_start:
            week_base = reconstruct_roll_equity(equity, week_realised_pnls)
            peak = max(peak, week_base)
            changes |= {"week_start": week, "week_start_equity": week_base}
        changes["peak_equity"] = peak
        return type(self).model_validate(dict(self) | changes)

    def daily_limit_hit(self, policy: RiskPolicy, equity: Money) -> bool:
        """Equity at or below the day-start equity less `daily_pct`."""
        return equity <= _floor_after_loss(self.day_start_equity, policy.loss_limits.daily_pct)

    def weekly_limit_hit(self, policy: RiskPolicy, equity: Money) -> bool:
        """Equity at or below the week-start equity less `weekly_pct`."""
        return equity <= _floor_after_loss(self.week_start_equity, policy.loss_limits.weekly_pct)

    def drawdown_hit(self, policy: RiskPolicy, equity: Money) -> bool:
        """Equity at or below the peak less `max_drawdown_pct`: the kill switch engages."""
        limit = policy.loss_limits.max_drawdown_pct
        return equity <= _floor_after_loss(self.peak_equity, limit)
