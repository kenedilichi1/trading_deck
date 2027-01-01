from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

import pytest
from pydantic import ValidationError

from desk.operations.application.crypto_executor import (
    CryptoDecisionEntry,
    CryptoExecutionOutcome,
    CryptoExecutor,
    CryptoSignal,
)
from desk.risk.domain.crypto_policy import (
    CryptoExposure,
    CryptoKillSwitch,
    CryptoLeverage,
    CryptoLossLimits,
    CryptoPerTrade,
    CryptoRiskBook,
    CryptoRiskPolicy,
)
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.trading.application.crypto_ports import (
    CryptoAccountMode,
    CryptoCategory,
    CryptoOpenPosition,
    CryptoOrderOutcomeUnknownError,
    CryptoOrderRequest,
    CryptoOrderResult,
    CryptoUnprotectedPositionError,
    EmergencyCloseReport,
)

FIXED_NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)


def _policy(*, account_mode: Literal["paper", "testnet", "live"] = "testnet") -> CryptoRiskPolicy:
    return CryptoRiskPolicy(
        account_mode=account_mode,
        allowed_pairs=("BTCUSDT", "ETHUSDT", "BTCUSDT_SPOT"),
        per_trade=CryptoPerTrade(
            risk_pct=Decimal("0.5"),
            max_risk_pct=Decimal("1.0"),
            min_stop_pct=Decimal("0.2"),
        ),
        leverage=CryptoLeverage(
            default_leverage=Decimal("1"),
            max_leverage=Decimal("2"),
        ),
        loss_limits=CryptoLossLimits(
            daily_loss_pct=Decimal("2.0"),
            weekly_loss_pct=Decimal("5.0"),
            max_drawdown_pct=Decimal("10.0"),
        ),
        exposure=CryptoExposure(
            max_open_positions=2,
            max_group_risk_pct=Decimal("2.0"),
            correlated_groups={"majors": ("BTCUSDT", "ETHUSDT", "BTCUSDT_SPOT")},
        ),
        kill_switch=CryptoKillSwitch(
            flag_file=Path("runtime/KILL_CRYPTO"),
            global_flag_file=Path("runtime/KILL"),
        ),
    )


def _book(
    *,
    equity: Decimal = Decimal("10000"),
    day_start: Decimal = Decimal("10000"),
    week_start: Decimal = Decimal("10000"),
    peak: Decimal = Decimal("10000"),
) -> CryptoRiskBook:
    return CryptoRiskBook(
        equity=Money(amount=equity, currency="USDT"),
        day_start_equity=day_start,
        week_start_equity=week_start,
        peak_equity=peak,
        utc_day=date(2026, 6, 1),
        utc_week_start=date(2026, 6, 1),
    )


def _signal(
    *,
    symbol: str = "BTCUSDT",
    side: Side = Side.BUY,
    entry_price: Decimal = Decimal("60000"),
    stop_loss: Decimal = Decimal("59000"),
    take_profit: Decimal | None = Decimal("62000"),
    multiplier: Decimal = Decimal("1"),
) -> CryptoSignal:
    return CryptoSignal(
        strategy="btc_breakout",
        symbol=symbol,
        side=side,
        entry_price=entry_price,
        stop_loss=stop_loss,
        take_profit=take_profit,
        multiplier=multiplier,
        bull_case="strong breakout",
        bear_case="resistance nearby",
    )


class FakeJournal:
    def __init__(self) -> None:
        self.entries: list[CryptoDecisionEntry] = []

    def record(self, entry: CryptoDecisionEntry) -> None:
        self.entries.append(entry)


class FakeCryptoBroker:
    def __init__(
        self,
        *,
        account_mode: CryptoAccountMode = "testnet",
        dry_run: bool = False,
        positions: tuple[CryptoOpenPosition, ...] = (),
        place_error: Exception | None = None,
        positions_error: Exception | None = None,
        emergency_error: Exception | None = None,
        positions_after_failed_place: tuple[CryptoOpenPosition, ...] | None = None,
        positions_error_after_place: Exception | None = None,
    ) -> None:
        self._positions_after_failed_place = positions_after_failed_place
        self._positions_error_after_place = positions_error_after_place
        self._account_mode = account_mode
        self._dry_run = dry_run
        self._positions = positions
        self._place_error = place_error
        self._positions_error = positions_error
        self._emergency_error = emergency_error
        self.placed_requests: list[CryptoOrderRequest] = []
        self.emergency_calls: int = 0
        self.position_calls: int = 0
        self.events: list[str] | None = None

    @property
    def account_mode(self) -> CryptoAccountMode:
        return self._account_mode

    def is_kill_switch_engaged(self) -> bool:
        return False

    def open_positions(self, category: CryptoCategory = "linear") -> tuple[CryptoOpenPosition, ...]:
        del category
        self.position_calls += 1
        if self.placed_requests:
            if self._positions_error_after_place is not None:
                raise self._positions_error_after_place
            if self._positions_after_failed_place is not None:
                return self._positions_after_failed_place
        if self._positions_error is not None:
            raise self._positions_error
        return self._positions

    def place_market_order(
        self,
        request: CryptoOrderRequest,
        *,
        category: CryptoCategory | None = None,
    ) -> CryptoOrderResult:
        del category
        self.placed_requests.append(request)
        if self._place_error is not None:
            raise self._place_error
        return CryptoOrderResult(
            order_id="ord-123",
            client_order_id=request.client_order_id,
            symbol=request.symbol,
            side=request.side,
            qty=request.qty,
            stop_loss=request.stop_loss,
            dry_run=self._dry_run,
        )

    def emergency_cancel_and_close_all(
        self,
        category: CryptoCategory = "linear",
    ) -> EmergencyCloseReport:
        del category
        self.emergency_calls += 1
        if self.events is not None:
            self.events.append("close")
        if self._emergency_error is not None:
            raise self._emergency_error
        return EmergencyCloseReport(
            cancelled_orders=True,
            closed_positions=("BTCUSDT",),
            errors=(),
        )


def test_crypto_signal_validation() -> None:
    with pytest.raises((ValueError, ValidationError)):
        CryptoSignal(
            strategy="   ",
            symbol="BTCUSDT",
            side=Side.BUY,
            entry_price=Decimal("60000"),
            stop_loss=Decimal("59000"),
        )
    with pytest.raises((ValueError, ValidationError)):
        CryptoSignal(
            strategy="s",
            symbol="BTCUSDT",
            side=Side.BUY,
            entry_price=Decimal("0"),
            stop_loss=Decimal("59000"),
        )
    with pytest.raises((ValueError, ValidationError)):
        CryptoSignal(
            strategy="s",
            symbol="BTCUSDT",
            side=Side.BUY,
            entry_price=Decimal("60000"),
            stop_loss=Decimal("59000"),
            multiplier=Decimal("1.5"),
        )


def test_executor_rejects_invalid_stop_tolerance() -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker()
    with pytest.raises(ValueError, match="stop_tolerance_pct"):
        CryptoExecutor(
            policy=_policy(),
            broker=broker,
            crypto_kill_check=lambda: False,
            global_kill_check=lambda: False,
            engage_crypto_kill=lambda _r, _t: None,
            journal=journal,
            clock=lambda: FIXED_NOW,
            stop_tolerance_pct=Decimal("-0.1"),
        )
    with pytest.raises(ValueError, match="stop_tolerance_pct"):
        CryptoExecutor(
            policy=_policy(),
            broker=broker,
            crypto_kill_check=lambda: False,
            global_kill_check=lambda: False,
            engage_crypto_kill=lambda _r, _t: None,
            journal=journal,
            clock=lambda: FIXED_NOW,
            stop_tolerance_pct=Decimal("NaN"),
        )


def test_risk_rejection_does_not_call_broker_and_journals() -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker()
    kills: list[tuple[str, datetime]] = []
    executor = CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: True,
        global_kill_check=lambda: False,
        engage_crypto_kill=lambda r, t: kills.append((r, t)),
        journal=journal,
        clock=lambda: FIXED_NOW,
    )

    outcome = executor.execute(_signal(), _book(), client_order_id="cid-1")
    assert isinstance(outcome, CryptoExecutionOutcome)
    assert outcome.outcome == "rejected"
    assert outcome.qty == Decimal(0)
    assert outcome.kill_switch_triggered is False
    assert "crypto_kill_switch" in outcome.reasons
    assert broker.placed_requests == []
    assert kills == []
    assert len(journal.entries) == 1
    assert journal.entries[0].outcome == "rejected"
    assert journal.entries[0].bull_case == "strong breakout"
    assert journal.entries[0].bear_case == "resistance nearby"


def test_max_drawdown_breach_engages_crypto_kill_switch() -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker()
    kills: list[tuple[str, datetime]] = []
    executor = CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=lambda r, t: kills.append((r, t)),
        journal=journal,
        clock=lambda: FIXED_NOW,
    )

    # 10% max drawdown breached: equity 8900 vs peak 10000
    outcome = executor.execute(
        _signal(),
        _book(equity=Decimal("8900"), peak=Decimal("10000")),
        client_order_id="cid-dd",
    )
    assert outcome.outcome == "rejected"
    assert outcome.kill_switch_triggered is True
    assert broker.placed_requests == []
    assert len(kills) == 1
    assert kills[0] == ("crypto max drawdown breached", FIXED_NOW)
    assert journal.entries[0].kill_switch_triggered is True


def test_broker_order_exception_journals_rejected() -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker(place_error=RuntimeError("exchange timeout"))
    executor = CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=lambda _r, _t: None,
        journal=journal,
        clock=lambda: FIXED_NOW,
    )

    outcome = executor.execute(_signal(), _book(), client_order_id="cid-err")
    assert outcome.outcome == "rejected"
    assert outcome.qty == Decimal(0)
    assert any("exchange timeout" in r for r in outcome.reasons)
    assert len(journal.entries) == 1
    assert journal.entries[0].outcome == "rejected"


def test_dry_run_fill_skips_post_fill_stop_verification() -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker(dry_run=True, positions=())
    kills: list[tuple[str, datetime]] = []
    executor = CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=lambda r, t: kills.append((r, t)),
        journal=journal,
        clock=lambda: FIXED_NOW,
    )

    outcome = executor.execute(_signal(), _book(), client_order_id="cid-dry")
    assert outcome.outcome == "dry_run"
    assert outcome.qty > 0
    assert outcome.order_result is not None
    assert outcome.order_result.dry_run is True
    assert broker.emergency_calls == 0
    assert kills == []
    assert len(journal.entries) == 1
    assert journal.entries[0].outcome == "dry_run"


def test_filled_long_with_valid_stop_passes_verification() -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker(
        positions=(
            CryptoOpenPosition(
                symbol="BTCUSDT",
                side=Side.BUY,
                qty=Decimal("0.045"),
                avg_price=Decimal("60010"),
                stop_loss=Decimal("58950"),  # within 0.5% tolerance of 59000
                unrealised_pnl=Decimal("0"),
            ),
        )
    )
    kills: list[tuple[str, datetime]] = []
    executor = CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=lambda r, t: kills.append((r, t)),
        journal=journal,
        clock=lambda: FIXED_NOW,
    )

    outcome = executor.execute(_signal(), _book(), client_order_id="cid-ok-long")
    assert outcome.outcome == "filled"
    assert outcome.qty > 0
    assert outcome.kill_switch_triggered is False
    assert broker.emergency_calls == 0
    assert kills == []
    assert journal.entries[0].outcome == "filled"


def test_filled_short_with_valid_stop_and_wire_symbol_match() -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker(
        positions=(
            CryptoOpenPosition(
                symbol="BTCUSDT",  # wire symbol for BTCUSDT_SPOT
                side=Side.SELL,
                qty=Decimal("0.045"),
                avg_price=Decimal("60000"),
                stop_loss=Decimal("61200"),  # within 0.5% of 61000 (61000 * 1.005 = 61305)
                unrealised_pnl=Decimal("0"),
            ),
        )
    )
    executor = CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=lambda _r, _t: None,
        journal=journal,
        clock=lambda: FIXED_NOW,
    )

    sig = _signal(
        symbol="BTCUSDT_SPOT",
        side=Side.SELL,
        entry_price=Decimal("60000"),
        stop_loss=Decimal("61000"),
        take_profit=Decimal("58000"),
    )
    outcome = executor.execute(sig, _book(), client_order_id="cid-ok-short")
    assert outcome.outcome == "filled"
    assert broker.emergency_calls == 0


@pytest.mark.parametrize(
    ("label", "sig", "positions", "positions_error"),
    [
        (
            "missing_position",
            _signal(),
            (),
            None,
        ),
        (
            "missing_stop_loss",
            _signal(),
            (
                CryptoOpenPosition(
                    symbol="BTCUSDT",
                    side=Side.BUY,
                    qty=Decimal("0.045"),
                    avg_price=Decimal("60000"),
                    stop_loss=None,
                    unrealised_pnl=Decimal("0"),
                ),
            ),
            None,
        ),
        (
            "long_stop_wrong_side_of_avg_price",
            _signal(),
            (
                CryptoOpenPosition(
                    symbol="BTCUSDT",
                    side=Side.BUY,
                    qty=Decimal("0.045"),
                    avg_price=Decimal("58900"),
                    stop_loss=Decimal("59000"),
                    unrealised_pnl=Decimal("0"),
                ),
            ),
            None,
        ),
        (
            "short_stop_wrong_side_of_avg_price",
            _signal(
                side=Side.SELL,
                entry_price=Decimal("60000"),
                stop_loss=Decimal("61000"),
                take_profit=Decimal("58000"),
            ),
            (
                CryptoOpenPosition(
                    symbol="BTCUSDT",
                    side=Side.SELL,
                    qty=Decimal("0.045"),
                    avg_price=Decimal("61100"),
                    stop_loss=Decimal("61000"),
                    unrealised_pnl=Decimal("0"),
                ),
            ),
            None,
        ),
        (
            "long_stop_wider_than_tolerance",
            _signal(),
            (
                CryptoOpenPosition(
                    symbol="BTCUSDT",
                    side=Side.BUY,
                    qty=Decimal("0.045"),
                    avg_price=Decimal("60000"),
                    stop_loss=Decimal("58500"),  # < 59000 * 0.995 = 58705
                    unrealised_pnl=Decimal("0"),
                ),
            ),
            None,
        ),
        (
            "short_stop_wider_than_tolerance",
            _signal(
                side=Side.SELL,
                entry_price=Decimal("60000"),
                stop_loss=Decimal("61000"),
                take_profit=Decimal("58000"),
            ),
            (
                CryptoOpenPosition(
                    symbol="BTCUSDT",
                    side=Side.SELL,
                    qty=Decimal("0.045"),
                    avg_price=Decimal("60000"),
                    stop_loss=Decimal("61500"),  # > 61000 * 1.005 = 61305
                    unrealised_pnl=Decimal("0"),
                ),
            ),
            None,
        ),
        (
            "open_positions_raises",
            _signal(),
            (),
            RuntimeError("network down"),
        ),
    ],
)
def test_post_fill_stop_verification_failure_triggers_emergency_close_and_kill(
    label: str,
    sig: CryptoSignal,
    positions: tuple[CryptoOpenPosition, ...],
    positions_error: Exception | None,
) -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker(positions=positions, positions_error=positions_error)
    kills: list[tuple[str, datetime]] = []
    executor = CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=lambda r, t: kills.append((r, t)),
        journal=journal,
        clock=lambda: FIXED_NOW,
    )

    outcome = executor.execute(sig, _book(), client_order_id=f"cid-{label[:20]}")
    assert outcome.outcome == "emergency_closed", label
    assert outcome.kill_switch_triggered is True
    assert outcome.emergency_report is not None
    assert outcome.emergency_report.cancelled_orders is True
    assert broker.emergency_calls == 1
    assert len(kills) == 1
    assert "post-fill stop verification failed" in kills[0][0]
    assert kills[0][1] == FIXED_NOW
    assert len(journal.entries) == 1
    assert journal.entries[0].outcome == "emergency_closed"
    assert journal.entries[0].kill_switch_triggered is True


@pytest.mark.parametrize(
    ("label", "sig", "actual_stop", "tolerance_pct"),
    [
        (
            "long_tighter_stop_passes",
            _signal(side=Side.BUY, entry_price=Decimal("60000"), stop_loss=Decimal("59000")),
            Decimal("59500"),
            Decimal("0.5"),
        ),
        (
            "short_tighter_stop_passes",
            _signal(
                side=Side.SELL,
                entry_price=Decimal("60000"),
                stop_loss=Decimal("61000"),
                take_profit=Decimal("58000"),
            ),
            Decimal("60500"),
            Decimal("0.5"),
        ),
        (
            "long_exact_tolerance_boundary_passes",
            _signal(side=Side.BUY, entry_price=Decimal("60000"), stop_loss=Decimal("59000")),
            Decimal("58705"),  # 59000 * (1 - 0.005)
            Decimal("0.5"),
        ),
        (
            "short_exact_tolerance_boundary_passes",
            _signal(
                side=Side.SELL,
                entry_price=Decimal("60000"),
                stop_loss=Decimal("61000"),
                take_profit=Decimal("58000"),
            ),
            Decimal("61305"),  # 61000 * (1 + 0.005)
            Decimal("0.5"),
        ),
        (
            "zero_tolerance_exact_stop_passes",
            _signal(side=Side.BUY, entry_price=Decimal("60000"), stop_loss=Decimal("59000")),
            Decimal("59000"),
            Decimal("0"),
        ),
    ],
)
def test_post_fill_stop_tighter_and_exact_boundary_passes(
    label: str,
    sig: CryptoSignal,
    actual_stop: Decimal,
    tolerance_pct: Decimal,
) -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker(
        positions=(
            CryptoOpenPosition(
                symbol="BTCUSDT",
                side=sig.side,
                qty=Decimal("0.045"),
                avg_price=Decimal("60000"),
                stop_loss=actual_stop,
                unrealised_pnl=Decimal("0"),
            ),
        )
    )
    kills: list[tuple[str, datetime]] = []
    executor = CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=lambda r, t: kills.append((r, t)),
        journal=journal,
        clock=lambda: FIXED_NOW,
        stop_tolerance_pct=tolerance_pct,
    )

    outcome = executor.execute(sig, _book(), client_order_id=f"cid-{label[:20]}")
    assert outcome.outcome == "filled", label
    assert broker.emergency_calls == 0
    assert kills == []


@pytest.mark.parametrize(
    ("label", "sig", "positions", "tolerance_pct"),
    [
        (
            "long_stop_equal_avg_price",
            _signal(side=Side.BUY, entry_price=Decimal("60000"), stop_loss=Decimal("59000")),
            (
                CryptoOpenPosition(
                    symbol="BTCUSDT",
                    side=Side.BUY,
                    qty=Decimal("0.045"),
                    avg_price=Decimal("59000"),
                    stop_loss=Decimal("59000"),
                    unrealised_pnl=Decimal("0"),
                ),
            ),
            Decimal("0.5"),
        ),
        (
            "short_stop_equal_avg_price",
            _signal(
                side=Side.SELL,
                entry_price=Decimal("60000"),
                stop_loss=Decimal("61000"),
                take_profit=Decimal("58000"),
            ),
            (
                CryptoOpenPosition(
                    symbol="BTCUSDT",
                    side=Side.SELL,
                    qty=Decimal("0.045"),
                    avg_price=Decimal("61000"),
                    stop_loss=Decimal("61000"),
                    unrealised_pnl=Decimal("0"),
                ),
            ),
            Decimal("0.5"),
        ),
        (
            "opposite_side_position_only",
            _signal(side=Side.BUY, entry_price=Decimal("60000"), stop_loss=Decimal("59000")),
            (
                CryptoOpenPosition(
                    symbol="BTCUSDT",
                    side=Side.SELL,
                    qty=Decimal("0.045"),
                    avg_price=Decimal("60000"),
                    stop_loss=Decimal("61000"),
                    unrealised_pnl=Decimal("0"),
                ),
            ),
            Decimal("0.5"),
        ),
        (
            "zero_tolerance_one_cent_wider_short",
            _signal(
                side=Side.SELL,
                entry_price=Decimal("60000"),
                stop_loss=Decimal("61000"),
                take_profit=Decimal("58000"),
            ),
            (
                CryptoOpenPosition(
                    symbol="BTCUSDT",
                    side=Side.SELL,
                    qty=Decimal("0.045"),
                    avg_price=Decimal("60000"),
                    stop_loss=Decimal("61000.01"),
                    unrealised_pnl=Decimal("0"),
                ),
            ),
            Decimal("0"),
        ),
    ],
)
def test_post_fill_stop_adversarial_boundaries_trigger_emergency_close_and_kill(
    label: str,
    sig: CryptoSignal,
    positions: tuple[CryptoOpenPosition, ...],
    tolerance_pct: Decimal,
) -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker(positions=positions)
    kills: list[tuple[str, datetime]] = []
    executor = CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=lambda r, t: kills.append((r, t)),
        journal=journal,
        clock=lambda: FIXED_NOW,
        stop_tolerance_pct=tolerance_pct,
    )

    outcome = executor.execute(sig, _book(), client_order_id=f"cid-{label[:20]}")
    assert outcome.outcome == "emergency_closed", label
    assert outcome.kill_switch_triggered is True
    assert broker.emergency_calls == 1
    assert len(kills) == 1
    assert len(journal.entries) == 1
    assert journal.entries[0].outcome == "emergency_closed"


def test_emergency_close_exception_still_engages_kill_switch_and_journals() -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker(
        positions=(),  # triggers post-fill stop verification failure
        emergency_error=RuntimeError("exchange unreachable during emergency close"),
    )
    kills: list[tuple[str, datetime]] = []
    executor = CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=lambda r, t: kills.append((r, t)),
        journal=journal,
        clock=lambda: FIXED_NOW,
    )

    outcome = executor.execute(_signal(), _book(), client_order_id="cid-emg-raises")
    assert outcome.outcome == "emergency_closed"
    assert outcome.kill_switch_triggered is True
    assert broker.emergency_calls == 1
    assert len(kills) == 1
    assert "post-fill stop verification failed" in kills[0][0]
    assert len(journal.entries) == 1
    assert journal.entries[0].outcome == "emergency_closed"
    assert journal.entries[0].kill_switch_triggered is True


def test_post_fill_stop_matches_gateio_underscore_contract_symbol() -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker(
        positions=(
            CryptoOpenPosition(
                symbol="BTC_USDT",
                side=Side.BUY,
                qty=Decimal("0.045"),
                avg_price=Decimal("60000"),
                stop_loss=Decimal("59000"),
                unrealised_pnl=Decimal("0"),
            ),
        )
    )
    kills: list[tuple[str, datetime]] = []
    executor = CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=lambda r, t: kills.append((r, t)),
        journal=journal,
        clock=lambda: FIXED_NOW,
    )

    outcome = executor.execute(_signal(), _book(), client_order_id="cid-gate-contract")
    assert outcome.outcome == "filled"
    assert outcome.kill_switch_triggered is False
    assert broker.emergency_calls == 0
    assert kills == []


def test_unprotected_position_error_engages_kill_switch_emergency_closes_and_journals() -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker(
        place_error=CryptoUnprotectedPositionError("SL failed and rollback timed out"),
    )
    kills: list[tuple[str, datetime]] = []
    executor = CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=lambda r, t: kills.append((r, t)),
        journal=journal,
        clock=lambda: FIXED_NOW,
    )

    outcome = executor.execute(_signal(), _book(), client_order_id="cid-unprotected")
    assert outcome.outcome == "emergency_closed"
    assert outcome.kill_switch_triggered is True
    assert outcome.emergency_report is not None
    assert outcome.emergency_report.cancelled_orders is True
    assert outcome.qty > 0
    assert broker.emergency_calls == 1
    assert len(kills) == 1
    assert "unprotected position" in kills[0][0].lower()
    assert kills[0][1] == FIXED_NOW
    assert len(journal.entries) == 1
    assert journal.entries[0].outcome == "emergency_closed"
    assert journal.entries[0].kill_switch_triggered is True
    assert any("SL failed and rollback timed out" in r for r in journal.entries[0].reasons)


# ---- per-strategy sleeve (Phase 3, slice 2) ----


def _sleeve_executor(
    *, cap: str | None, open_risk: str | None
) -> tuple[CryptoExecutor, FakeCryptoBroker, FakeJournal]:
    base = _policy()
    policy = (
        base
        if cap is None
        else CryptoRiskPolicy.model_validate(
            {**base.model_dump(mode="json"), "strategy_sleeves": {"max_open_risk_pct": cap}}
        )
    )
    journal = FakeJournal()
    broker = FakeCryptoBroker(
        positions=(
            CryptoOpenPosition(
                symbol="BTCUSDT",
                side=Side.BUY,
                qty=Decimal("0.01"),
                avg_price=Decimal("60000"),
                stop_loss=Decimal("59000"),
                unrealised_pnl=Decimal(0),
            ),
        )
    )
    executor = CryptoExecutor(
        policy=policy,
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=lambda _r, _t: None,
        journal=journal,
        clock=lambda: FIXED_NOW,
        strategy_open_risk_usdt=None if open_risk is None else Decimal(open_risk),
    )
    return executor, broker, journal


def test_a_sleeve_breach_is_rejected_journaled_and_never_reaches_the_broker() -> None:
    executor, broker, journal = _sleeve_executor(cap="0.6", open_risk="20")
    outcome = executor.execute(_signal(), _book(), client_order_id="cid-sleeve")
    assert outcome.outcome == "rejected"
    assert outcome.kill_switch_triggered is False
    assert outcome.reasons[0].startswith("strategy_sleeve: open risk 0.20% + new ")
    assert broker.placed_requests == []
    assert [e.outcome for e in journal.entries] == ["rejected"]
    assert journal.entries[0].reasons[0].startswith("strategy_sleeve:")


def test_a_trade_inside_the_sleeve_is_placed() -> None:
    executor, broker, _ = _sleeve_executor(cap="1.0", open_risk="20")
    outcome = executor.execute(_signal(), _book(), client_order_id="cid-fits")
    assert outcome.outcome == "filled"
    assert len(broker.placed_requests) == 1


def test_a_sleeve_with_no_open_risk_figure_fails_closed() -> None:
    executor, broker, _ = _sleeve_executor(cap="1.0", open_risk=None)
    outcome = executor.execute(_signal(), _book(), client_order_id="cid-unknown")
    assert outcome.outcome == "rejected"
    assert outcome.reasons[0].startswith("strategy_sleeve:")
    assert broker.placed_requests == []


def test_without_a_sleeve_the_open_risk_figure_changes_nothing() -> None:
    executor, broker, _ = _sleeve_executor(cap=None, open_risk="999999")
    assert executor.execute(_signal(), _book(), client_order_id="cid-no-cap").outcome == "filled"
    assert len(broker.placed_requests) == 1


# ---- entry order whose fate is unknown (lost response) ----


def _btc_long(qty: str, stop: str | None = None) -> CryptoOpenPosition:
    return CryptoOpenPosition(
        symbol="BTCUSDT",
        side=Side.BUY,
        qty=Decimal(qty),
        avg_price=Decimal("60000"),
        stop_loss=None if stop is None else Decimal(stop),
        unrealised_pnl=Decimal(0),
    )


def _unknown_executor(
    broker: FakeCryptoBroker,
    journal: FakeJournal,
    kills: list[tuple[str, datetime]],
    sleeps: list[float] | None = None,
) -> CryptoExecutor:
    def kill(r: str, t: datetime) -> None:
        kills.append((r, t))
        if broker.events is not None:
            broker.events.append("kill")

    return CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=kill,
        journal=journal,
        clock=lambda: FIXED_NOW,
        sleep=(sleeps if sleeps is not None else []).append,
    )


def test_unknown_entry_outcome_with_a_fill_found_kills_and_closes() -> None:
    journal = FakeJournal()
    kills: list[tuple[str, datetime]] = []
    broker = FakeCryptoBroker(
        place_error=CryptoOrderOutcomeUnknownError("read timeout"),
        positions=(),
        positions_after_failed_place=(_btc_long("0.01"),),
    )
    outcome = _unknown_executor(broker, journal, kills).execute(
        _signal(), _book(), client_order_id="cid-unk-fill"
    )
    assert outcome.outcome == "emergency_closed"
    assert outcome.kill_switch_triggered is True
    assert broker.emergency_calls == 1
    assert len(kills) == 1
    assert kills[0][0].startswith("entry_outcome_unknown")
    assert journal.entries[0].outcome == "emergency_closed"
    assert journal.entries[0].kill_switch_triggered is True


def test_unknown_entry_outcome_with_a_grown_position_kills_and_closes() -> None:
    journal = FakeJournal()
    kills: list[tuple[str, datetime]] = []
    broker = FakeCryptoBroker(
        place_error=CryptoOrderOutcomeUnknownError("502"),
        positions=(_btc_long("0.01", "59000"),),
        positions_after_failed_place=(_btc_long("0.02", "59000"),),
    )
    outcome = _unknown_executor(broker, journal, kills).execute(
        _signal(), _book(), client_order_id="cid-unk-grow"
    )
    assert outcome.outcome == "emergency_closed"
    assert broker.emergency_calls == 1
    assert len(kills) == 1


def test_unknown_entry_outcome_with_no_fill_is_journaled_and_does_not_kill() -> None:
    journal = FakeJournal()
    kills: list[tuple[str, datetime]] = []
    broker = FakeCryptoBroker(
        place_error=CryptoOrderOutcomeUnknownError("read timeout"),
        positions=(_btc_long("0.01", "59000"),),
    )
    outcome = _unknown_executor(broker, journal, kills).execute(
        _signal(), _book(), client_order_id="cid-unk-none"
    )
    assert outcome.outcome == "rejected"
    assert outcome.qty == Decimal(0)
    assert outcome.kill_switch_triggered is False
    assert broker.emergency_calls == 0
    assert kills == []
    assert any(r.startswith("entry_outcome_unknown") for r in outcome.reasons)
    assert any("no fill seen after 3 position checks" in r for r in outcome.reasons)
    assert not any("confirmed" in r for r in outcome.reasons)
    assert journal.entries[0].outcome == "rejected"


def test_unknown_entry_outcome_with_a_failing_position_query_kills_and_closes() -> None:
    journal = FakeJournal()
    kills: list[tuple[str, datetime]] = []
    broker = FakeCryptoBroker(
        place_error=CryptoOrderOutcomeUnknownError("read timeout"),
        positions_error_after_place=RuntimeError("positions 503"),
    )
    outcome = _unknown_executor(broker, journal, kills).execute(
        _signal(), _book(), client_order_id="cid-unk-query"
    )
    assert outcome.outcome == "emergency_closed"
    assert broker.emergency_calls == 1
    assert len(kills) == 1
    assert any("positions 503" in r for r in outcome.reasons)


def test_unknown_outcome_with_unreadable_prior_positions_and_any_position_kills() -> None:
    journal = FakeJournal()
    kills: list[tuple[str, datetime]] = []

    class _Broker(FakeCryptoBroker):
        def open_positions(
            self, category: CryptoCategory = "linear"
        ) -> tuple[CryptoOpenPosition, ...]:
            if not self.placed_requests:
                raise RuntimeError("pre-order query failed")
            return (_btc_long("0.01", "59000"),)

    broker = _Broker(place_error=CryptoOrderOutcomeUnknownError("timeout"))
    outcome = _unknown_executor(broker, journal, kills).execute(
        _signal(), _book(), client_order_id="cid-unk-pre"
    )
    assert outcome.outcome == "emergency_closed"
    assert len(kills) == 1


def test_a_clean_broker_rejection_stays_a_plain_rejection() -> None:
    journal = FakeJournal()
    kills: list[tuple[str, datetime]] = []
    broker = FakeCryptoBroker(place_error=RuntimeError("Gate.io HTTP 400: bad size"))
    outcome = _unknown_executor(broker, journal, kills).execute(
        _signal(), _book(), client_order_id="cid-4xx"
    )
    assert outcome.outcome == "rejected"
    assert broker.emergency_calls == 0
    assert kills == []


# ---- a failed kill-flag write must not skip the emergency close ----


def test_a_failing_kill_flag_write_still_attempts_the_emergency_close() -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker(
        place_error=CryptoUnprotectedPositionError("SL failed and rollback timed out"),
    )

    def boom(_r: str, _t: datetime) -> None:
        raise OSError("disk full")

    executor = CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=boom,
        journal=journal,
        clock=lambda: FIXED_NOW,
    )
    outcome = executor.execute(_signal(), _book(), client_order_id="cid-flag-fail")
    assert outcome.outcome == "emergency_closed"
    assert outcome.kill_switch_triggered is True
    assert outcome.kill_engage_error is not None and "disk full" in outcome.kill_engage_error
    assert broker.emergency_calls == 1
    assert len(journal.entries) == 1
    assert journal.entries[0].outcome == "emergency_closed"
    assert any("kill flag write failed" in r for r in journal.entries[0].reasons)


# ---- re-checks, shorts, flips, partial fills, ordering (risk-officer follow-ups) ----


def _btc_short(qty: str) -> CryptoOpenPosition:
    return CryptoOpenPosition(
        symbol="BTCUSDT",
        side=Side.SELL,
        qty=Decimal(qty),
        avg_price=Decimal("60000"),
        stop_loss=None,
        unrealised_pnl=Decimal(0),
    )


def test_a_fill_that_shows_up_on_a_later_recheck_kills_and_closes() -> None:
    journal = FakeJournal()
    kills: list[tuple[str, datetime]] = []
    sleeps: list[float] = []

    class _Late(FakeCryptoBroker):
        def open_positions(
            self, category: CryptoCategory = "linear"
        ) -> tuple[CryptoOpenPosition, ...]:
            self.position_calls += 1
            # call 1 = the pre-order snapshot, calls 2 and 3 see nothing, call 4 sees the fill
            return (_btc_long("0.01"),) if self.position_calls >= 4 else ()

    broker = _Late(place_error=CryptoOrderOutcomeUnknownError("504"))
    outcome = _unknown_executor(broker, journal, kills, sleeps).execute(
        _signal(), _book(), client_order_id="cid-late"
    )
    assert outcome.outcome == "emergency_closed"
    assert broker.emergency_calls == 1 and len(kills) == 1
    assert len(sleeps) == 2  # it waited between the checks it made


def test_the_no_fill_verdict_needs_every_recheck_and_waits_between_them() -> None:
    journal = FakeJournal()
    sleeps: list[float] = []
    broker = FakeCryptoBroker(place_error=CryptoOrderOutcomeUnknownError("timeout"))
    outcome = _unknown_executor(broker, journal, [], sleeps).execute(
        _signal(), _book(), client_order_id="cid-n"
    )
    assert outcome.outcome == "rejected"
    assert broker.position_calls == 1 + 3  # the pre-order snapshot plus three checks
    assert len(sleeps) == 2 and all(x > 0 for x in sleeps)


def test_a_short_entry_with_an_unknown_outcome_and_a_fill_kills_and_closes() -> None:
    kills: list[tuple[str, datetime]] = []
    broker = FakeCryptoBroker(
        place_error=CryptoOrderOutcomeUnknownError("timeout"),
        positions_after_failed_place=(_btc_short("0.01"),),
    )
    signal = _signal(
        side=Side.SELL,
        entry_price=Decimal("60000"),
        stop_loss=Decimal("61000"),
        take_profit=Decimal("58000"),
    )
    outcome = _unknown_executor(broker, FakeJournal(), kills).execute(
        signal, _book(), client_order_id="cid-short"
    )
    assert outcome.outcome == "emergency_closed"
    assert broker.emergency_calls == 1 and len(kills) == 1


def test_a_flip_with_an_unknown_outcome_kills_and_closes() -> None:
    kills: list[tuple[str, datetime]] = []
    broker = FakeCryptoBroker(
        place_error=CryptoOrderOutcomeUnknownError("timeout"),
        positions=(_btc_long("0.01", "59000"),),
        positions_after_failed_place=(_btc_short("0.02"),),
    )
    signal = _signal(
        side=Side.SELL,
        entry_price=Decimal("60000"),
        stop_loss=Decimal("61000"),
        take_profit=Decimal("58000"),
    )
    outcome = _unknown_executor(broker, FakeJournal(), kills).execute(
        signal, _book(), client_order_id="cid-flip"
    )
    assert outcome.outcome == "emergency_closed"
    assert broker.emergency_calls == 1


def test_a_partial_fill_with_an_unknown_outcome_kills_and_closes() -> None:
    kills: list[tuple[str, datetime]] = []
    broker = FakeCryptoBroker(
        place_error=CryptoOrderOutcomeUnknownError("timeout"),
        positions=(_btc_long("0.01", "59000"),),
        positions_after_failed_place=(_btc_long("0.012", "59000"),),  # grew by a part of the order
    )
    outcome = _unknown_executor(broker, FakeJournal(), kills).execute(
        _signal(), _book(), client_order_id="cid-part"
    )
    assert outcome.outcome == "emergency_closed"


def test_the_kill_is_engaged_before_the_close_in_every_emergency_path() -> None:
    for error in (
        CryptoOrderOutcomeUnknownError("timeout"),
        CryptoUnprotectedPositionError("no stop"),
    ):
        events: list[str] = []
        broker = FakeCryptoBroker(
            place_error=error, positions_after_failed_place=(_btc_long("0.01"),)
        )
        broker.events = events
        _unknown_executor(broker, FakeJournal(), []).execute(
            _signal(), _book(), client_order_id="cid-order"
        )
        assert events == ["kill", "close"]


def test_an_unverified_stop_rollback_resolves_to_kill_when_the_position_did_not_return() -> None:
    # the broker raised unknown after a confirmed fill (stop failed, rollback looked fine)
    kills: list[tuple[str, datetime]] = []
    broker = FakeCryptoBroker(
        place_error=CryptoOrderOutcomeUnknownError("entry order_id=111 ... rollback=succeeded"),
        positions_after_failed_place=(_btc_long("0.01"),),  # the close did not take
    )
    outcome = _unknown_executor(broker, FakeJournal(), kills).execute(
        _signal(), _book(), client_order_id="cid-h1"
    )
    assert outcome.outcome == "emergency_closed" and len(kills) == 1


def test_the_pre_order_position_query_never_blocks_a_dry_run() -> None:
    journal = FakeJournal()
    broker = FakeCryptoBroker(dry_run=True, positions_error=RuntimeError("positions down"))
    outcome = _unknown_executor(broker, journal, []).execute(
        _signal(), _book(), client_order_id="cid-dry2"
    )
    assert outcome.outcome == "dry_run"
    assert broker.position_calls >= 1  # the snapshot was attempted
    assert broker.emergency_calls == 0


def test_a_failed_kill_write_is_reported_on_the_outcome_for_the_caller_to_alert() -> None:
    broker = FakeCryptoBroker(place_error=CryptoUnprotectedPositionError("no stop"))

    def boom(_r: str, _t: datetime) -> None:
        raise OSError("disk full")

    executor = CryptoExecutor(
        policy=_policy(),
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=boom,
        journal=FakeJournal(),
        clock=lambda: FIXED_NOW,
    )
    outcome = executor.execute(_signal(), _book(), client_order_id="cid-alert")
    assert outcome.outcome == "emergency_closed"
    assert outcome.kill_switch_triggered is True
    assert outcome.kill_engage_error == "OSError: disk full"
    assert broker.emergency_calls == 1


def test_a_failed_kill_write_on_a_drawdown_breach_still_journals_the_rejection() -> None:
    journal = FakeJournal()

    def boom(_r: str, _t: datetime) -> None:
        raise OSError("disk full")

    executor = CryptoExecutor(
        policy=_policy(),
        broker=FakeCryptoBroker(),
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        engage_crypto_kill=boom,
        journal=journal,
        clock=lambda: FIXED_NOW,
    )
    outcome = executor.execute(
        _signal(), _book(equity=Decimal("8900")), client_order_id="cid-dd-fail"
    )
    assert outcome.outcome == "rejected" and outcome.kill_switch_triggered is True
    assert outcome.kill_engage_error == "OSError: disk full"
    assert len(journal.entries) == 1
