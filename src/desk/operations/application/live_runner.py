"""Unattended live/demo loop runner (M5).

Startup sequence:
1. Check kill switch (Rule 8) — refuse to start if engaged.
2. Reconcile unsettled intents against the broker.
3. Load or start the RiskBook, reconstructing missed 17:00 New York day/week rolls
   from broker fill history using net P&L (realized_pnl - commission).
4. Persist the updated RiskBook.

Loop sequence:
- Check kill switch and stop_event before every tick.
- Reconcile intents and invoke on_tick(now).
"""

import threading
from collections.abc import Callable
from datetime import date, datetime, time
from typing import Literal, Protocol
from zoneinfo import ZoneInfo

from desk.risk.domain.book import RiskBook, trade_date_of, week_start_of
from desk.shared.domain.money import Money
from desk.trading.domain.account import AccountState
from desk.trading.domain.fill import Fill
from desk.trading.domain.intent import OrderIntent

NY = ZoneInfo("America/New_York")
StartupOutcome = Literal["ready", "kill_switch_engaged"]
StopReason = Literal["stopped", "kill_switch_engaged"]


class LiveBrokerPort(Protocol):
    def account(self) -> AccountState: ...

    def fills_since(self, time: datetime) -> tuple[Fill, ...]: ...


class LiveExecutorPort(Protocol):
    def reconcile(self, account_id: str) -> tuple[OrderIntent, ...]: ...


class RiskBookStorePort(Protocol):
    def load(self, account_id: str) -> RiskBook | None: ...

    def save(self, book: RiskBook) -> None: ...


def net_fill_pnl(fill: Fill) -> Money:
    """Net realised P&L of a fill in account currency (after commission)."""
    return fill.realized_pnl - fill.commission


def _roll_boundary_utc(trade_date: date) -> datetime:
    """UTC instant when `trade_date` opened: 17:00 New York the previous calendar day."""
    from datetime import timedelta

    prev_day = trade_date - timedelta(days=1)
    ny_open = datetime.combine(prev_day, time(17, 0), tzinfo=NY)
    return ny_open.astimezone(ZoneInfo("UTC"))


class LiveRunner:
    def __init__(
        self,
        *,
        account_id: str,
        broker: LiveBrokerPort,
        executor: LiveExecutorPort,
        risk_books: RiskBookStorePort,
        kill_switch: Callable[[], bool],
        now: Callable[[], datetime],
        on_tick: Callable[[datetime], None],
    ) -> None:
        self._account_id = account_id
        self._broker = broker
        self._executor = executor
        self._risk_books = risk_books
        self._kill_switch = kill_switch
        self._now = now
        self._on_tick = on_tick

    def startup(self) -> StartupOutcome:
        if self._kill_switch():
            return "kill_switch_engaged"
        self._executor.reconcile(self._account_id)
        when = self._now()
        acct = self._broker.account()
        stored = self._risk_books.load(self._account_id)
        if stored is None:
            book = RiskBook.start(acct, when)
        else:
            today = trade_date_of(when)
            week = week_start_of(today)
            day_open = _roll_boundary_utc(today)
            week_open = _roll_boundary_utc(week)
            earliest = min(day_open, week_open)
            fills = self._broker.fills_since(earliest)
            day_pnls = [net_fill_pnl(f) for f in fills if f.time >= day_open]
            week_pnls = [net_fill_pnl(f) for f in fills if f.time >= week_open]
            book = stored.recover_from_fills(
                acct,
                when,
                day_realised_pnls=day_pnls,
                week_realised_pnls=week_pnls,
            )
        self._risk_books.save(book)
        return "ready"

    def run_until_stopped(
        self,
        *,
        stop_event: threading.Event,
        interval_seconds: float = 60.0,
    ) -> StopReason:
        while not stop_event.is_set():
            if self._kill_switch():
                return "kill_switch_engaged"
            self._executor.reconcile(self._account_id)
            self._on_tick(self._now())
            if stop_event.wait(interval_seconds):
                return "stopped"
        return "stopped"
