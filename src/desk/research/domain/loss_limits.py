"""The policy's loss limits inside a backtest, run the way the live loop runs them.

A RiskBook is updated with the marked equity at every bar close (the loop refreshes it at
each strategy-bar close). An entry decided at a close is blocked while a limit is hit:
the daily limit until the next FX trade date, the weekly one until the next week, the
drawdown limit (the kill switch) for the rest of the run. The reason an entry is blocked
follows the risk manager's order: kill switch (engaged at an earlier close), daily, weekly,
then the drawdown limit. The switch engages at the close where the drawdown limit is first
hit, even with no signal then. Live it engages when an entry is evaluated, so the two differ
only if equity recovers above the limit before the next signal. Open positions are not the
guard's business: their stops stay.
"""

from datetime import date, datetime
from decimal import Decimal

from desk.research.domain.result import LimitBreach
from desk.risk.domain.book import RiskBook
from desk.risk.domain.policy import RiskPolicy
from desk.shared.domain.money import Money
from desk.trading.domain.account import AccountState

ACCOUNT_ID = "backtest"


class LossLimitGuard:
    def __init__(
        self, policy: RiskPolicy, currency: str, start_equity: float, now: datetime
    ) -> None:
        self._policy = policy
        self._currency = currency
        self._book = RiskBook.start(self._account(start_equity, now), now)
        self._killed = False  # the drawdown limit was hit at an earlier close
        self._killed_before_mark = False
        self._daily = False
        self._weekly = False
        self._drawdown = False
        self._breached_day: date | None = None
        self._breached_week: date | None = None
        self.breaches: list[LimitBreach] = []

    def mark(self, equity: float, now: datetime) -> None:
        """Take the equity at a bar close: roll the book, note each limit newly hit."""
        account = self._account(equity, now)
        self._book = self._book.update(account, now)
        money = account.equity
        self._killed_before_mark = self._killed
        self._daily = self._book.daily_limit_hit(self._policy, money)
        self._weekly = self._book.weekly_limit_hit(self._policy, money)
        self._drawdown = self._book.drawdown_hit(self._policy, money)
        if self._daily and self._breached_day != self._book.trade_date:
            self._breached_day = self._book.trade_date
            self.breaches.append(LimitBreach("daily", now, equity))
        if self._weekly and self._breached_week != self._book.week_start:
            self._breached_week = self._book.week_start
            self.breaches.append(LimitBreach("weekly", now, equity))
        if self._drawdown and not self._killed:
            self.breaches.append(LimitBreach("drawdown", now, equity))
            self._killed = True

    def block_reason(self) -> str | None:
        """Why an entry decided at the last marked close is skipped, or None to allow it."""
        if self._killed_before_mark:
            return "kill_switch"
        if self._daily:
            return "daily_limit"
        if self._weekly:
            return "weekly_limit"
        if self._drawdown:
            return "kill_switch"
        return None

    def _account(self, equity: float, now: datetime) -> AccountState:
        # Rounded to 1e-10: float noise must not tip equity across a limit.
        money = Money(amount=Decimal(repr(round(equity, 10))), currency=self._currency)
        return AccountState(account_id=ACCOUNT_ID, balance=money, equity=money, time=now)
