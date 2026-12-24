"""Offline tests for LiveRunner startup recovery, kill-switch gating, and clean shutdown."""

import threading
from datetime import UTC, date, datetime
from decimal import Decimal

from desk.operations.application.live_runner import LiveRunner, net_fill_pnl
from desk.risk.domain.book import RiskBook
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.trading.domain.account import AccountState
from desk.trading.domain.fill import Fill
from desk.trading.domain.intent import OrderIntent

NOW = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)  # Tuesday


def _usd(amount: str | int) -> Money:
    return Money(amount=Decimal(amount), currency="USD")


def _fill(fill_id: str, realized: str, commission: str, when: datetime) -> Fill:
    return Fill(
        id=fill_id,
        account_id="acct-1",
        position_id="P1",
        client_id="c-1",
        symbol="EURUSD",
        side=Side.SELL,
        units=10_000,
        price=Decimal("1.10000"),
        time=when,
        reason="close",
        commission=_usd(commission),
        realized_pnl=_usd(realized),
    )


class FakeBroker:
    def __init__(self, equity: str, fills: tuple[Fill, ...] = ()) -> None:
        self._equity = _usd(equity)
        self._fills = fills

    def account(self) -> AccountState:
        return AccountState(
            account_id="acct-1",
            balance=self._equity,
            equity=self._equity,
            time=NOW,
        )

    def fills_since(self, time: datetime) -> tuple[Fill, ...]:
        return tuple(f for f in self._fills if f.time >= time)


class FakeExecutor:
    def __init__(self) -> None:
        self.reconcile_calls = 0

    def reconcile(self, account_id: str) -> tuple[OrderIntent, ...]:
        assert account_id == "acct-1"
        self.reconcile_calls += 1
        return ()


class FakeRiskBooks:
    def __init__(self, stored: RiskBook | None = None) -> None:
        self.stored = stored

    def load(self, account_id: str) -> RiskBook | None:
        return self.stored

    def save(self, book: RiskBook) -> None:
        self.stored = book


def test_net_fill_pnl_subtracts_commission() -> None:
    fill = _fill("F1", "-100.00", "7.50", NOW)
    assert net_fill_pnl(fill) == _usd("-107.50")


def test_startup_recovers_missed_roll_subtracting_commission() -> None:
    # Stored book is from Friday 15:00 NY (2026-12-04 20:00 UTC) with $10,000.
    friday_book = RiskBook.start(
        AccountState(
            account_id="acct-1",
            balance=_usd(10_000),
            equity=_usd(10_000),
            time=datetime(2026, 12, 4, 20, 0, tzinfo=UTC),
        ),
        datetime(2026, 12, 4, 20, 0, tzinfo=UTC),
    )
    # Two fills closed after the missed Sunday/Monday roll:
    #   Monday (week roll, before Tuesday day roll): -100 - 5 = -105
    #   Tuesday (after Monday 17:00 NY day roll): -50 - 5 = -55
    # Total net = -160, current equity = 9,840.
    fills = (
        _fill("F1", "-100", "5", datetime(2026, 12, 7, 15, 0, tzinfo=UTC)),
        _fill("F2", "-50", "5", datetime(2026, 12, 8, 8, 0, tzinfo=UTC)),
    )
    broker = FakeBroker("9840", fills)
    executor = FakeExecutor()
    books = FakeRiskBooks(friday_book)
    runner = LiveRunner(
        account_id="acct-1",
        broker=broker,
        executor=executor,
        risk_books=books,
        kill_switch=lambda: False,
        now=lambda: NOW,
        on_tick=lambda _: None,
    )

    outcome = runner.startup()
    assert outcome == "ready"
    assert executor.reconcile_calls == 1
    assert books.stored is not None
    assert books.stored.trade_date == date(2026, 12, 8)
    assert books.stored.week_start == date(2026, 12, 7)
    # Week started at 10,000 (9,840 - (-160))
    assert books.stored.week_start_equity == _usd(10_000)
    # Day started at 9,895 (9,840 - (-55))
    assert books.stored.day_start_equity == _usd(9_895)


def test_startup_refuses_when_kill_switch_engaged() -> None:
    executor = FakeExecutor()
    runner = LiveRunner(
        account_id="acct-1",
        broker=FakeBroker("10000"),
        executor=executor,
        risk_books=FakeRiskBooks(),
        kill_switch=lambda: True,
        now=lambda: NOW,
        on_tick=lambda _: None,
    )
    assert runner.startup() == "kill_switch_engaged"
    assert executor.reconcile_calls == 0


def test_run_until_stopped_checks_kill_switch_and_stop_event() -> None:
    stop = threading.Event()
    ticks: list[datetime] = []

    def tick(when: datetime) -> None:
        ticks.append(when)
        if len(ticks) >= 2:
            stop.set()

    runner = LiveRunner(
        account_id="acct-1",
        broker=FakeBroker("10000"),
        executor=FakeExecutor(),
        risk_books=FakeRiskBooks(),
        kill_switch=lambda: False,
        now=lambda: NOW,
        on_tick=tick,
    )
    reason = runner.run_until_stopped(stop_event=stop, interval_seconds=0.0)
    assert reason == "stopped"
    assert len(ticks) == 2

    killed = [False]

    def kill_after_one(_: datetime) -> None:
        killed[0] = True

    runner2 = LiveRunner(
        account_id="acct-1",
        broker=FakeBroker("10000"),
        executor=FakeExecutor(),
        risk_books=FakeRiskBooks(),
        kill_switch=lambda: killed[0],
        now=lambda: NOW,
        on_tick=kill_after_one,
    )
    assert runner2.run_until_stopped(stop_event=threading.Event(), interval_seconds=0.0) == (
        "kill_switch_engaged"
    )


def test_run_until_stopped_checks_kill_switch_after_reconcile_and_emits_heartbeat() -> None:
    killed = [False]
    ticks: list[datetime] = []
    heartbeats: list[datetime] = []

    class KillDuringReconcileExecutor:
        def reconcile(self, account_id: str) -> tuple[OrderIntent, ...]:
            killed[0] = True
            return ()

    runner = LiveRunner(
        account_id="acct-1",
        broker=FakeBroker("10000"),
        executor=KillDuringReconcileExecutor(),
        risk_books=FakeRiskBooks(),
        kill_switch=lambda: killed[0],
        now=lambda: NOW,
        on_tick=ticks.append,
        on_heartbeat=heartbeats.append,
    )
    assert runner.run_until_stopped(stop_event=threading.Event(), interval_seconds=0.0) == (
        "kill_switch_engaged"
    )
    assert ticks == []
    assert heartbeats == []

    stop = threading.Event()

    def stop_now(_: datetime) -> None:
        stop.set()

    runner_hb = LiveRunner(
        account_id="acct-1",
        broker=FakeBroker("10000"),
        executor=FakeExecutor(),
        risk_books=FakeRiskBooks(),
        kill_switch=lambda: False,
        now=lambda: NOW,
        on_tick=stop_now,
        on_heartbeat=heartbeats.append,
    )
    assert runner_hb.run_until_stopped(stop_event=stop, interval_seconds=0.0) == "stopped"
    assert heartbeats == [NOW]
