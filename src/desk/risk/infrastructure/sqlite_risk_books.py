"""SQLite implementation of the RiskBookRepository port (table risk_books, migration 0002)."""

import sqlite3

from desk.risk.domain.book import RiskBook


class SqliteRiskBooks:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def load(self, account_id: str) -> RiskBook | None:
        row = self._conn.execute(
            "SELECT payload FROM risk_books WHERE account_id = ?", (account_id,)
        ).fetchone()
        return None if row is None else RiskBook.model_validate_json(row[0])

    def save(self, book: RiskBook) -> None:
        """Insert or replace the account's book. Saving the same book again is a no-op."""
        self._conn.execute(
            "INSERT INTO risk_books (account_id, updated_at, payload) VALUES (?, ?, ?)"
            " ON CONFLICT (account_id) DO UPDATE"
            " SET updated_at = excluded.updated_at, payload = excluded.payload",
            (book.account_id, book.last_update.isoformat(), book.model_dump_json()),
        )
