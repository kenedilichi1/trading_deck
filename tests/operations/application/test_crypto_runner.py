from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

import pytest

from desk.operations.application.crypto_executor import (
    CryptoDecisionEntry,
    CryptoExecutor,
    CryptoSignal,
)
from desk.operations.application.crypto_runner import (
    CryptoLiveRunner,
    CryptoRunnerStepResult,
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
    CryptoOrderRequest,
    CryptoOrderResult,
    EmergencyCloseReport,
)

FIXED_NOW = datetime(2026, 6, 2, 0, 5, 0, tzinfo=UTC)


def _policy(*, account_mode: Literal["paper", "testnet", "live"] = "testnet") -> CryptoRiskPolicy:
    return CryptoRiskPolicy(
        account_mode=account_mode,
        allowed_pairs=("BTCUSDT", "ETHUSDT"),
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
            correlated_groups={"majors": ("BTCUSDT", "ETHUSDT")},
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
    utc_day: date = date(2026, 6, 2),
) -> CryptoRiskBook:
    return CryptoRiskBook(
        equity=Money(amount=equity, currency="USDT"),
        day_start_equity=day_start,
        week_start_equity=week_start,
        peak_equity=peak,
        utc_day=utc_day,
        utc_week_start=date(2026, 6, 1),
    )


def _signal(symbol: str = "BTCUSDT") -> CryptoSignal:
    if symbol == "ETHUSDT":
        return CryptoSignal(
            strategy="eth_trend",
            symbol="ETHUSDT",
            side=Side.BUY,
            entry_price=Decimal("3000"),
            stop_loss=Decimal("2950"),
        )
    return CryptoSignal(
        strategy="btc_trend",
        symbol="BTCUSDT",
        side=Side.BUY,
        entry_price=Decimal("60000"),
        stop_loss=Decimal("59000"),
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
        dry_run: bool = True,
        positions: tuple[CryptoOpenPosition, ...] = (),
    ) -> None:
        self._account_mode = account_mode
        self._dry_run = dry_run
        self._positions = positions
        self.placed_requests: list[CryptoOrderRequest] = []
        self.emergency_calls: int = 0

    @property
    def account_mode(self) -> CryptoAccountMode:
        return self._account_mode

    def is_kill_switch_engaged(self) -> bool:
        return False

    def open_positions(self, category: CryptoCategory = "linear") -> tuple[CryptoOpenPosition, ...]:
        del category
        return self._positions

    def place_market_order(
        self,
        request: CryptoOrderRequest,
        *,
        category: CryptoCategory | None = None,
    ) -> CryptoOrderResult:
        del category
        self.placed_requests.append(request)
        return CryptoOrderResult(
            order_id=f"ord-{len(self.placed_requests)}",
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
        return EmergencyCloseReport(
            cancelled_orders=True,
            closed_positions=("BTCUSDT",),
            errors=(),
        )


def _make_executor(
    policy: CryptoRiskPolicy,
    broker: FakeCryptoBroker,
    *,
    crypto_killed: list[bool] | None = None,
    global_killed: list[bool] | None = None,
) -> CryptoExecutor:
    ck = crypto_killed if crypto_killed is not None else [False]
    gk = global_killed if global_killed is not None else [False]
    return CryptoExecutor(
        policy=policy,
        broker=broker,
        crypto_kill_check=lambda: ck[0],
        global_kill_check=lambda: gk[0],
        engage_crypto_kill=lambda _r, _t: ck.__setitem__(0, True),
        journal=FakeJournal(),
        clock=lambda: FIXED_NOW,
    )


def test_rule_6_refuses_live_policy_without_allow_live() -> None:
    policy = _policy(account_mode="live")
    broker = FakeCryptoBroker(account_mode="testnet")
    executor = _make_executor(policy, broker)
    with pytest.raises(ValueError, match="live mode requires explicit allow_live=True"):
        CryptoLiveRunner(
            policy=policy,
            executor=executor,
            broker=broker,
            crypto_kill_check=lambda: False,
            global_kill_check=lambda: False,
        )


def test_rule_6_refuses_live_broker_without_allow_live() -> None:
    policy = _policy(account_mode="testnet")
    broker = FakeCryptoBroker(account_mode="live")
    executor = _make_executor(policy, broker)
    with pytest.raises(ValueError, match="live mode requires explicit allow_live=True"):
        CryptoLiveRunner(
            policy=policy,
            executor=executor,
            broker=broker,
            crypto_kill_check=lambda: False,
            global_kill_check=lambda: False,
        )


def test_rule_6_allows_live_when_explicitly_opted_in() -> None:
    policy = _policy(account_mode="live")
    broker = FakeCryptoBroker(account_mode="live")
    executor = _make_executor(policy, broker)
    runner = CryptoLiveRunner(
        policy=policy,
        executor=executor,
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        allow_live=True,
        clock=lambda: FIXED_NOW,
    )
    res = runner.step((), _book())
    assert res.halted is False


def test_kill_switch_halts_and_flattens_once_per_halt_episode() -> None:
    policy = _policy()
    broker = FakeCryptoBroker()
    ck = [True]
    gk = [False]
    heartbeats: list[tuple[datetime, str]] = []
    executor = _make_executor(policy, broker, crypto_killed=ck, global_killed=gk)
    runner = CryptoLiveRunner(
        policy=policy,
        executor=executor,
        broker=broker,
        crypto_kill_check=lambda: ck[0],
        global_kill_check=lambda: gk[0],
        emergency_close_on_kill=True,
        on_heartbeat=lambda t, s: heartbeats.append((t, s)),
        clock=lambda: FIXED_NOW,
    )

    res1 = runner.step([_signal("BTCUSDT")], _book())
    assert isinstance(res1, CryptoRunnerStepResult)
    assert res1.halted is True
    assert res1.halt_reason is not None
    assert res1.outcomes == ()
    assert res1.emergency_report is not None
    assert broker.placed_requests == []
    assert broker.emergency_calls == 1

    # Consecutive halted step does not re-flatten
    res2 = runner.step([_signal("BTCUSDT")], _book())
    assert res2.halted is True
    assert res2.emergency_report is None
    assert broker.emergency_calls == 1

    # Clearing and re-engaging re-arms flattening
    ck[0] = False
    res3 = runner.step([], _book())
    assert res3.halted is False

    gk[0] = True
    res4 = runner.step([_signal("BTCUSDT")], _book())
    assert res4.halted is True
    assert broker.emergency_calls == 2
    assert len(heartbeats) == 4


def test_kill_switch_without_emergency_close_does_not_flatten() -> None:
    policy = _policy()
    broker = FakeCryptoBroker()
    executor = _make_executor(policy, broker)
    runner = CryptoLiveRunner(
        policy=policy,
        executor=executor,
        broker=broker,
        crypto_kill_check=lambda: True,
        global_kill_check=lambda: False,
        emergency_close_on_kill=False,
        clock=lambda: FIXED_NOW,
    )
    res = runner.step([_signal("BTCUSDT")], _book())
    assert res.halted is True
    assert res.emergency_report is None
    assert broker.emergency_calls == 0


def test_step_rolls_book_utc_and_generates_unique_short_client_order_ids() -> None:
    policy = _policy()
    broker = FakeCryptoBroker(dry_run=True)
    executor = _make_executor(policy, broker)
    runner = CryptoLiveRunner(
        policy=policy,
        executor=executor,
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        clock=lambda: FIXED_NOW,
    )

    # Yesterday's day_start_equity was 10500 (would breach 2% daily loss at 9800),
    # but FIXED_NOW is 2026-06-02 so roll_utc resets day_start_equity to 9800.
    stale_book = _book(
        equity=Decimal("9800"),
        day_start=Decimal("10500"),
        week_start=Decimal("10000"),
        peak=Decimal("10000"),
        utc_day=date(2026, 6, 1),
    )

    res = runner.step(
        [_signal("BTCUSDT"), _signal("ETHUSDT")],
        stale_book,
        run_prefix="very-long-crypto-runner-prefix-name",
    )
    assert res.halted is False
    assert len(res.outcomes) == 2
    assert all(o.outcome == "dry_run" for o in res.outcomes)
    cids = [o.client_order_id for o in res.outcomes]
    assert len(set(cids)) == 2
    assert all(0 < len(cid) <= 36 for cid in cids)


def test_step_breaks_immediately_when_signal_triggers_kill_switch() -> None:
    policy = _policy()
    # Live/testnet non-dry-run fill with empty positions -> post-fill stop verification fails!
    broker = FakeCryptoBroker(dry_run=False, positions=())
    ck = [False]
    executor = _make_executor(policy, broker, crypto_killed=ck)
    runner = CryptoLiveRunner(
        policy=policy,
        executor=executor,
        broker=broker,
        crypto_kill_check=lambda: ck[0],
        global_kill_check=lambda: False,
        clock=lambda: FIXED_NOW,
    )

    res = runner.step([_signal("BTCUSDT"), _signal("ETHUSDT")], _book())
    assert len(res.outcomes) == 1
    assert res.outcomes[0].outcome == "emergency_closed"
    assert res.outcomes[0].kill_switch_triggered is True
    assert res.halted is True
    assert len(broker.placed_requests) == 1


def test_step_multi_signal_batch_enforces_max_open_positions_and_group_risk() -> None:
    """Multiple signals in a single step() must accumulate open_positions so max_open_positions
    and max_group_risk_pct cannot be bypassed within one batch."""
    policy = _policy()  # max_open_positions=2, btc_eth max_group_risk_pct=1.5
    broker = FakeCryptoBroker(dry_run=True)
    executor = _make_executor(policy, broker)
    runner = CryptoLiveRunner(
        policy=policy,
        executor=executor,
        broker=broker,
        crypto_kill_check=lambda: False,
        global_kill_check=lambda: False,
        clock=lambda: FIXED_NOW,
    )

    # 3 signals in one batch with max_open_positions=2 -> first 2 fill, 3rd MUST be rejected
    res = runner.step(
        [_signal("BTCUSDT"), _signal("ETHUSDT"), _signal("BTCUSDT")],
        _book(),
    )
    assert res.halted is False
    assert len(res.outcomes) == 3
    assert res.outcomes[0].outcome == "dry_run"
    assert res.outcomes[1].outcome == "dry_run"
    assert res.outcomes[2].outcome == "rejected"
    assert len(broker.placed_requests) == 2
