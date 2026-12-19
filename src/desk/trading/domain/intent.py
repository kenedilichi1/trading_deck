from datetime import datetime
from typing import Final, Literal, Self

from pydantic import Field

from desk.shared.domain.primitives import Price, Side
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

IntentStatus = Literal["pending", "filled", "rejected_by_broker", "unknown", "closed"]

_LEGAL: Final[dict[IntentStatus, frozenset[IntentStatus]]] = {
    "pending": frozenset({"filled", "rejected_by_broker", "unknown"}),
    "unknown": frozenset({"filled", "rejected_by_broker"}),
    "filled": frozenset({"closed"}),
    "rejected_by_broker": frozenset(),
    "closed": frozenset(),
}


class IllegalTransition(ValueError):
    pass


def is_legal_transition(old: IntentStatus, new: IntentStatus) -> bool:
    return new in _LEGAL[old]


def client_id_for(account_id: str, strategy: str, signal_time: datetime, side: Side) -> str:
    """The deterministic idempotency key: a replay or restart rebuilds the same id."""
    if signal_time.tzinfo is None:
        raise ValueError("signal_time must be timezone-aware")
    return f"{account_id}:{strategy}:{signal_time.isoformat()}:{side.value}"


class OrderIntent(Record):
    """What the desk decided to send, saved before sending so a crash can be reconciled."""

    client_id: str
    account_id: str
    decision_id: str | None
    symbol: str
    side: Side
    units: int = Field(gt=0)
    stop_price: Price
    take_profit_price: Price | None
    status: IntentStatus
    position_id: str | None
    reason: str
    created_at: UtcDatetime
    updated_at: UtcDatetime

    def moved_to(
        self,
        status: IntentStatus,
        *,
        at: datetime,
        position_id: str | None = None,
        reason: str = "",
    ) -> Self:
        if not is_legal_transition(self.status, status):
            raise IllegalTransition(f"{self.client_id}: {self.status} -> {status} is not allowed")
        return self.model_copy(
            update={
                "status": status,
                "updated_at": at,
                "position_id": position_id if position_id is not None else self.position_id,
                "reason": reason,
            }
        )
