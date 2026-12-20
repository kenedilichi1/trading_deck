"""SQLite implementation of the EquityMarks port (table equity_marks, migration 0004)."""

import sqlite3
from decimal import Decimal

from desk.operations.domain.equity_mark import EquityMark
from desk.shared.domain.money import Money


class SqliteEquityMarks:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def record(self, mark: EquityMark) -> bool:
        """Store the mark. The first mark of an (account, time) stands; a repeat is a no-op."""
        cursor = self._conn.execute(
            "INSERT INTO equity_marks (account_id, time, balance, equity, currency)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT (account_id, time) DO NOTHING",
            (
                mark.account_id,
                mark.time.isoformat(),
                str(mark.balance.amount),
                str(mark.equity.amount),
                mark.equity.currency,
            ),
        )
        return cursor.rowcount == 1

    def for_account(self, account_id: str) -> list[EquityMark]:
        rows = self._conn.execute(
            "SELECT time, balance, equity, currency FROM equity_marks"
            " WHERE account_id = ? ORDER BY time",
            (account_id,),
        ).fetchall()
        return [
            EquityMark(
                account_id=account_id,
                time=time,
                balance=Money(amount=Decimal(balance), currency=currency),
                equity=Money(amount=Decimal(equity), currency=currency),
            )
            for time, balance, equity, currency in rows
        ]
