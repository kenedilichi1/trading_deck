from datetime import UTC, datetime
from decimal import Decimal

from desk.entrypoints.runners.crypto_ledger import CryptoLedgerService
from desk.operations.domain.reality_view import VenueMinimums, reprice_trade
from desk.operations.domain.trade_ledger import LedgerTrade
from desk.risk.domain.crypto_policy import CryptoResearchGate
from desk.shared.domain.primitives import Side
from tests.entrypoints.api.routes.test_crypto import _spot_policy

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
