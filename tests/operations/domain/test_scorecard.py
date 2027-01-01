from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from desk.operations.domain.reality_view import RealityRules, TradeReality
from desk.operations.domain.scorecard import build_scorecards
from desk.operations.domain.trade_ledger import LedgerTrade, TradeSource
from desk.shared.domain.primitives import Side

T0 = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)
RULES = RealityRules(
    capital_usdt=Decimal("20"),
    base_risk_pct=Decimal("1.5"),
    max_risk_pct=Decimal("3"),
    min_fee_multiple=Decimal("8"),
    min_reward_risk=Decimal("1.5"),
    max_drawdown_pct=Decimal("30"),
)


def row(
    n: int,
    r: str | None,
    *,
    desk: str = "testnet",
    strategy: str = "alpha",
    fees: str | None = "0.5",
    placeable: bool = True,
    r20: str | None = None,
    pnl20: str | None = None,
    mae: str | None = None,
    mfe: str | None = None,
    source: TradeSource = "exchange",
    fee_gate_passes: bool = True,
    research_gate: str | None = None,
) -> tuple[LedgerTrade, TradeReality]:
    opened = T0 + timedelta(days=n)
    trade = LedgerTrade(
        trade_id=f"{strategy}-{n}",
        desk=desk,
        strategy=strategy,
        symbol="BTCUSDT",
        side=Side.BUY,
        opened_at=opened,
        closed_at=opened + timedelta(hours=4),
        entry_price=Decimal("100"),
        initial_stop=Decimal("90"),  # 10 per unit
        exit_price=None if r is None else Decimal("105"),
        exit_reason="unknown",
        qty=Decimal("1"),  # risk 10 USDT
        fees_usdt=None if fees is None else Decimal(fees),
        r_multiple=None if r is None else Decimal(r),
        pnl_usdt=None if r is None else Decimal(r) * 10,
        mae_r=None if mae is None else Decimal(mae),
        mfe_r=None if mfe is None else Decimal(mfe),
        source=source,
        research_gate_multiple=None if research_gate is None else Decimal(research_gate),
    )
    reality = TradeReality(
        placeable=placeable,
        reason=None if placeable else "too big",
        qty=Decimal("0.1"),
        effective_risk_pct=Decimal("1"),
        fee_share_of_r=Decimal("0.05"),
        fee_gate_passes=fee_gate_passes,
        pnl_usdt=None if pnl20 is None else Decimal(pnl20),
        r_multiple=None if r20 is None else Decimal(r20),
    )
    return trade, reality


def test_one_scorecard_per_desk_and_strategy() -> None:
    cards = build_scorecards(
        [
            row(0, "1"),
            row(1, "-1", strategy="beta"),
            row(2, "2", desk="spot_paper"),
        ],
        RULES,
    )
    assert [(c.desk, c.strategy) for c in cards] == [
        ("spot_paper", "alpha"),
        ("testnet", "alpha"),
        ("testnet", "beta"),
    ]


def test_scorecard_statistics_fees_placeability_and_the_small_account_curve() -> None:
    (card,) = build_scorecards(
        [
            row(0, "2", fees="1", mae="-0.5", mfe="2.5", r20="1.8", pnl20="0.4"),
            row(1, "-1", fees="0.5", placeable=False),
            row(2, "1", fees="0.5", mae="-0.2", mfe="1.4", r20="0.9", pnl20="0.2"),
            row(3, None, source="unpriced", fees=None),
        ],
        RULES,
    )

    assert card.research_trades == 3
    assert card.unpriced_trades == 1
    assert card.research_stats.expectancy_r == pytest.approx(2 / 3)
    assert card.research_stats.win_rate == pytest.approx(2 / 3)
    assert card.research_stats.longest_losing_streak == 1
    assert card.research_stats.max_drawdown_r == pytest.approx(1.0)
    # fees over the trade's risk (10 USDT): 0.1, 0.05, 0.05 -> mean
    assert card.fee_share_of_r == pytest.approx((0.1 + 0.05 + 0.05) / 3)
    assert card.best_mfe_r == pytest.approx(2.5)
    assert card.worst_mae_r == pytest.approx(-0.5)
    assert card.placeable_rate == pytest.approx(3 / 4)  # one of four cannot be placed
    assert card.reality_trades == 2
    assert card.reality_expectancy_r == pytest.approx((1.8 + 0.9) / 2)
    assert [p.equity_usdt for p in card.curve.points] == [
        Decimal("20"),
        Decimal("20.4"),
        Decimal("20.6"),
    ]
    assert card.research_stats.min_trl == 18  # 95% confidence needs 18 trades at this Sharpe ratio
    # two $20 trades are too few for a promotion track record
    assert card.promotion_stats.min_trl is None and card.trades_needed is None


def test_trades_needed_counts_down_to_the_minimum_track_record() -> None:
    rs = ["1", "-1", "2", "-0.5", "1.5", "-1", "0.5", "3"]  # MinTRL 13
    (card,) = build_scorecards(
        [row(i, r, r20=r, pnl20=str(Decimal(r) / 10)) for i, r in enumerate(rs)], RULES
    )
    assert card.promotion_stats.min_trl == 13
    assert card.trades_needed == 5


def test_an_empty_ledger_has_no_scorecards() -> None:
    assert build_scorecards([], RULES) == ()


def test_estimated_trades_are_counted_per_row() -> None:
    (card,) = build_scorecards(
        [row(0, "1", source="journal_estimate"), row(1, "1"), row(2, "-1", source="unpriced")],
        RULES,
    )
    assert card.estimated_trades == 1


def test_trades_that_only_a_research_gate_admitted_never_count_toward_promotion() -> None:
    """research_gate 3x admits three spot trades that fail the micro 8x gate."""
    refused = [
        row(
            i,
            "2",
            r20="1.8",
            pnl20="0.4",
            fee_gate_passes=False,
            research_gate="3",
            desk="spot_paper",
        )
        for i in range(3)
    ]
    (card,) = build_scorecards(refused, RULES)
    # the research book still sees them, at their actual R
    assert card.research_trades == 3
    assert card.research_stats.expectancy_r == pytest.approx(2.0)
    assert card.research_placeable_rate == 1.0
    assert card.research_gate_trades == 3
    assert card.refused_at_capital_other == 0  # they are counted once, as research-gate trades
    # promotion counts none of them
    assert card.reality_trades == 0
    assert card.reality_expectancy_r is None
    assert card.placeable_rate == 0.0
    assert card.promotion_stats.trades == 0
    assert card.promotion_stats.psr is None and card.trades_needed is None


def test_promotion_fields_keep_only_trades_placeable_and_passing_the_micro_gate() -> None:
    (card,) = build_scorecards(
        [
            row(0, "2", r20="1.8", pnl20="0.4"),
            row(1, "2", r20="1.8", pnl20="0.4", fee_gate_passes=False, research_gate="3"),
            row(2, "1", placeable=False),
        ],
        RULES,
    )
    assert card.reality_trades == 1
    assert card.reality_expectancy_r == pytest.approx(1.8)
    assert card.placeable_rate == pytest.approx(1 / 3)
    assert card.research_placeable_rate == pytest.approx(2 / 3)
    assert card.research_gate_trades == 1
    assert card.refused_at_capital_other == 1  # the unplaceable trade, not the research one


def test_a_marked_trade_that_also_passes_the_micro_gate_still_counts_for_promotion() -> None:
    (card,) = build_scorecards([row(0, "2", r20="1.8", pnl20="0.4", research_gate="3")], RULES)
    assert card.research_gate_trades == 0
    assert card.refused_at_capital_other == 0
    assert card.reality_trades == 1 and card.placeable_rate == 1.0


def test_trades_the_micro_gate_refuses_without_a_research_gate_are_counted_apart() -> None:
    (card,) = build_scorecards(
        [row(0, "1", r20="0.9", pnl20="0.2", fee_gate_passes=False), row(1, "1", placeable=False)],
        RULES,
    )
    assert card.research_gate_trades == 0
    assert card.refused_at_capital_other == 2


def test_unpriced_trades_never_move_the_scorecard_statistics() -> None:
    priced = [row(0, "2"), row(1, "-1"), row(2, "1")]
    unpriced = [row(10 + n, None, source="unpriced", fees=None) for n in range(12)]
    (plain,) = build_scorecards(priced, RULES)
    (with_unpriced,) = build_scorecards([*priced, *unpriced], RULES)
    assert with_unpriced.research_trades == plain.research_trades == 3
    assert with_unpriced.unpriced_trades == 12  # listed apart, with no R invented for them
    assert with_unpriced.research_stats == plain.research_stats
    assert with_unpriced.research_stats.expectancy_r == pytest.approx(2 / 3)
