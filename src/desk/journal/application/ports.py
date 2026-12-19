"""The Journal port: where decisions and fills are recorded. SQLite now; swappable later."""

from typing import Protocol

from desk.journal.domain.decision import Decision
from desk.trading.domain.fill import Fill


class JournalConflict(Exception):
    """A record collides with a different one already stored. Never silently dropped."""


class Journal(Protocol):
    def record_decision(self, decision: Decision) -> bool:
        """Store a decision. False if this exact decision is already stored (a replay)."""
        ...

    def get_decision(self, decision_id: str) -> Decision | None: ...

    def record_fill(self, fill: Fill) -> bool:
        """Store a fill. False if this exact fill is already stored (a replay)."""
        ...

    def fills_for(self, account_id: str) -> list[Fill]:
        """All fills of one account, oldest first."""
        ...
