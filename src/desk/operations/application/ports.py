"""Ports of the operations context."""

from collections.abc import Mapping
from typing import Protocol

from desk.market_data.domain.quote import Quote
from desk.operations.domain.equity_mark import EquityMark
from desk.operations.domain.loop_state import LoopState
from desk.trading.application.ports import Broker, EventRecorder
from desk.trading.domain.fill import Fill


class LoopStateRepository(Protocol):
    def load(self, account_id: str, strategy: str, symbol: str) -> LoopState | None:
        """The stored state of one loop, or None if it has none yet."""
        ...

    def save(self, state: LoopState) -> None:
        """Store the state, replacing the loop's previous one."""
        ...


class EquityMarks(Protocol):
    def record(self, mark: EquityMark) -> bool:
        """Store a mark. False if the account already has a mark at that time (a replay)."""
        ...

    def for_account(self, account_id: str) -> list[EquityMark]:
        """The account's marks, oldest first."""
        ...


class SimulatedBroker(Broker, Protocol):
    """A broker the replay drives with quotes (the paper broker)."""

    def on_quote(self, quote: Quote) -> tuple[Fill, ...]:
        """Advance the market; returns the stop-loss and take-profit fills it caused."""
        ...


class EventLog(EventRecorder, Protocol):
    """An event recorder that can also count what it recorded."""

    def counts(self, account_id: str) -> Mapping[str, int]:
        """How many events of each kind the account has."""
        ...


class Notifier(Protocol):
    """Tells the owner about a desk event in a few plain words. It never raises and never
    blocks: an alert that cannot be delivered is the notifier's problem, not the caller's."""

    def notify(self, message: str) -> None: ...

    def reset_repeat_guard(self) -> None:
        """Forget the last message, so the next alert goes out even if it repeats it."""
        ...
