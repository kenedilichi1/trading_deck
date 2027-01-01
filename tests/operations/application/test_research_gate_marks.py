from datetime import UTC, datetime, timedelta
from decimal import Decimal

from desk.operations.application.crypto_executor import CryptoDecisionEntry, CryptoDecisionOutcome
from desk.operations.application.research_gate_marks import (
    mark_research_gate,
    research_gate_multiple,
)
from desk.operations.domain.trade_ledger import LedgerTrade
from desk.shared.domain.primitives import Side

T0 = datetime(2027, 1, 1, 12, tzinfo=UTC)
STRAT = "spot_range_reversion_1h"


def row(
    *,
    at: datetime = T0,
    outcome: CryptoDecisionOutcome = "filled",
    reasons: tuple[str, ...] = (),
    bull_case: str = "bull",
    strategy: str = STRAT,
    symbol: str = "BTCUSDT_SPOT",
) -> CryptoDecisionEntry:
    return CryptoDecisionEntry(
        time=at,
        strategy=strategy,
        symbol=symbol,
        side=Side.BUY,
        client_order_id=f"cid-{at.isoformat()}",
        outcome=outcome,
        qty=Decimal("0.001"),
        entry_price=Decimal("60000"),
        stop_loss=Decimal("59000"),
        bull_case=bull_case,
        bear_case="bear",
        reasons=reasons,
    )


def trade(*, opened_at: datetime = T0, strategy: str = STRAT) -> LedgerTrade:
    return LedgerTrade(
        trade_id=f"t-{opened_at.isoformat()}",
        desk="spot_paper",
        strategy=strategy,
        symbol="BTCUSDT_SPOT",
        side=Side.BUY,
        opened_at=opened_at,
        closed_at=opened_at + timedelta(hours=3),
        entry_price=Decimal("60000"),
        initial_stop=Decimal("59000"),
        exit_price=Decimal("61000"),
        exit_reason="target",
        qty=Decimal("0.001"),
        source="spot_paper",
    )


def test_the_multiple_is_read_from_the_reasons_or_the_bull_case() -> None:
    assert research_gate_multiple(row(reasons=("fee_gate_passed (research gate 3x)",))) == 3
    assert research_gate_multiple(row(bull_case="buy signal (research gate 2.5x)")) == Decimal(
        "2.5"
    )
    assert research_gate_multiple(row(reasons=("fee_gate_passed",))) is None


def test_a_trade_is_marked_only_by_its_own_fill_row() -> None:
    rows = [
        row(reasons=("fee_gate_passed (research gate 3x)",)),
        row(at=T0 + timedelta(hours=5), reasons=("fee_gate_passed",)),
    ]
    marked = mark_research_gate(
        [trade(), trade(opened_at=T0 + timedelta(hours=5)), trade(strategy="other")], rows
    )
    assert [t.research_gate_multiple for t in marked] == [Decimal(3), None, None]


def test_rejected_rows_never_mark_a_trade() -> None:
    rejected = row(outcome="rejected", reasons=("fee_gate_failed", "research_gate_applied: 3x"))
    marked = mark_research_gate(
        [trade()], [rejected, row(outcome="rejected", bull_case="(research gate 3x)")]
    )
    assert marked[0].research_gate_multiple is None
