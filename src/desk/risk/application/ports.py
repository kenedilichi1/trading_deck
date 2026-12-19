"""Ports the risk use cases need: the persisted risk book, the kill switch, and news state."""

from datetime import datetime
from typing import Protocol

from desk.risk.domain.book import RiskBook
from desk.risk.domain.manager import ShockLevel


class RiskBookRepository(Protocol):
    def load(self, account_id: str) -> RiskBook | None:
        """The account's stored book, or None if it has none yet."""
        ...

    def save(self, book: RiskBook) -> None:
        """Store the book, replacing the account's previous one."""
        ...


class KillSwitch(Protocol):
    """Engaging only. Clearing is the owner's job, outside every port (`desk kill --clear`)."""

    def is_engaged(self) -> bool:
        """True when engaged, and whenever the state can't be read (fails closed)."""
        ...

    def engage(self, reason: str, now: datetime) -> None:
        """Engage the switch; a no-op if it is already engaged."""
        ...


class MarketEvents(Protocol):
    def blackout(self, currency: str, now: datetime) -> bool:
        """True inside a news blackout window for the currency."""
        ...

    def shock(self, currency: str, now: datetime) -> ShockLevel: ...
