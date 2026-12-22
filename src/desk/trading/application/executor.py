"""Order execution: save the intent, send it with its stop, verify the stop, reconcile.

Rules this module holds:
- the intent is saved as pending before anything is sent;
- an order that cannot be proven stopped is closed at once;
- a stop only ever tightens;
- an order whose outcome is unknown is reconciled by its client_id, never resent under a new one.
"""

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

from desk.trading.application.ports import (
    Broker,
    DuplicateOrder,
    EventRecorder,
    OrderIntentRepository,
    OrderRejected,
    OrderStatusUnknown,
)
from desk.trading.domain.fill import Fill
from desk.trading.domain.instruction import PositionInstruction
from desk.trading.domain.intent import IntentStatus, OrderIntent
from desk.trading.domain.order import OrderRequest
from desk.trading.domain.position import Position

StopRule = Callable[[Decimal], Decimal]
RiskLimitCheck = Callable[[Position], str | None]


class Executor:
    def __init__(
        self,
        *,
        broker: Broker,
        intents: OrderIntentRepository,
        events: EventRecorder,
        now: Callable[[], datetime],
        risk_limit_check: RiskLimitCheck | None = None,
        never_seen_grace_seconds: float = 0.0,
    ) -> None:
        self._broker = broker
        self._intents = intents
        self._events = events
        self._now = now
        self._risk_limit_check = risk_limit_check
        self._never_seen_grace_seconds = never_seen_grace_seconds

    # --- entries -----------------------------------------------------------

    def execute(self, intent: OrderIntent, stop_for: StopRule) -> OrderIntent:
        """Send an entry. Safe to call again with the same intent: it is never sent twice."""
        stored = self._intents.get(intent.client_id)
        if stored is not None:
            if stored.status in ("pending", "unknown"):
                return self._resolve(stored, stop_for)
            return stored
        if intent.status != "pending":
            raise ValueError("a new intent must be pending")
        self._intents.save(intent)
        request = OrderRequest(
            client_id=intent.client_id,
            symbol=intent.symbol,
            side=intent.side,
            units=intent.units,
            stop_price=intent.stop_price,
            take_profit_price=intent.take_profit_price,
        )
        try:
            position = self._broker.place_market_order(request)
        except OrderRejected as e:
            return self._move(intent, "rejected_by_broker", reason=str(e))
        except OrderStatusUnknown as e:
            return self._move(intent, "unknown", reason=str(e) or "status unknown")
        except DuplicateOrder:
            return self._resolve(intent, stop_for)
        return self._settle_fill(intent, position, stop_for)

    def reconcile(self, account_id: str) -> tuple[OrderIntent, ...]:
        """Resolve every unsettled intent against the broker. Returns the ones that changed."""
        changed: list[OrderIntent] = []
        for intent in self._intents.open_intents(account_id):
            if intent.status == "filled":
                resolved = self._reconcile_filled(intent)
            else:
                resolved = self._resolve(intent, None)
            if resolved != intent:
                changed.append(resolved)
        return tuple(changed)

    # --- open positions ----------------------------------------------------

    def manage(self, position: Position, instruction: PositionInstruction) -> Fill | None:
        """Carry out an instruction. Returns the closing fill, or None if it stayed open."""
        if instruction.close:
            assert instruction.close_reason is not None
            return self._close(position, instruction.close_reason)
        quote = self._broker.quote(position.symbol)
        exit_price = quote.bid if position.side.sign > 0 else quote.ask
        sign = position.side.sign
        stop = instruction.stop
        if stop is not None and sign * (stop - position.stop_price) > 0:
            if sign * (exit_price - stop) <= 0:
                return self._close(position, "stop_through_market")
            self._tighten(position, stop)
        target = instruction.target
        if target is not None:
            if sign * (exit_price - target) >= 0:
                return self._close(position, "target_through_market")
            if target != position.take_profit_price:
                self._set_target(position, target)
        return None

    # --- internals ---------------------------------------------------------

    def _resolve(self, intent: OrderIntent, stop_for: StopRule | None) -> OrderIntent:
        """Settle a pending or unknown intent from what the broker says about its client_id."""
        status = self._broker.order_status(intent.client_id)
        if status == "never_seen":
            age = (self._now() - intent.created_at).total_seconds()
            if self._never_seen_grace_seconds > 0 and age < self._never_seen_grace_seconds:
                deferred = (
                    self._move(intent, "unknown", reason="never_seen_grace")
                    if intent.status == "pending"
                    else intent
                )
                self._events.record(
                    "reconciled_deferred",
                    intent.account_id,
                    self._now(),
                    f"{intent.client_id}: never_seen within grace ({age:.1f}s)",
                )
                return deferred
            resolved = self._move(intent, "rejected_by_broker", reason="never_seen")
        elif status == "open":
            position = self._broker.position_for_client(intent.client_id)
            if position is None:
                return intent  # the broker contradicts itself; try again at the next reconcile
            resolved = self._settle_fill(intent, position, stop_for)
        else:
            filled = self._move(intent, "filled", position_id=self._position_id_of(intent))
            resolved = self._move(filled, "closed", reason="closed_before_reconcile")
        self._events.record(
            "reconciled",
            intent.account_id,
            self._now(),
            f"{intent.client_id}: {intent.status} -> {resolved.status} ({resolved.reason})",
        )
        return resolved

    def _reconcile_filled(self, intent: OrderIntent) -> OrderIntent:
        position = self._broker.position_for_client(intent.client_id)
        if position is None:
            resolved = self._move(intent, "closed", reason="position_gone")
        elif not self._has_live_stop(position):
            resolved = self._close_unprotected(intent, position)
        elif self._risk_limit_check is not None and (breach := self._risk_limit_check(position)):
            resolved = self._close_risk_breach(intent, position, breach)
        else:
            return intent
        self._events.record(
            "reconciled",
            intent.account_id,
            self._now(),
            f"{intent.client_id}: filled -> closed ({resolved.reason})",
        )
        return resolved

    def _has_live_stop(self, position: Position) -> bool:
        """An open position's stop is finite, positive, and on the losing side of the current
        exit price (allowing breakeven and profit-locked stops). Without a live quote, falls
        back conservatively to the initial-stop check."""
        stop = _finite_positive_stop(position)
        if stop is None:
            return False
        try:
            quote = self._broker.quote(position.symbol)
        except OrderRejected:
            return _has_initial_stop(position)
        exit_price = quote.bid if position.side.sign > 0 else quote.ask
        return position.side.sign * (exit_price - stop) > 0

    def _settle_fill(
        self, intent: OrderIntent, position: Position, stop_for: StopRule | None
    ) -> OrderIntent:
        filled = (
            intent
            if intent.status == "filled"
            else self._move(intent, "filled", position_id=position.id)
        )
        # Verify what the broker holds, not what the order call claimed.
        held = self._broker.position_for_client(intent.client_id)
        if held is None:
            return filled  # already gone (stopped out); reconcile will close the intent
        if not _has_initial_stop(held):
            return self._close_unprotected(filled, held)
        if self._risk_limit_check is not None:
            breach = self._risk_limit_check(held)
            if breach is not None:
                return self._close_risk_breach(filled, held, breach)
        if stop_for is not None:
            self._tighten(held, stop_for(held.entry_price))
        return filled

    def _close_risk_breach(
        self, intent: OrderIntent, position: Position, detail: str
    ) -> OrderIntent:
        self._broker.close_position(position.id)
        self._events.record(
            "realised_risk_breached_closed",
            intent.account_id,
            self._now(),
            f"{position.id} ({intent.client_id}) closed: {detail}",
        )
        return self._move(intent, "closed", reason="realised_risk_breached_closed")

    def _close_unprotected(self, intent: OrderIntent, position: Position) -> OrderIntent:
        self._broker.close_position(position.id)
        self._events.record(
            "stop_missing_closed",
            intent.account_id,
            self._now(),
            f"{position.id} ({intent.client_id}) had no valid stop and was closed",
        )
        return self._move(intent, "closed", reason="stop_missing_closed")

    def _tighten(self, position: Position, wanted: Decimal) -> None:
        """Move the stop to `wanted` only if that is tighter. A refusal leaves the old stop."""
        if position.side.sign * (wanted - position.stop_price) <= 0:
            return
        account_id = self._account_id(position.client_id)
        try:
            self._broker.modify_stop(position.id, wanted)
        except OrderRejected as e:
            self._events.record(
                "stop_tighten_rejected", account_id, self._now(), f"{position.id}: {e}"
            )
            return
        self._events.record(
            "stop_tightened",
            account_id,
            self._now(),
            f"{position.id} {position.stop_price} -> {wanted}",
        )

    def _set_target(self, position: Position, target: Decimal) -> None:
        """Send a new take-profit. A refusal leaves the old one and is recorded."""
        account_id = self._account_id(position.client_id)
        try:
            self._broker.modify_take_profit(position.id, target)
        except OrderRejected as e:
            self._events.record("target_rejected", account_id, self._now(), f"{position.id}: {e}")
            return
        self._events.record(
            "target_set",
            account_id,
            self._now(),
            f"{position.id} {position.take_profit_price} -> {target}",
        )

    def _close(self, position: Position, reason: str) -> Fill:
        fill = self._broker.close_position(position.id)
        stored = self._intents.get(position.client_id)
        if stored is not None and stored.status == "filled":
            self._move(stored, "closed", reason=reason)
        return fill

    def _move(
        self,
        intent: OrderIntent,
        status: IntentStatus,
        *,
        position_id: str | None = None,
        reason: str = "",
    ) -> OrderIntent:
        moved = intent.moved_to(status, at=self._now(), position_id=position_id, reason=reason)
        self._intents.save(moved)
        return moved

    def _position_id_of(self, intent: OrderIntent) -> str | None:
        for fill in self._broker.fills_since(intent.created_at):
            if fill.client_id == intent.client_id:
                return fill.position_id
        return None

    def _account_id(self, client_id: str) -> str:
        stored = self._intents.get(client_id)
        return stored.account_id if stored is not None else self._broker.account().account_id


def _finite_positive_stop(position: Position) -> Decimal | None:
    stop: Decimal | None = getattr(position, "stop_price", None)
    if isinstance(stop, Decimal) and stop.is_finite() and stop > 0:
        return stop
    return None


def _has_initial_stop(position: Position) -> bool:
    """A finite, positive stop exists on the losing side of the entry price."""
    stop = _finite_positive_stop(position)
    return stop is not None and position.side.sign * (position.entry_price - stop) > 0
