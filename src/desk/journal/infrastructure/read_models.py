"""Read models of the journal for the dashboard: decisions (list and detail) and round trips.

Plain SQL over a connection, returning pydantic models. Money and prices are strings.
"""

import sqlite3
from datetime import datetime
from decimal import Decimal
from typing import Final, Literal, NamedTuple

from desk.assessment.domain.assessment import Reason
from desk.journal.domain.decision import Decision, Outcome
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

MAX_PAGE: Final = 500


class ReasonView(Record):
    source: str
    score: float
    text: str


class DecisionRow(Record):
    id: str
    time: UtcDatetime
    strategy: str
    symbol: str
    side: Literal["buy", "sell"]
    outcome: Outcome
    units: int  # the risk manager's size; 0 when not approved
    reasons: list[str]  # the risk verdict's reasons
    size_multiplier: str  # the desk head's multiplier in [0, 1]
    bull_case: list[ReasonView]
    bear_case: list[ReasonView]
    order_status: str | None  # the linked order's status, None when no order was placed


class SignalView(Record):
    timeframe: str
    strategy_version: int
    reference_price: str
    stop_price: str
    take_profit_price: str | None


class IntentView(Record):
    client_id: str
    status: str
    units: int
    stop_price: str
    take_profit_price: str | None
    position_id: str | None
    reason: str
    created_at: UtcDatetime
    updated_at: UtcDatetime


class FillView(Record):
    id: str
    position_id: str
    side: Literal["buy", "sell"]
    units: int
    price: str
    time: UtcDatetime
    reason: str
    commission: str
    realized_pnl: str
    currency: str


class DecisionDetail(DecisionRow):
    signal: SignalView
    vetoes: list[ReasonView]
    intent: IntentView | None
    fills: list[FillView]


class DecisionsPage(Record):
    items: list[DecisionRow]
    next_before: str | None  # pass as `before` for the next (older) page


class TradeView(Record):
    position_id: str
    decision_id: str  # the decision that opened it (the order's client id)
    symbol: str
    side: Literal["buy", "sell"]
    units: int
    entry_time: UtcDatetime
    entry_price: str
    stop_price: str | None  # the stop the order was sent with
    exit_time: UtcDatetime
    exit_price: str
    exit_reason: str
    commission: str  # both sides
    pnl: str  # after both commissions
    currency: str


class TradesView(Record):
    trades: list[TradeView]


class BadCursor(ValueError):
    pass


def list_decisions(
    conn: sqlite3.Connection,
    *,
    outcome: Outcome | None = None,
    strategy: str | None = None,
    since: datetime | None = None,
    before: str | None = None,
    limit: int = 50,
) -> DecisionsPage:
    """Decisions newest first. `before` is the `next_before` of the previous page."""
    where: list[str] = ["1 = 1"]
    args: list[str] = []
    if outcome is not None:
        where.append("d.outcome = ?")
        args.append(outcome)
    if strategy is not None:
        where.append("d.strategy = ?")
        args.append(strategy)
    if since is not None:
        where.append("d.time >= ?")
        args.append(since.isoformat())
    if before is not None:
        time, sep, decision_id = before.partition("|")
        if not sep or not time:
            raise BadCursor(f"{before!r} is not a page cursor")
        where.append("(d.time, d.id) < (?, ?)")
        args += [time, decision_id]
    rows = conn.execute(
        "SELECT d.id, d.time, d.payload, i.status FROM decisions d"
        " LEFT JOIN order_intents i ON i.client_id = d.order_client_id"
        f" WHERE {' AND '.join(where)} ORDER BY d.time DESC, d.id DESC LIMIT ?",
        (*args, limit + 1),
    ).fetchall()
    page = rows[:limit]
    items = [_row(Decision.model_validate_json(payload), status) for _, _, payload, status in page]
    more = len(rows) > limit
    cursor = f"{page[-1][1]}|{page[-1][0]}" if more else None
    return DecisionsPage(items=items, next_before=cursor)


def decision_detail(conn: sqlite3.Connection, decision_id: str) -> DecisionDetail | None:
    row = conn.execute(
        "SELECT d.payload, i.status FROM decisions d"
        " LEFT JOIN order_intents i ON i.client_id = d.order_client_id WHERE d.id = ?",
        (decision_id,),
    ).fetchone()
    if row is None:
        return None
    decision = Decision.model_validate_json(row[0])
    intent = None
    fills: list[FillView] = []
    if decision.order_client_id is not None:
        intent = _intent(conn, decision.order_client_id)
        fills = _fills(conn, decision.order_client_id)
    signal = decision.signal
    tp = signal.take_profit_price
    return DecisionDetail(
        **_row(decision, row[1]).model_dump(),
        signal=SignalView(
            timeframe=str(signal.timeframe),
            strategy_version=signal.strategy_version,
            reference_price=str(signal.reference_price),
            stop_price=str(signal.stop_price),
            take_profit_price=None if tp is None else str(tp),
        ),
        vetoes=[_reason(r) for r in decision.assessment.vetoes],
        intent=intent,
        fills=fills,
    )


class _FillRow(NamedTuple):
    position_id: str
    client_id: str
    symbol: str
    side: Literal["buy", "sell"]
    units: int
    price: str
    time: str
    reason: str
    commission: str
    realized_pnl: str
    currency: str
    stop_price: str | None  # of the order that made the fill
    order_reason: str | None  # why the desk closed it, for a "close" fill


def round_trips(conn: sqlite3.Connection, account_id: str) -> TradesView:
    """Pair each position's opening and closing fills. Positions still open are not trades."""
    rows = conn.execute(
        "SELECT f.position_id, f.client_id, f.symbol, f.side, f.units, f.price, f.time,"
        " f.reason, f.commission, f.realized_pnl, f.currency, i.stop_price, i.reason"
        " FROM fills f LEFT JOIN order_intents i"
        "   ON i.account_id = f.account_id AND i.client_id = f.client_id"
        " WHERE f.account_id = ? ORDER BY f.time, f.rowid",
        (account_id,),
    ).fetchall()
    opened: dict[str, _FillRow] = {}
    trades: list[TradeView] = []
    for raw in rows:
        fill = _FillRow(*raw)
        if fill.reason == "open":
            opened[fill.position_id] = fill
            continue
        entry = opened.pop(fill.position_id, None)
        if entry is not None:  # a closing fill without its opening fill is not a round trip
            trades.append(_trade(entry, fill))
    return TradesView(trades=trades)


def _trade(entry: _FillRow, exit_: _FillRow) -> TradeView:
    commission = Decimal(entry.commission) + Decimal(exit_.commission)
    why = exit_.order_reason if exit_.reason == "close" and exit_.order_reason else exit_.reason
    return TradeView(
        position_id=entry.position_id,
        decision_id=entry.client_id,
        symbol=entry.symbol,
        side=entry.side,
        units=exit_.units,
        entry_time=datetime.fromisoformat(entry.time),
        entry_price=entry.price,
        stop_price=entry.stop_price,
        exit_time=datetime.fromisoformat(exit_.time),
        exit_price=exit_.price,
        exit_reason=why,
        commission=str(commission),
        pnl=str(Decimal(exit_.realized_pnl) - commission),
        currency=exit_.currency,
    )


def _reason(reason: Reason) -> ReasonView:
    return ReasonView(source=reason.source, score=reason.score, text=reason.text)


def _row(decision: Decision, order_status: str | None) -> DecisionRow:
    return DecisionRow(
        id=decision.id,
        time=decision.time,
        strategy=decision.signal.strategy,
        symbol=decision.signal.symbol,
        side=decision.signal.side.value,
        outcome=decision.outcome,
        units=decision.risk.units,
        reasons=list(decision.risk.reasons),
        size_multiplier=str(decision.assessment.size_multiplier),
        bull_case=[_reason(r) for r in decision.assessment.bull_case],
        bear_case=[_reason(r) for r in decision.assessment.bear_case],
        order_status=order_status,
    )


def _intent(conn: sqlite3.Connection, client_id: str) -> IntentView | None:
    row = conn.execute(
        "SELECT client_id, status, units, stop_price, take_profit_price, position_id, reason,"
        " created_at, updated_at FROM order_intents WHERE client_id = ?",
        (client_id,),
    ).fetchone()
    if row is None:
        return None
    return IntentView(
        client_id=row[0],
        status=row[1],
        units=row[2],
        stop_price=row[3],
        take_profit_price=row[4],
        position_id=row[5],
        reason=row[6],
        created_at=row[7],
        updated_at=row[8],
    )


def _fills(conn: sqlite3.Connection, client_id: str) -> list[FillView]:
    """The fills of the order, and the closing fills of the position it opened."""
    rows = conn.execute(
        "SELECT id, position_id, side, units, price, time, reason, commission, realized_pnl,"
        " currency FROM fills WHERE position_id IN"
        "   (SELECT position_id FROM fills WHERE client_id = ?)"
        " ORDER BY time, rowid",
        (client_id,),
    ).fetchall()
    return [
        FillView(
            id=r[0],
            position_id=r[1],
            side=r[2],
            units=r[3],
            price=r[4],
            time=r[5],
            reason=r[6],
            commission=r[7],
            realized_pnl=r[8],
            currency=r[9],
        )
        for r in rows
    ]
