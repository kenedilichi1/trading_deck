"""Crypto live/testnet step runner (M9f).

Safety invariants:
- Rule 6: Refuses `live` account_mode on either policy or broker unless `allow_live=True`.
- Rule 8: Checks both crypto and global kill switches before acting; optionally flattens
  once per halt episode via `emergency_cancel_and_close_all()`.
- Rolls `CryptoRiskBook` at 00:00 UTC before evaluating signals.
- Stops executing remaining signals immediately if any signal triggers the kill switch.
"""

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from decimal import Decimal

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.operations.application.crypto_executor import (
    CryptoExecutionOutcome,
    CryptoExecutor,
    CryptoSignal,
)
from desk.risk.domain.crypto_policy import CryptoOpenPosition, CryptoRiskBook, CryptoRiskPolicy
from desk.risk.domain.crypto_sizing import crypto_stop_out_loss_per_unit
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime
from desk.trading.application.crypto_ports import CryptoBrokerPort, EmergencyCloseReport

_MAX_CLIENT_ORDER_ID_LEN = 36


def _default_utc_now() -> datetime:
    return datetime.now(tz=UTC)


def _make_client_order_id(run_prefix: str, now: datetime, index: int) -> str:
    ts = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    suffix = f"-{ts}-{index:02d}"
    max_prefix_len = _MAX_CLIENT_ORDER_ID_LEN - len(suffix)
    prefix = (run_prefix.strip() or "crypto")[:max_prefix_len]
    return f"{prefix}{suffix}"


class CryptoRunnerStepResult(Record):
    time: UtcDatetime
    halted: bool
    halt_reason: str | None
    outcomes: tuple[CryptoExecutionOutcome, ...]
    emergency_report: EmergencyCloseReport | None = None


class CryptoLiveRunner:
    """Runs one deterministic step of the crypto testnet/live execution loop."""

    def __init__(
        self,
        *,
        policy: CryptoRiskPolicy,
        executor: CryptoExecutor,
        broker: CryptoBrokerPort,
        crypto_kill_check: Callable[[], bool],
        global_kill_check: Callable[[], bool],
        allow_live: bool = False,
        emergency_close_on_kill: bool = True,
        on_heartbeat: Callable[[datetime, str], None] | None = None,
        clock: Callable[[], datetime] = _default_utc_now,
    ) -> None:
        if (policy.account_mode == "live" or broker.account_mode == "live") and not allow_live:
            raise ValueError("live mode requires explicit allow_live=True")
        self._policy = policy
        self._executor = executor
        self._broker = broker
        self._crypto_kill_check = crypto_kill_check
        self._global_kill_check = global_kill_check
        self._emergency_close_on_kill = emergency_close_on_kill
        self._on_heartbeat = on_heartbeat
        self._clock = clock
        self._flattened_while_halted = False

    def step(
        self,
        signals: Sequence[CryptoSignal],
        book: CryptoRiskBook,
        *,
        run_prefix: str = "crypto",
        id_time: datetime | None = None,
        client_order_ids: Sequence[str] | None = None,
    ) -> CryptoRunnerStepResult:
        if client_order_ids is not None and len(client_order_ids) != len(signals):
            raise ValueError(
                f"client_order_ids length ({len(client_order_ids)}) must match "
                f"signals length ({len(signals)})"
            )
        now = self._clock()
        crypto_killed = bool(self._crypto_kill_check())
        global_killed = bool(self._global_kill_check())
        killed = crypto_killed or global_killed

        if self._on_heartbeat is not None:
            self._on_heartbeat(now, "halted" if killed else "running")

        if killed:
            reasons: list[str] = []
            if global_killed:
                reasons.append("global_kill_switch")
            if crypto_killed:
                reasons.append("crypto_kill_switch")
            halt_reason = ", ".join(reasons)

            emergency_report: EmergencyCloseReport | None = None
            if self._emergency_close_on_kill and not self._flattened_while_halted:
                try:
                    emergency_report = self._broker.emergency_cancel_and_close_all()
                except Exception as exc:
                    emergency_report = EmergencyCloseReport(
                        cancelled_orders=False,
                        closed_positions=(),
                        errors=(f"emergency_cancel_and_close_all raised: {exc}",),
                    )
                self._flattened_while_halted = not emergency_report.errors

            return CryptoRunnerStepResult(
                time=now,
                halted=True,
                halt_reason=halt_reason,
                outcomes=(),
                emergency_report=emergency_report,
            )

        self._flattened_while_halted = False
        rolled_book = book.roll_utc(now, book.equity.amount)

        cid_time = id_time if id_time is not None else now
        outcomes: list[CryptoExecutionOutcome] = []
        for idx, signal in enumerate(signals):
            cid = (
                client_order_ids[idx]
                if client_order_ids is not None
                else _make_client_order_id(run_prefix, cid_time, idx)
            )
            outcome = self._executor.execute(signal, rolled_book, client_order_id=cid)
            outcomes.append(outcome)
            if outcome.kill_switch_triggered:
                if outcome.emergency_report is not None and not outcome.emergency_report.errors:
                    self._flattened_while_halted = True
                return CryptoRunnerStepResult(
                    time=now,
                    halted=True,
                    halt_reason="kill_switch_triggered",
                    outcomes=tuple(outcomes),
                    emergency_report=outcome.emergency_report,
                )
            if outcome.outcome in ("filled", "dry_run") and outcome.qty > 0:
                inst = CRYPTO_INSTRUMENTS[signal.symbol]
                per_unit = crypto_stop_out_loss_per_unit(
                    inst,
                    rolled_book.equity.currency,
                    side=signal.side,
                    entry=signal.entry_price,
                    stop=signal.stop_loss,
                    slippage_bps=Decimal("5"),
                    entry_fee_rate=Decimal("0.00055"),
                    exit_fee_rate=Decimal("0.00055"),
                )
                added = CryptoOpenPosition(
                    symbol=signal.symbol,
                    side=signal.side,
                    qty=outcome.qty,
                    risk_amount=outcome.qty * per_unit,
                )
                rolled_book = rolled_book.model_copy(
                    update={"open_positions": (*rolled_book.open_positions, added)}
                )

        return CryptoRunnerStepResult(
            time=now,
            halted=False,
            halt_reason=None,
            outcomes=tuple(outcomes),
            emergency_report=None,
        )
