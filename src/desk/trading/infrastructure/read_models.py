"""Read models over the trading tables for the dashboard: open positions and recent events.

Plain SQL over a connection, returning pydantic models; money and prices are strings.
"""

import sqlite3
from typing import Literal

from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime


class PositionView(Record):
    client_id: str
    symbol: str
    side: Literal["buy", "sell"]
    units: int
    entry_price: str
    stop_price: str  # the stop the order was sent with
    take_profit_price: str | None
    opened_at: UtcDatetime


class EventView(Record):
    seq: int
    time: UtcDatetime
    kind: str
    detail: str


def open_positions(conn: sqlite3.Connection, account_id: str) -> list[PositionView]:
    """Orders that filled and have not closed, with the price of their opening fill."""
    rows = conn.execute(
        "SELECT i.client_id, i.symbol, i.side, i.units, f.price, i.stop_price,"
        " i.take_profit_price, f.time"
        " FROM order_intents i JOIN fills f"
        "   ON f.account_id = i.account_id AND f.client_id = i.client_id AND f.reason = 'open'"
        " WHERE i.account_id = ? AND i.status = 'filled' ORDER BY f.time, f.rowid",
        (account_id,),
    ).fetchall()
    return [
        PositionView(
            client_id=cid,
            symbol=symbol,
            side=side,
            units=units,
            entry_price=price,
            stop_price=stop,
            take_profit_price=target,
            opened_at=opened,
        )
        for cid, symbol, side, units, price, stop, target, opened in rows
    ]


def recent_events(conn: sqlite3.Connection, account_id: str | None, limit: int) -> list[EventView]:
    """The newest events, newest first: the account's own, and the unscoped ones (the
    kill switch engaged by hand carries no account)."""
    rows = conn.execute(
        "SELECT seq, time, kind, detail FROM events"
        " WHERE account_id = ? OR account_id = '' ORDER BY time DESC, seq DESC LIMIT ?",
        (account_id or "", limit),
    ).fetchall()
    return [
        EventView(seq=seq, time=time, kind=kind, detail=detail) for seq, time, kind, detail in rows
    ]
