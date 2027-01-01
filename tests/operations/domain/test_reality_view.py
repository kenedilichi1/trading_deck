from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from desk.operations.domain.reality_view import (
    RealityRules,
    TradeReality,
    VenueMinimums,
    build_capital_curve,
    curve_model_text,
    reprice_trade,
)
from desk.operations.domain.trade_ledger import LedgerTrade
from desk.shared.domain.primitives import Side

T0 = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)

RULES = RealityRules(
    capital_usdt=Decimal("20"),
    base_risk_pct=Decimal("1.5"),
    max_risk_pct=Decimal("3.0"),
    min_fee_multiple=Decimal("8"),
    min_reward_risk=Decimal("1.5"),
    max_drawdown_pct=Decimal("30"),
)
BTC_PERP = VenueMinimums(
    min_qty=Decimal("0.0001"),
    qty_step=Decimal("0.0001"),
    fee_rate=Decimal("0.00055"),
    max_leverage=Decimal("2"),
)
ETH_PERP = VenueMinimums(
    min_qty=Decimal("0.01"),
    qty_step=Decimal("0.01"),
    fee_rate=Decimal("0.00055"),
    max_leverage=Decimal("2"),
)
BTC_SPOT = VenueMinimums(
    min_qty=Decimal("0.000001"),
    qty_step=Decimal("0.000001"),
    min_notional_usdt=Decimal("3"),
    fee_rate=Decimal("0.002"),
)


def trade(
    *,
    symbol: str = "BTCUSDT",
    entry: str = "60000",
    stop: str = "59000",
    exit_price: str | None = "61000",
    take_profit: str | None = None,
    at: datetime = T0,
    desk: str = "testnet",
) -> LedgerTrade:
    return LedgerTrade(
        trade_id=f"t-{at.isoformat()}",
        desk=desk,
        strategy="s",
        symbol=symbol,
        side=Side.BUY,
        opened_at=at,
        closed_at=at + timedelta(hours=4),
        entry_price=Decimal(entry),
        initial_stop=Decimal(stop),
        exit_price=None if exit_price is None else Decimal(exit_price),
        exit_reason="strategy_exit",
        qty=Decimal("0.5"),
        take_profit=None if take_profit is None else Decimal(take_profit),
        source="exchange",
    )


def test_a_small_futures_trade_is_placeable_and_repriced_at_the_minimum_lot_step() -> None:
    result = reprice_trade(trade(), BTC_PERP, RULES)

    assert result.placeable is True
    assert result.reason is None
    # budget 0.30 USDT / ~1094.9 loss per unit = 0.000274, floored to the 0.0001 step
    assert result.qty == Decimal("0.0002")
    assert result.effective_risk_pct == pytest.approx(Decimal("1.0949"), abs=Decimal("0.001"))
    # round-trip fee per unit (0.0011 * 60000) over the 1000 risk per unit
    assert result.fee_share_of_r == pytest.approx(Decimal("0.066"), abs=Decimal("0.0001"))
    assert result.fee_gate_passes is True
    # 5 bps slippage against us on both fills: (61000 * 0.9995 - 60000 * 1.0005) * 0.0002 = 0.1879
    # less fees 0.00055 * (60000 + 61000) * 0.0002 = 0.01331 -> 0.17459 over 0.2 risk
    assert result.pnl_usdt == pytest.approx(Decimal("0.17459"), abs=Decimal("0.00001"))
    assert result.r_multiple == pytest.approx(Decimal("0.8730"), abs=Decimal("0.0002"))


def test_a_trade_that_needs_more_than_the_max_risk_at_the_minimum_size_is_unplaceable() -> None:
    result = reprice_trade(
        trade(symbol="ETHUSDT", entry="3000", stop="2940", exit_price="3100"), ETH_PERP, RULES
    )

    assert result.placeable is False
    assert result.qty == Decimal("0.01")  # rounded up to the exchange minimum
    assert result.effective_risk_pct is not None
    assert result.effective_risk_pct > RULES.max_risk_pct
    assert result.reason is not None and "risk" in result.reason


def test_a_trade_whose_notional_exceeds_the_leverage_cap_is_unplaceable() -> None:
    result = reprice_trade(
        trade(entry="60000", stop="59990", exit_price="60100", desk="spot_paper"),
        BTC_SPOT,
        RULES,
    )

    assert result.placeable is False
    assert result.reason is not None and "notional" in result.reason


def test_the_spot_minimum_notional_lifts_a_tiny_size() -> None:
    minimums = BTC_SPOT.model_copy(update={"min_notional_usdt": Decimal("10")})
    result = reprice_trade(trade(entry="60000", stop="58800", desk="spot_paper"), minimums, RULES)
    assert result.qty is not None
    assert result.qty * Decimal("60000") >= Decimal("10")


def test_the_fee_gate_fails_on_a_tight_stop_and_fee_share_shows_it() -> None:
    result = reprice_trade(trade(stop="59800", exit_price="60300"), BTC_PERP, RULES)

    assert result.fee_gate_passes is False
    assert result.fee_share_of_r == pytest.approx(Decimal("0.33"), abs=Decimal("0.0001"))


def test_a_known_target_is_what_the_fee_gate_checks() -> None:
    near = reprice_trade(trade(take_profit="60300"), BTC_PERP, RULES)
    far = reprice_trade(trade(take_profit="62000"), BTC_PERP, RULES)
    assert near.fee_gate_passes is False  # 0.5% move < 8 x 0.11% round-trip fee
    assert far.fee_gate_passes is True


def test_a_trade_without_an_exit_price_gets_no_pnl_but_keeps_placeability() -> None:
    result = reprice_trade(trade(exit_price=None), BTC_PERP, RULES)
    assert result.placeable is True
    assert result.pnl_usdt is None
    assert result.r_multiple is None


def _reality(
    pnl: str | None, *, placeable: bool = True, fee_gate_passes: bool = True
) -> TradeReality:
    return TradeReality(
        placeable=placeable,
        reason=None if placeable else "too big",
        qty=Decimal("0.0002"),
        effective_risk_pct=Decimal("1"),
        fee_share_of_r=Decimal("0.1"),
        fee_gate_passes=fee_gate_passes,
        pnl_usdt=None if pnl is None else Decimal(pnl),
        r_multiple=None,
    )


def test_the_curve_applies_placeable_trades_in_close_order_and_skips_the_rest() -> None:
    a = trade(at=T0 + timedelta(days=2))
    b = trade(at=T0)
    c = trade(at=T0 + timedelta(days=1))
    d = trade(at=T0 + timedelta(days=3))
    curve = build_capital_curve(
        [
            (a, _reality("2")),
            (b, _reality("1.5")),
            (c, _reality("5", placeable=False)),
            (d, _reality(None)),
        ],
        RULES,
        start=T0,
    )

    assert curve.start_equity_usdt == Decimal("20")
    assert [p.equity_usdt for p in curve.points] == [
        Decimal("20"),
        Decimal("21.5"),
        Decimal("23.5"),
    ]
    assert curve.points[1].time == b.closed_at
    assert curve.trades_taken == 2
    assert curve.trades_skipped == 2
    assert curve.skips.unplaceable == 1
    assert curve.skips.unpriced == 1
    assert curve.stopped_at is None


def test_the_curve_stops_at_the_micro_drawdown_limit() -> None:
    first = trade(at=T0)
    second = trade(at=T0 + timedelta(days=1))
    third = trade(at=T0 + timedelta(days=2))
    curve = build_capital_curve(
        [
            (first, _reality("2")),  # 22, new peak
            (second, _reality("-7")),  # 15: (22 - 15) / 22 = 31.8% >= 30%
            (third, _reality("10")),  # never taken
        ],
        RULES,
        start=T0,
    )

    assert [p.equity_usdt for p in curve.points] == [Decimal("20"), Decimal("22"), Decimal("15")]
    assert curve.stopped_at == second.closed_at
    assert curve.trades_taken == 2
    assert curve.trades_skipped == 1
    assert curve.skips.after_drawdown_stop == 1


def test_a_trade_whose_fee_gate_fails_is_not_placed_on_the_curve() -> None:
    ok = trade(at=T0)
    gated = trade(at=T0 + timedelta(days=1))
    curve = build_capital_curve(
        [(ok, _reality("1")), (gated, _reality("5", fee_gate_passes=False))], RULES, start=T0
    )

    assert [p.equity_usdt for p in curve.points] == [Decimal("20"), Decimal("21")]
    assert curve.skips.fee_gate == 1
    assert curve.trades_skipped == 1


def test_trades_opened_after_the_daily_loss_limit_is_hit_are_skipped_that_utc_day() -> None:
    loser = trade(at=T0)  # opens Mon 08:00, closes 12:00, -1.3 >= 6% of 20 (1.2)
    same_day = trade(at=T0 + timedelta(hours=6))  # opens Mon 14:00, after the limit
    next_day = trade(at=T0 + timedelta(days=1))
    curve = build_capital_curve(
        [(loser, _reality("-1.3")), (same_day, _reality("1")), (next_day, _reality("0.5"))],
        RULES,
        start=T0,
    )

    assert [p.equity_usdt for p in curve.points] == [
        Decimal("20"),
        Decimal("18.7"),
        Decimal("19.2"),
    ]
    assert curve.skips.after_daily_stop == 1
    assert curve.trades_taken == 2


def test_a_trade_opened_before_the_loss_is_realised_is_not_blocked_by_it() -> None:
    loser = trade(at=T0)  # closes 12:00
    concurrent = trade(at=T0 + timedelta(hours=2))  # opened 10:00, before the loss closed
    curve = build_capital_curve(
        [(loser, _reality("-1.3")), (concurrent, _reality("1"))], RULES, start=T0
    )
    assert curve.trades_taken == 2
    assert curve.skips.after_daily_stop == 0


def test_trades_after_the_weekly_loss_limit_are_skipped_until_monday_utc() -> None:
    # 12% of 20 = 2.4; -1.0, -1.0, -0.5 on Mon-Wed never hit the 6% daily limit
    days = [
        (trade(at=T0), "-1.0"),
        (trade(at=T0 + timedelta(days=1)), "-1.0"),
        (trade(at=T0 + timedelta(days=2)), "-0.5"),
        (trade(at=T0 + timedelta(days=3)), "2"),  # Thursday: after the weekly stop
        (trade(at=T0 + timedelta(days=7)), "0.5"),  # next Monday 00:00 rolls the week
    ]
    curve = build_capital_curve([(t, _reality(p)) for t, p in days], RULES, start=T0)

    assert curve.skips.after_weekly_stop == 1
    assert curve.skips.after_daily_stop == 0
    assert curve.trades_taken == 4
    assert curve.points[-1].equity_usdt == Decimal("18.0")


def test_a_trade_opened_the_next_week_at_monday_midnight_is_not_blocked() -> None:
    sunday_loss = trade(at=T0 + timedelta(days=6, hours=-8))  # Sun 00:00 - opens, closes 04:00...
    monday = trade(at=T0 + timedelta(days=7, hours=-8))  # opens Mon 00:00
    curve = build_capital_curve(
        [(sunday_loss, _reality("-2.5")), (monday, _reality("1"))], RULES, start=T0
    )
    assert curve.skips.after_weekly_stop == 0
    assert curve.trades_taken == 2


def test_the_curve_model_text_says_what_is_and_is_not_modelled() -> None:
    text = curve_model_text(RULES)
    assert "$20" in text
    assert "daily and weekly loss stops" in text
    assert "no concurrency or group-risk limits" in text


def test_a_target_that_cannot_exist_makes_the_trade_unplaceable_not_an_error() -> None:
    short = trade(entry="100", stop="300", exit_price="90").model_copy(update={"side": Side.SELL})

    result = reprice_trade(short, BTC_PERP, RULES)

    assert result.placeable is False
    assert result.reason is not None and "target" in result.reason
