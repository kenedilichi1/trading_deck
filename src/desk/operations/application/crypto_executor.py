"""Crypto order executor with risk gate, journaling, and post-fill stop verification.

Safety invariants:
- Risk manager (`evaluate_crypto_risk`) runs last before submission and has final say (Rule 3).
- Max-drawdown breach engages the crypto kill switch immediately (Rule 8).
- Every non-dry-run fill is immediately followed by post-fill stop-loss verification against
  the broker's live open positions (Rule 5). Any verification failure triggers
  `emergency_cancel_and_close_all()` and engages the crypto kill switch.
- Every decision (filled, dry_run, rejected, emergency_closed) is journaled (Rule 10).
"""

import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal, Protocol, Self

from pydantic import Field, model_validator

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.risk.domain.crypto_policy import (
    CryptoRiskBook,
    CryptoRiskPolicy,
    evaluate_crypto_risk,
)
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime
from desk.trading.application.crypto_ports import (
    CryptoBrokerPort,
    CryptoOpenPosition,
    CryptoOrderOutcomeUnknownError,
    CryptoOrderRequest,
    CryptoOrderResult,
    CryptoUnprotectedPositionError,
    EmergencyCloseReport,
)

CryptoDecisionOutcome = Literal["filled", "dry_run", "rejected", "emergency_closed"]
CryptoLaneMode = Literal["testnet", "spot_paper", "dry_run"]
_PCT_DIVISOR = Decimal(100)


def _default_utc_now() -> datetime:
    return datetime.now(tz=UTC)


def _net_qty(positions: tuple[CryptoOpenPosition, ...], symbol: str) -> Decimal:
    inst = CRYPTO_INSTRUMENTS[symbol]
    names = {symbol, f"{inst.base}{inst.quote}", f"{inst.base}_{inst.quote}"}
    return sum((p.side.sign * p.qty for p in positions if p.symbol in names), Decimal(0))


class CryptoSignal(Record):
    strategy: str = Field(min_length=1)
    symbol: str
    side: Side
    entry_price: Decimal = Field(gt=0, allow_inf_nan=False)
    stop_loss: Decimal = Field(gt=0, allow_inf_nan=False)
    take_profit: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    multiplier: Decimal = Field(
        default=Decimal(1),
        ge=Decimal(0),
        le=Decimal(1),
        allow_inf_nan=False,
    )
    bull_case: str = ""
    bear_case: str = ""
    # Journal-only: the target the desk planned (spot fee gate). Never sent to the broker.
    planned_target: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _validate_strategy(self) -> Self:
        if not self.strategy.strip():
            raise ValueError("strategy must not be empty or whitespace")
        return self


class CryptoDecisionEntry(Record):
    time: UtcDatetime
    strategy: str
    symbol: str
    side: Side
    client_order_id: str
    outcome: CryptoDecisionOutcome
    qty: Decimal
    entry_price: Decimal
    stop_loss: Decimal
    bull_case: str
    bear_case: str
    reasons: tuple[str, ...]
    kill_switch_triggered: bool = False
    # The proposed target when one was planned (journal-only; the shadow ledger scores with it).
    take_profit: Decimal | None = None
    # The lane that wrote the row (None on rows from before this was recorded).
    execution_mode: CryptoLaneMode | None = None


class CryptoDecisionJournal(Protocol):
    def record(self, entry: CryptoDecisionEntry) -> None: ...


class CryptoExecutionOutcome(Record):
    outcome: CryptoDecisionOutcome
    client_order_id: str
    qty: Decimal
    reasons: tuple[str, ...]
    order_result: CryptoOrderResult | None = None
    emergency_report: EmergencyCloseReport | None = None
    kill_switch_triggered: bool = False
    # Set when engaging the kill switch raised (the close was still attempted). The caller must
    # alert the owner and halt at once: the switch is NOT engaged.
    kill_engage_error: str | None = None


class CryptoExecutor:
    """Executes crypto signals through risk policy, broker, stop check, and journal."""

    def __init__(
        self,
        *,
        policy: CryptoRiskPolicy,
        broker: CryptoBrokerPort,
        crypto_kill_check: Callable[[], bool],
        global_kill_check: Callable[[], bool],
        engage_crypto_kill: Callable[[str, datetime], None],
        journal: CryptoDecisionJournal,
        clock: Callable[[], datetime] = _default_utc_now,
        stop_tolerance_pct: Decimal = Decimal("0.5"),
        strategy_open_risk_usdt: Decimal | None = None,
        sleep: Callable[[float], None] = time.sleep,
        unknown_recheck_attempts: int = 3,
        unknown_recheck_interval_seconds: float = 2.0,
    ) -> None:
        if unknown_recheck_attempts < 1:
            raise ValueError("unknown_recheck_attempts must be >= 1")
        self._sleep = sleep
        self._recheck_attempts = unknown_recheck_attempts
        self._recheck_interval = unknown_recheck_interval_seconds
        if not stop_tolerance_pct.is_finite() or stop_tolerance_pct < Decimal(0):
            raise ValueError(
                f"stop_tolerance_pct must be finite and >= 0, got {stop_tolerance_pct}"
            )
        self._policy = policy
        self._broker = broker
        self._crypto_kill_check = crypto_kill_check
        self._global_kill_check = global_kill_check
        self._engage_crypto_kill = engage_crypto_kill
        self._journal = journal
        self._clock = clock
        self._stop_tolerance_pct = stop_tolerance_pct
        # Combined open risk of the proposing strategy, for the optional per-strategy sleeve.
        self._strategy_open_risk_usdt = strategy_open_risk_usdt

    def _record_decision(
        self,
        *,
        now: datetime,
        signal: CryptoSignal,
        client_order_id: str,
        outcome: CryptoDecisionOutcome,
        qty: Decimal,
        reasons: tuple[str, ...],
        kill_switch_triggered: bool = False,
    ) -> None:
        self._journal.record(
            CryptoDecisionEntry(
                time=now,
                strategy=signal.strategy,
                symbol=signal.symbol,
                side=signal.side,
                client_order_id=client_order_id,
                outcome=outcome,
                qty=qty,
                entry_price=signal.entry_price,
                stop_loss=signal.stop_loss,
                bull_case=signal.bull_case,
                bear_case=signal.bear_case,
                reasons=reasons,
                kill_switch_triggered=kill_switch_triggered,
                take_profit=signal.take_profit or signal.planned_target,
            )
        )

    def _verify_post_fill_stop(self, signal: CryptoSignal) -> str | None:
        """Return None if stop-loss is verified on the open position, else a failure reason."""
        try:
            positions = self._broker.open_positions()
        except Exception as exc:
            return f"open_positions query failed: {exc}"

        inst = CRYPTO_INSTRUMENTS[signal.symbol]
        acceptable_symbols = {
            signal.symbol,
            f"{inst.base}{inst.quote}",
            f"{inst.base}_{inst.quote}",
        }

        matched: CryptoOpenPosition | None = None
        for pos in positions:
            if pos.symbol in acceptable_symbols and pos.side == signal.side:
                matched = pos
                break

        if matched is None:
            return f"open position not found for {signal.symbol} ({signal.side.value})"

        if matched.stop_loss is None:
            return f"open position for {signal.symbol} has no stop_loss"

        if signal.side.sign * (matched.avg_price - matched.stop_loss) <= 0:
            return (
                f"stop_loss {matched.stop_loss} is not on the loss side of "
                f"avg_price {matched.avg_price} for {signal.side.value}"
            )

        tol = self._stop_tolerance_pct / _PCT_DIVISOR
        if signal.side is Side.BUY:
            min_allowed = signal.stop_loss * (Decimal(1) - tol)
            if matched.stop_loss < min_allowed:
                return (
                    f"long stop_loss {matched.stop_loss} is wider than "
                    f"allowed minimum {min_allowed} (requested {signal.stop_loss})"
                )
        else:
            max_allowed = signal.stop_loss * (Decimal(1) + tol)
            if matched.stop_loss > max_allowed:
                return (
                    f"short stop_loss {matched.stop_loss} is wider than "
                    f"allowed maximum {max_allowed} (requested {signal.stop_loss})"
                )

        return None

    def _emergency_close(
        self,
        *,
        now: datetime,
        signal: CryptoSignal,
        client_order_id: str,
        qty: Decimal,
        full_reason: str,
        order_result: CryptoOrderResult | None,
    ) -> CryptoExecutionOutcome:
        # The close is always attempted, even when writing the kill flag fails; the failure is
        # reported on the outcome (and journaled) so the caller alerts and halts at once.
        flag_error = self._try_engage(full_reason, now)
        try:
            report = self._broker.emergency_cancel_and_close_all()
        except Exception as emg_exc:
            report = EmergencyCloseReport(
                cancelled_orders=False,
                closed_positions=(),
                errors=(f"emergency_cancel_and_close_all raised: {emg_exc}",),
            )
        if flag_error is not None:
            report = report.model_copy(
                update={
                    "errors": (
                        *report.errors,
                        f"kill flag write failed ({flag_error}): the crypto kill switch is "
                        "NOT engaged",
                    )
                }
            )
        emg_reasons: tuple[str, ...] = (full_reason, *report.errors)
        self._record_decision(
            now=now,
            signal=signal,
            client_order_id=client_order_id,
            outcome="emergency_closed",
            qty=qty,
            reasons=emg_reasons,
            kill_switch_triggered=True,
        )
        result = CryptoExecutionOutcome(
            outcome="emergency_closed",
            client_order_id=client_order_id,
            qty=qty,
            reasons=emg_reasons,
            order_result=order_result,
            emergency_report=report,
            kill_switch_triggered=True,
            kill_engage_error=flag_error,
        )
        return result

    def _try_engage(self, reason: str, now: datetime) -> str | None:
        """Engage the crypto kill switch; the error text when that raised (never propagates)."""
        try:
            self._engage_crypto_kill(reason, now)
        except Exception as exc:
            return f"{type(exc).__name__}: {exc}"
        return None

    def _net_position_qty(self, signal: CryptoSignal) -> Decimal | None:
        """Signed open quantity on the signal's symbol, or None when it cannot be read."""
        try:
            positions = self._broker.open_positions()
        except Exception:
            return None
        return _net_qty(positions, signal.symbol)

    def _resolve_unknown_entry(
        self,
        *,
        now: datetime,
        signal: CryptoSignal,
        client_order_id: str,
        qty: Decimal,
        before: Decimal | None,
        cause: Exception,
    ) -> CryptoExecutionOutcome:
        """An entry order's fate is unknown: check the exchange, and fail closed unless it is
        confirmed that nothing filled."""
        prefix = f"entry_outcome_unknown: {cause}"
        checks = self._recheck_attempts
        for attempt in range(checks):
            try:
                after = _net_qty(self._broker.open_positions(), signal.symbol)
            except Exception as exc:
                return self._emergency_close(
                    now=now,
                    signal=signal,
                    client_order_id=client_order_id,
                    qty=qty,
                    full_reason=f"{prefix}; position query failed: {exc}",
                    order_result=None,
                )
            changed = after != Decimal(0) if before is None else after != before
            if changed:
                return self._emergency_close(
                    now=now,
                    signal=signal,
                    client_order_id=client_order_id,
                    qty=qty,
                    full_reason=(
                        f"{prefix}; a position appeared or changed (possible unprotected fill)"
                    ),
                    order_result=None,
                )
            if attempt < checks - 1:
                self._sleep(self._recheck_interval)
        # Positions can lag an accepted order, so this is "not seen", never "proven".
        reasons = (f"{prefix}; no fill seen after {checks} position checks",)
        self._record_decision(
            now=now,
            signal=signal,
            client_order_id=client_order_id,
            outcome="rejected",
            qty=Decimal(0),
            reasons=reasons,
        )
        return CryptoExecutionOutcome(
            outcome="rejected",
            client_order_id=client_order_id,
            qty=Decimal(0),
            reasons=reasons,
        )

    def execute(
        self,
        signal: CryptoSignal,
        book: CryptoRiskBook,
        *,
        client_order_id: str,
        slippage_bps: Decimal = Decimal("5"),
        entry_fee_rate: Decimal = Decimal("0.00055"),
        exit_fee_rate: Decimal = Decimal("0.00055"),
    ) -> CryptoExecutionOutcome:
        now = self._clock()

        verdict = evaluate_crypto_risk(
            self._policy,
            book,
            symbol=signal.symbol,
            side=signal.side,
            entry=signal.entry_price,
            stop=signal.stop_loss,
            multiplier=signal.multiplier,
            crypto_killed=self._crypto_kill_check(),
            global_killed=self._global_kill_check(),
            slippage_bps=slippage_bps,
            entry_fee_rate=entry_fee_rate,
            exit_fee_rate=exit_fee_rate,
            strategy_open_risk_usdt=self._strategy_open_risk_usdt,
        )

        dd_kill_error: str | None = None
        if verdict.triggers_kill_switch:
            dd_kill_error = self._try_engage("crypto max drawdown breached", now)

        if not verdict.approved:
            self._record_decision(
                now=now,
                signal=signal,
                client_order_id=client_order_id,
                outcome="rejected",
                qty=Decimal(0),
                reasons=verdict.reasons,
                kill_switch_triggered=verdict.triggers_kill_switch,
            )
            return CryptoExecutionOutcome(
                outcome="rejected",
                client_order_id=client_order_id,
                qty=Decimal(0),
                reasons=verdict.reasons,
                kill_switch_triggered=verdict.triggers_kill_switch,
                kill_engage_error=dd_kill_error,
            )

        before = self._net_position_qty(signal)
        try:
            req = CryptoOrderRequest(
                client_order_id=client_order_id,
                symbol=signal.symbol,
                side=signal.side,
                qty=verdict.qty,
                entry_price_hint=signal.entry_price,
                stop_loss=signal.stop_loss,
                take_profit=signal.take_profit,
            )
            order_result = self._broker.place_market_order(req)
        except CryptoUnprotectedPositionError as exc:
            return self._emergency_close(
                now=now,
                signal=signal,
                client_order_id=client_order_id,
                qty=verdict.qty,
                full_reason=f"unprotected position after stop-loss/rollback failure: {exc}",
                order_result=None,
            )
        except CryptoOrderOutcomeUnknownError as exc:
            return self._resolve_unknown_entry(
                now=now,
                signal=signal,
                client_order_id=client_order_id,
                qty=verdict.qty,
                before=before,
                cause=exc,
            )
        except Exception as exc:
            reasons = (f"order submission failed: {exc}",)
            self._record_decision(
                now=now,
                signal=signal,
                client_order_id=client_order_id,
                outcome="rejected",
                qty=Decimal(0),
                reasons=reasons,
            )
            return CryptoExecutionOutcome(
                outcome="rejected",
                client_order_id=client_order_id,
                qty=Decimal(0),
                reasons=reasons,
            )

        if order_result.dry_run:
            self._record_decision(
                now=now,
                signal=signal,
                client_order_id=client_order_id,
                outcome="dry_run",
                qty=order_result.qty,
                reasons=(),
            )
            return CryptoExecutionOutcome(
                outcome="dry_run",
                client_order_id=client_order_id,
                qty=order_result.qty,
                reasons=(),
                order_result=order_result,
            )

        failure_reason = self._verify_post_fill_stop(signal)
        if failure_reason is not None:
            return self._emergency_close(
                now=now,
                signal=signal,
                client_order_id=client_order_id,
                qty=order_result.qty,
                full_reason=f"post-fill stop verification failed: {failure_reason}",
                order_result=order_result,
            )

        self._record_decision(
            now=now,
            signal=signal,
            client_order_id=client_order_id,
            outcome="filled",
            qty=order_result.qty,
            reasons=(),
        )
        return CryptoExecutionOutcome(
            outcome="filled",
            client_order_id=client_order_id,
            qty=order_result.qty,
            reasons=(),
            order_result=order_result,
        )
