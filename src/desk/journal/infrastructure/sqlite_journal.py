"""SQLite implementation of the Journal port.

Replaying an identical record is a no-op. A record that collides with a different one
(same key, different content; or two decisions claiming one order) raises JournalConflict.
"""

import sqlite3

from desk.journal.application.ports import JournalConflict
from desk.journal.domain.decision import Decision
from desk.trading.domain.fill import Fill


class SqliteJournal:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def record_decision(self, decision: Decision) -> bool:
        inserted = self._insert(
            "INSERT INTO decisions"
            " (id, time, strategy, symbol, side, outcome, order_client_id, payload)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING",
            (
                decision.id,
                decision.time.isoformat(),
                decision.signal.strategy,
                decision.signal.symbol,
                decision.signal.side.value,
                decision.outcome,
                decision.order_client_id,
                decision.model_dump_json(),
            ),
            what=f"decision {decision.id!r}",
        )
        if not inserted and self.get_decision(decision.id) != decision:
            raise JournalConflict(f"decision {decision.id!r} is already stored with other content")
        return inserted

    def get_decision(self, decision_id: str) -> Decision | None:
        row = self._conn.execute(
            "SELECT payload FROM decisions WHERE id = ?", (decision_id,)
        ).fetchone()
        return None if row is None else Decision.model_validate_json(row[0])

    def record_fill(self, fill: Fill) -> bool:
        inserted = self._insert(
            "INSERT INTO fills"
            " (account_id, id, position_id, client_id, symbol, side, units, price, time,"
            "  reason, currency, commission, realized_pnl, payload)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (account_id, id) DO NOTHING",
            (
                fill.account_id,
                fill.id,
                fill.position_id,
                fill.client_id,
                fill.symbol,
                fill.side.value,
                fill.units,
                str(fill.price),
                fill.time.isoformat(),
                fill.reason,
                fill.realized_pnl.currency,
                str(fill.commission.amount),
                str(fill.realized_pnl.amount),
                fill.model_dump_json(),
            ),
            what=f"fill {fill.account_id}/{fill.id}",
        )
        if not inserted:
            row = self._conn.execute(
                "SELECT payload FROM fills WHERE account_id = ? AND id = ?",
                (fill.account_id, fill.id),
            ).fetchone()
            if Fill.model_validate_json(row[0]) != fill:
                raise JournalConflict(
                    f"fill {fill.account_id}/{fill.id} is already stored with other content"
                )
        return inserted

    def fills_for(self, account_id: str) -> list[Fill]:
        rows = self._conn.execute(
            "SELECT payload FROM fills WHERE account_id = ? ORDER BY time, rowid", (account_id,)
        ).fetchall()
        return [Fill.model_validate_json(row[0]) for row in rows]

    def _insert(self, sql: str, params: tuple[object, ...], *, what: str) -> bool:
        try:
            cursor = self._conn.execute(sql, params)
        except sqlite3.IntegrityError as e:
            raise JournalConflict(f"{what} conflicts with a stored record: {e}") from e
        return cursor.rowcount == 1
