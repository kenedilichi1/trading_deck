"""SQLite adapters for order intents and account-scoped events.

Saving an identical intent is a no-op. Saving a changed one is allowed only as a legal
status transition of the same order; a stale write (an older status) or a change to the
order's own fields raises IllegalTransition, so a replay cannot rewind or rewrite history.
"""

import sqlite3
from datetime import datetime

from desk.trading.domain.intent import IllegalTransition, OrderIntent, is_legal_transition

_SETTLING = ("pending", "unknown", "filled")
_MUTABLE = {"status", "position_id", "reason", "updated_at"}


class SqliteIntentRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def save(self, intent: OrderIntent) -> bool:
        stored = self.get(intent.client_id)
        if stored is None:
            self._conn.execute(
                "INSERT INTO order_intents (client_id, account_id, decision_id, symbol, side,"
                " units, stop_price, take_profit_price, status, position_id, reason,"
                " created_at, updated_at, payload)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                self._params(intent),
            )
            return True
        if stored == intent:
            return False
        if stored.model_dump(exclude=_MUTABLE) != intent.model_dump(exclude=_MUTABLE):
            raise IllegalTransition(f"{intent.client_id}: the order's own fields cannot change")
        if not is_legal_transition(stored.status, intent.status):
            raise IllegalTransition(
                f"{intent.client_id}: {stored.status} -> {intent.status} is not allowed"
            )
        self._conn.execute(
            "UPDATE order_intents SET status = ?, position_id = ?, reason = ?,"
            " updated_at = ?, payload = ? WHERE client_id = ?",
            (
                intent.status,
                intent.position_id,
                intent.reason,
                intent.updated_at.isoformat(),
                intent.model_dump_json(),
                intent.client_id,
            ),
        )
        return True

    def get(self, client_id: str) -> OrderIntent | None:
        row = self._conn.execute(
            "SELECT payload FROM order_intents WHERE client_id = ?", (client_id,)
        ).fetchone()
        return None if row is None else OrderIntent.model_validate_json(row[0])

    def open_intents(self, account_id: str) -> tuple[OrderIntent, ...]:
        marks = ", ".join("?" for _ in _SETTLING)
        rows = self._conn.execute(
            f"SELECT payload FROM order_intents WHERE account_id = ? AND status IN ({marks})"
            " ORDER BY created_at, rowid",
            (account_id, *_SETTLING),
        ).fetchall()
        return tuple(OrderIntent.model_validate_json(r[0]) for r in rows)

    @staticmethod
    def _params(i: OrderIntent) -> tuple[object, ...]:
        return (
            i.client_id,
            i.account_id,
            i.decision_id,
            i.symbol,
            i.side.value,
            i.units,
            str(i.stop_price),
            None if i.take_profit_price is None else str(i.take_profit_price),
            i.status,
            i.position_id,
            i.reason,
            i.created_at.isoformat(),
            i.updated_at.isoformat(),
            i.model_dump_json(),
        )


class SqliteEventRecorder:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def record(self, kind: str, account_id: str, time: datetime, detail: str) -> None:
        if time.tzinfo is None:
            raise ValueError("event time must be timezone-aware")
        self._conn.execute(
            "INSERT INTO events (time, kind, detail, account_id) VALUES (?, ?, ?, ?)",
            (time.isoformat(), kind, detail, account_id),
        )

    def counts(self, account_id: str) -> dict[str, int]:
        """How many events of each kind the account has."""
        rows = self._conn.execute(
            "SELECT kind, COUNT(*) FROM events WHERE account_id = ? GROUP BY kind ORDER BY kind",
            (account_id,),
        ).fetchall()
        return {kind: count for kind, count in rows}
