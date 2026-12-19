"""Builders for valid records, so each test states only what it cares about."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from desk.assessment.domain.assessment import Assessment, Reason
from desk.journal.domain.decision import Decision
from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.quote import Quote
from desk.risk.domain.verdict import RiskVerdict
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.strategies.domain.signal import Signal
from desk.trading.domain.intent import OrderIntent

T0 = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


def usd(amount: str | int) -> Money:
    return Money(amount=Decimal(amount), currency="USD")


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def quote(bid: str, ask: str, *, symbol: str = "EURUSD", minutes: int = 0) -> Quote:
    return Quote(symbol=symbol, time=at(minutes), bid=Decimal(bid), ask=Decimal(ask))


def signal(**overrides: Any) -> Signal:
    fields: dict[str, Any] = {
        "id": "sig-1",
        "strategy": "ema_crossover",
        "strategy_version": 1,
        "symbol": "EURUSD",
        "timeframe": Timeframe.H4,
        "side": Side.BUY,
        "time": T0,
        "reference_price": Decimal("1.10000"),
        "stop_price": Decimal("1.09500"),
        "take_profit_price": Decimal("1.11000"),
    }
    return Signal(**(fields | overrides))


def decision(*, approved: bool = True, decision_id: str = "dec-1") -> Decision:
    return Decision(
        id=decision_id,
        time=T0,
        signal=signal(),
        assessment=Assessment(
            size_multiplier=Decimal(1),
            bull_case=(Reason(source="confluence.trend", score=0.6, text="above 200 SMA"),),
            bear_case=(Reason(source="counter.news_due", score=-0.2, text="CPI in 6h"),),
        ),
        risk=RiskVerdict(approved=approved, units=10_000 if approved else 0),
        order_client_id="ord-1" if approved else None,
    )


def intent(**overrides: Any) -> OrderIntent:
    fields: dict[str, Any] = {
        "client_id": "acct:ema:2026-12-01T08:00:00+00:00:buy",
        "account_id": "acct",
        "decision_id": "dec-1",
        "symbol": "EURUSD",
        "side": Side.BUY,
        "units": 10_000,
        "stop_price": Decimal("1.09500"),
        "take_profit_price": Decimal("1.11000"),
        "status": "pending",
        "position_id": None,
        "reason": "",
        "created_at": T0,
        "updated_at": T0,
    }
    return OrderIntent(**(fields | overrides))
