"""SQLite implementation of the LoopStateRepository port (table loop_states, migration 0003)."""

import sqlite3

from desk.operations.domain.loop_state import LoopState


class SqliteLoopStates:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def load(self, account_id: str, strategy: str, symbol: str) -> LoopState | None:
        row = self._conn.execute(
            "SELECT payload FROM loop_states WHERE account_id = ? AND strategy = ? AND symbol = ?",
            (account_id, strategy, symbol),
        ).fetchone()
        return None if row is None else LoopState.model_validate_json(row[0])

    def save(self, state: LoopState) -> None:
        """Insert or replace the loop's state. Saving the same state again is a no-op."""
        self._conn.execute(
            "INSERT INTO loop_states (account_id, strategy, symbol, payload, updated_at)"
            " VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT (account_id, strategy, symbol) DO UPDATE"
            " SET payload = excluded.payload, updated_at = excluded.updated_at",
            (
                state.account_id,
                state.strategy,
                state.symbol,
                state.model_dump_json(),
                state.updated_at.isoformat(),
            ),
        )
