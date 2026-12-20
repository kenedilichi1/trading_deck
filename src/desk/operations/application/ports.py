"""Ports of the operations context."""

from collections.abc import Mapping
from typing import Protocol

from desk.market_data.domain.quote import Quote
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
