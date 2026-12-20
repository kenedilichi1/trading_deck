"""Cross-context read models for the dashboard: what a run is, the overview, the equity curve
and the system page. Plain SQL over one run's database, returning pydantic models.

Money is a string. Anything the database does not hold yet (a fresh desk database, a run
with no marks) is None or an empty list, never an error.
"""

import sqlite3
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Final, Literal

from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.market_data.infrastructure.read_models import FreshnessView, data_freshness
from desk.risk.domain.book import RiskBook
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.read_models import (
    KillSwitchState,
    PolicySummary,
    kill_switch_state,
    summarise_policy,
)
from desk.risk.infrastructure.sqlite_risk_books import SqliteRiskBooks
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime
from desk.shared.infrastructure.database import schema_version
from desk.trading.infrastructure.read_models import (
    EventView,
    PositionView,
    open_positions,
    recent_events,
)

RECENT_EVENTS: Final = 50
_ACCOUNT_TABLES: Final = (
    ("equity_marks", "time"),
    ("loop_states", "updated_at"),
    ("risk_books", "updated_at"),
    ("fills", "time"),
    ("order_intents", "created_at"),
)
_CENTS: Final = Decimal("0.01")


class RunInfo(Record):
    id: str
    label: str
    kind: Literal["desk", "replay"]
    account_id: str | None  # None until something has run on the database
    first_time: UtcDatetime | None
    last_time: UtcDatetime | None
    trades: int  # closed round trips


class LimitGauge(Record):
    """How much of one loss limit is used. All strings; None when not known."""

    pnl: str | None  # equity less the baseline (negative is a loss)
    baseline: str | None  # day-start, week-start or peak equity
    limit_pct: str | None  # None when the risk policy could not be loaded
    used_pct: str | None  # the loss as a share of the allowed loss, 0 when in profit


class Overview(Record):
    run: str
    account_mode: Literal["demo", "live", "unknown"]
    account_id: str | None
    currency: str | None
    balance: str | None
    equity: str | None
    unrealised_pnl: str | None
    day: LimitGauge
    week: LimitGauge
    drawdown: LimitGauge
    open_positions: list[PositionView]
    kill_switch: KillSwitchState
    last_bar_time: UtcDatetime | None


class EquityPoint(Record):
    time: UtcDatetime
    equity: str
    balance: str


class EquityCurve(Record):
    currency: str | None
    points: list[EquityPoint]


class SystemView(Record):
    policy: PolicySummary | None
    policy_error: str | None
    kill_switch: KillSwitchState
    events: list[EventView]
    freshness: list[FreshnessView]
    schema_version: int


def account_id_of(conn: sqlite3.Connection) -> str | None:
    """The account that most recently wrote to the database."""
    present = _tables(conn)
    parts = [
        f"SELECT account_id, {column} AS t FROM {table}"
        for table, column in _ACCOUNT_TABLES
        if table in present
    ]
    if not parts:
        return None
    row = conn.execute(f"{' UNION ALL '.join(parts)} ORDER BY t DESC LIMIT 1").fetchone()
    return None if row is None else str(row[0])


def run_span(conn: sqlite3.Connection, account_id: str | None) -> tuple[str | None, str | None]:
    """First and last bar close with an equity mark, falling back to the decisions."""
    if account_id is None:
        return None, None
    present = _tables(conn)
    if "equity_marks" in present:
        row = conn.execute(
            "SELECT MIN(time), MAX(time) FROM equity_marks WHERE account_id = ?", (account_id,)
        ).fetchone()
        if row[0] is not None:
            return str(row[0]), str(row[1])
    row = conn.execute("SELECT MIN(time), MAX(time) FROM decisions").fetchone()
    return (None, None) if row[0] is None else (str(row[0]), str(row[1]))


def closed_trade_count(conn: sqlite3.Connection, account_id: str | None) -> int:
    if account_id is None:
        return 0
    count: int = conn.execute(
        "SELECT COUNT(*) FROM fills WHERE account_id = ? AND reason != 'open'", (account_id,)
    ).fetchone()[0]
    return count


def equity_curve(conn: sqlite3.Connection, account_id: str | None) -> EquityCurve:
    if account_id is None or "equity_marks" not in _tables(conn):
        return EquityCurve(currency=None, points=[])
    rows = conn.execute(
        "SELECT time, equity, balance, currency FROM equity_marks"
        " WHERE account_id = ? ORDER BY time",
        (account_id,),
    ).fetchall()
    return EquityCurve(
        currency=rows[-1][3] if rows else None,
        points=[EquityPoint(time=t, equity=e, balance=b) for t, e, b, _ in rows],
    )


def overview(
    conn: sqlite3.Connection,
    *,
    run: str,
    account_id: str | None,
    policy: RiskPolicy | None,
    flag: Path,
) -> Overview:
    mode: Literal["demo", "live", "unknown"] = "unknown" if policy is None else policy.account_mode
    last = _last_mark(conn, account_id)
    book = None if account_id is None else SqliteRiskBooks(conn).load(account_id)
    equity = None if last is None else Decimal(last[2])
    limits = None if policy is None else policy.loss_limits
    return Overview(
        run=run,
        account_mode=mode,
        account_id=account_id,
        currency=None if last is None else last[3],
        balance=None if last is None else last[1],
        equity=None if last is None else last[2],
        unrealised_pnl=None if last is None else str(Decimal(last[2]) - Decimal(last[1])),
        day=_gauge(equity, _baseline(book, "day"), None if limits is None else limits.daily_pct),
        week=_gauge(equity, _baseline(book, "week"), None if limits is None else limits.weekly_pct),
        drawdown=_gauge(
            equity, _baseline(book, "peak"), None if limits is None else limits.max_drawdown_pct
        ),
        open_positions=[] if account_id is None else open_positions(conn, account_id),
        kill_switch=kill_switch_state(flag),
        last_bar_time=None if last is None else last[0],
    )


def system_view(
    conn: sqlite3.Connection,
    *,
    account_id: str | None,
    policy: RiskPolicy | None,
    policy_error: str | None,
    flag: Path,
    store: ParquetBarStore,
    symbols: list[str],
) -> SystemView:
    return SystemView(
        policy=None if policy is None else summarise_policy(policy),
        policy_error=policy_error,
        kill_switch=kill_switch_state(flag),
        events=recent_events(conn, account_id, RECENT_EVENTS),
        freshness=data_freshness(store, symbols),
        schema_version=schema_version(conn),
    )


def _tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {r[0] for r in rows}


def _last_mark(
    conn: sqlite3.Connection, account_id: str | None
) -> tuple[str, str, str, str] | None:
    """(time, balance, equity, currency) of the newest equity mark."""
    if account_id is None or "equity_marks" not in _tables(conn):
        return None
    row = conn.execute(
        "SELECT time, balance, equity, currency FROM equity_marks WHERE account_id = ?"
        " ORDER BY time DESC LIMIT 1",
        (account_id,),
    ).fetchone()
    return None if row is None else (row[0], row[1], row[2], row[3])


def _baseline(book: RiskBook | None, which: Literal["day", "week", "peak"]) -> Decimal | None:
    if book is None:
        return None
    match which:
        case "day":
            return book.day_start_equity.amount
        case "week":
            return book.week_start_equity.amount
        case "peak":
            return book.peak_equity.amount


def _gauge(
    equity: Decimal | None, baseline: Decimal | None, limit_pct: Decimal | None
) -> LimitGauge:
    limit = None if limit_pct is None else str(limit_pct)
    if equity is None or baseline is None:
        return LimitGauge(pnl=None, baseline=None, limit_pct=limit, used_pct=None)
    pnl = equity - baseline
    used = None
    if limit_pct is not None and baseline > 0:
        loss_pct = max(Decimal(0), -pnl) / baseline * 100
        used = str((loss_pct / limit_pct * 100).quantize(_CENTS, rounding=ROUND_HALF_EVEN))
    return LimitGauge(pnl=str(pnl), baseline=str(baseline), limit_pct=limit, used_pct=used)
