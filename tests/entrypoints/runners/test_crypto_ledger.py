from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from desk.entrypoints.runners.crypto_ledger import CryptoLedgerService
from desk.operations.domain.reality_view import VenueMinimums, reprice_trade
from desk.operations.domain.trade_ledger import LedgerTrade
from desk.risk.domain.crypto_policy import CryptoResearchGate
from desk.shared.domain.primitives import Side
from desk.trading.infrastructure.spot_paper_broker import SpotPaperBroker
from tests.entrypoints.api.routes.test_crypto import (
    NOW,
    _crypto_policy,
    _spot_policy,
    _write_testnet_env,
)
from tests.entrypoints.api.routes.test_crypto_ledger import Exchange, close_row, public_gate, seed

T0 = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)
BTC_SPOT = VenueMinimums(
    min_qty=Decimal("0.000001"),
    qty_step=Decimal("0.000001"),
    min_notional_usdt=Decimal("3"),
    fee_rate=Decimal("0.002"),
)


def test_the_reality_view_keeps_the_micro_fee_multiple_under_a_research_gate() -> None:
    policy = _spot_policy(mode="testnet").model_copy(
        update={"research_gate": CryptoResearchGate(min_fee_multiple=Decimal("3"))}
    )
    rules = CryptoLedgerService.rules(policy)
    assert rules.min_fee_multiple == Decimal("8")

    # A 2% planned move passes a 3x gate (3 x 0.4% = 1.2%) but fails the 8x one (3.2%).
    trade = LedgerTrade(
        trade_id="t1",
        desk="spot_paper",
        strategy="s",
        symbol="BTCUSDT_SPOT",
        side=Side.BUY,
        opened_at=T0,
        closed_at=T0,
        entry_price=Decimal("100"),
        initial_stop=Decimal("99"),
        exit_price=Decimal("102"),
        exit_reason="target",
        qty=Decimal("0.1"),
        take_profit=Decimal("102"),
        source="spot_paper",
    )
    assert reprice_trade(trade, BTC_SPOT, rules).fee_gate_passes is False


# ---- closed_trades: the complete-or-nothing read that auto-pause judges ----


def _service(
    tmp_path: Path, exchange: Any, *, mode: Literal["paper", "testnet", "live"] = "testnet"
) -> CryptoLedgerService:
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    return CryptoLedgerService(
        crypto_journal_path=runtime_dir / "crypto_journal.jsonl",
        runtime_dir=runtime_dir,
        audit_path=runtime_dir / "audit.log",
        clock=lambda: NOW,
        crypto_policy_loader=lambda: _crypto_policy(mode),
        gateio_factory=lambda: public_gate(),
        gateio_preflight_factory=exchange.factory,
        env_path=_write_testnet_env(tmp_path),
    )


def test_testnet_closed_trades_need_the_exchange_history(tmp_path: Path) -> None:
    seed(tmp_path / "runtime", 8)
    service = _service(tmp_path, Exchange([close_row(4)]))
    warnings: list[str] = []
    trades = service.closed_trades("testnet", _crypto_policy(), warnings)
    assert trades is not None and len(trades) == 1
    assert trades[0].source == "exchange"


def test_testnet_closed_trades_are_none_when_the_exchange_cannot_be_read(tmp_path: Path) -> None:
    seed(tmp_path / "runtime", 8)
    seed(tmp_path / "runtime", 4, reasons=("position_closed: time_stop",), price="69000")
    service = _service(tmp_path, Exchange(fail=True))
    warnings: list[str] = []
    assert service.closed_trades("testnet", _crypto_policy(), warnings) is None
    assert any("exchange" in w.lower() for w in warnings)


def test_testnet_closed_trades_are_none_without_credentials(tmp_path: Path) -> None:
    service = _service(tmp_path, Exchange([close_row(4)]))
    service._env_path = tmp_path / "missing.env"
    assert service.closed_trades("testnet", _crypto_policy(), []) is None


def test_testnet_closed_trades_are_none_outside_testnet_mode(tmp_path: Path) -> None:
    service = _service(tmp_path, Exchange([close_row(4)]), mode="paper")
    assert service.closed_trades("testnet", _crypto_policy("paper"), []) is None


def test_spot_closed_trades_come_from_the_paper_state_and_never_call_the_exchange(
    tmp_path: Path,
) -> None:
    runtime_dir = tmp_path / "runtime"
    broker = SpotPaperBroker(runtime_dir / "spot_paper_state.json")
    broker.open_long(
        symbol="BTCUSDT_SPOT",
        strategy="spot_pullback_zone_1h",
        qty=Decimal("0.0002"),
        price=Decimal("60000"),
        stop_loss=Decimal("59000"),
        take_profit=Decimal("63000"),
        now=NOW - timedelta(hours=6),
    )
    broker.mark_to_market(
        {"BTCUSDT_SPOT": Decimal("58900")}, now=NOW - timedelta(hours=1), fee_rate=Decimal("0.002")
    )
    exchange = Exchange([close_row(4)])
    service = _service(tmp_path, exchange)
    trades = service.closed_trades("spot_paper", _crypto_policy(), [])
    assert trades is not None
    assert [(t.strategy, t.exit_reason) for t in trades] == [("spot_pullback_zone_1h", "stop")]
    assert exchange.calls == []


def test_spot_closed_trades_with_no_state_file_are_an_empty_complete_answer(
    tmp_path: Path,
) -> None:
    assert _service(tmp_path, Exchange()).closed_trades("spot_paper", _crypto_policy(), []) == ()


def test_spot_closed_trades_are_none_when_the_state_is_unreadable(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir(parents=True)
    (runtime_dir / "spot_paper_state.json").write_text("{broken", encoding="utf-8")
    warnings: list[str] = []
    assert _service(tmp_path, Exchange()).closed_trades("spot_paper", None, warnings) is None
    assert any("Spot paper state" in w for w in warnings)


def test_a_fresh_read_bypasses_the_close_cache_and_a_plain_one_keeps_it(tmp_path: Path) -> None:
    seed(tmp_path / "runtime", 8)
    exchange = Exchange([close_row(4)])
    service = _service(tmp_path, exchange)
    assert service.closed_trades("testnet", _crypto_policy(), []) is not None
    after_first = len(exchange.calls)
    assert after_first > 0
    assert service.closed_trades("testnet", _crypto_policy(), []) is not None
    assert len(exchange.calls) == after_first  # the 60 s cache served it
    assert service.closed_trades("testnet", _crypto_policy(), [], fresh=True) is not None
    assert len(exchange.calls) > after_first  # a fresh read goes back to the exchange


def test_a_fresh_read_that_fails_is_incomplete_even_with_a_warm_cache(tmp_path: Path) -> None:
    seed(tmp_path / "runtime", 8)
    exchange = Exchange([close_row(4)])
    service = _service(tmp_path, exchange)
    assert service.closed_trades("testnet", _crypto_policy(), []) is not None
    exchange.fail = True
    assert service.closed_trades("testnet", _crypto_policy(), [], fresh=True) is None


def test_closed_trades_keep_the_testnet_build_warnings(tmp_path: Path) -> None:
    seed(tmp_path / "runtime", 8)
    service = _service(tmp_path, Exchange([close_row(4) | {"accum_size": "200"}]))
    warnings: list[str] = []
    assert service.closed_trades("testnet", _crypto_policy(), warnings) is not None
    assert any("quantity" in w for w in warnings)
