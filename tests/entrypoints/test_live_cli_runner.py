"""Tests for the LiveRunner dry-run loop wired into live_cli."""

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from desk.entrypoints.live_cli import _run_dry_run_loop
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.trading.application.ports import OrderStatus
from desk.trading.domain.account import AccountState
from desk.trading.domain.fill import Fill
from desk.trading.domain.order import OrderRequest
from desk.trading.domain.position import Position
from desk.trading.infrastructure.dry_run_broker import DryRunBroker

_T = datetime(2026, 12, 25, 8, 0, tzinfo=UTC)


class _StubBroker:
    def account(self) -> AccountState:
        return AccountState(
            account_id="ctrader-50037977",
            balance=Money(amount=Decimal("200"), currency="USD"),
            equity=Money(amount=Decimal("188"), currency="USD"),
            time=_T,
        )

    def quote(self, symbol: str) -> object:
        raise AssertionError("not used")

    def positions(self) -> tuple[Position, ...]:
        return ()

    def position_for_client(self, client_id: str) -> Position | None:
        return None

    def order_status(self, client_id: str) -> OrderStatus:
        return "never_seen"

    def fills_since(self, time: datetime) -> tuple[Fill, ...]:
        return ()

    def place_market_order(self, request: OrderRequest) -> Position:
        raise AssertionError("must never place orders in dry-run")

    def modify_stop(self, position_id: str, stop_price: Decimal) -> Position:
        raise AssertionError("must never modify stops in dry-run")

    def modify_take_profit(self, position_id: str, price: Decimal | None) -> Position:
        raise AssertionError("must never modify TP in dry-run")

    def close_position(self, position_id: str) -> Fill:
        raise AssertionError("must never close positions in dry-run")


def test_run_dry_run_loop_persists_risk_book_and_sends_zero_orders(
    tmp_path: Path, capsys: object
) -> None:
    _ = Side.BUY
    risk_cfg = tmp_path / "risk.yaml"
    risk_cfg.write_text(
        Path("config/risk.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    broker = DryRunBroker(_StubBroker(), now=lambda: _T)  # type: ignore[arg-type]
    code = _run_dry_run_loop(
        broker=broker,
        account_id="ctrader-50037977",
        db_path=tmp_path / "desk.db",
        risk_config=risk_cfg,
        max_ticks=1,
        interval_seconds=0.01,
    )
    assert code == 0
    assert broker.actions == ()
    assert (tmp_path / "desk.db").is_file()
