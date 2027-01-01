from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from desk.trading.infrastructure.spot_paper_broker import (
    SpotPaperBroker,
    SpotPaperError,
)

T0 = datetime(2026, 5, 1, 10, 0, tzinfo=UTC)


def test_default_snapshot_starts_at_20_usdt_and_reset_works(tmp_path: Path) -> None:
    broker = SpotPaperBroker(tmp_path / "spot_paper.json", kill_switch_check=lambda: False)
    snap = broker.snapshot()
    assert snap.start_equity_usdt == Decimal("20.00")
    assert snap.cash_usdt == Decimal("20.00")
    assert snap.equity_usdt == Decimal("20.00")
    assert snap.realised_pnl_usdt == Decimal("0")
    assert snap.unrealised_pnl_usdt == Decimal("0")
    assert snap.total_fees_usdt == Decimal("0")
    assert snap.positions == ()
    assert snap.closed_trades == ()

    reset_snap = broker.reset(Decimal("50"))
    assert reset_snap.start_equity_usdt == Decimal("50")
    assert reset_snap.cash_usdt == Decimal("50")
    assert reset_snap.equity_usdt == Decimal("50")


def test_open_long_applies_slippage_and_fee_and_persists_across_restarts(tmp_path: Path) -> None:
    state_path = tmp_path / "spot_paper.json"
    broker = SpotPaperBroker(state_path, kill_switch_check=lambda: False)

    # Buy 0.1 SOL at $100 with 5 bps slippage -> fill at $100.05 -> notional $10.005
    # Entry fee at 0.2% = $0.02001 -> cash deducted = $10.02501 -> remaining cash = $9.97499
    pos = broker.open_long(
        symbol="SOLUSDT_SPOT",
        strategy="spot_trend_4h",
        qty=Decimal("0.1"),
        price=Decimal("100"),
        stop_loss=Decimal("95"),
        take_profit=Decimal("112"),
        fee_rate=Decimal("0.002"),
        slippage_bps=Decimal("5"),
        min_quote_amount=Decimal("3"),
        min_base_amount=Decimal("0.001"),
        is_explore=True,
        now=T0,
    )
    assert pos.symbol == "SOLUSDT_SPOT"
    assert pos.entry_price == Decimal("100.05")
    assert pos.entry_fee_usdt == Decimal("0.02001")
    assert pos.mfe_price == Decimal("100.05")
    assert pos.mae_price == Decimal("100.05")
    assert pos.is_explore is True

    # Reload from disk on fresh instance
    reloaded = SpotPaperBroker(state_path, kill_switch_check=lambda: False)
    snap = reloaded.snapshot({"SOLUSDT_SPOT": Decimal("105")})
    assert len(snap.positions) == 1
    assert snap.cash_usdt == Decimal("9.97499")
    # Market value = 0.1 * 105 = 10.50 -> equity = 20.47499
    assert snap.equity_usdt == Decimal("20.47499")
    assert snap.unrealised_pnl_usdt == Decimal("0.495")
    assert snap.total_fees_usdt == Decimal("0.02001")


def test_open_long_enforces_kill_switch_stop_spot_symbol_min_quote_and_cash(
    tmp_path: Path,
) -> None:
    killed_broker = SpotPaperBroker(tmp_path / "k.json", kill_switch_check=lambda: True)
    with pytest.raises(SpotPaperError, match="kill switch"):
        killed_broker.open_long(
            symbol="SOLUSDT_SPOT",
            strategy="s",
            qty=Decimal("0.1"),
            price=Decimal("100"),
            stop_loss=Decimal("95"),
            take_profit=Decimal("110"),
            now=T0,
        )

    broker = SpotPaperBroker(tmp_path / "p.json", kill_switch_check=lambda: False)

    # Non-spot symbol rejected
    with pytest.raises(SpotPaperError, match="spot"):
        broker.open_long(
            symbol="SOLUSDT",
            strategy="s",
            qty=Decimal("1"),
            price=Decimal("100"),
            stop_loss=Decimal("95"),
            take_profit=Decimal("110"),
            now=T0,
        )

    # Missing/invalid stop-loss (Rule 5): stop >= fill_price or <= 0
    for bad_stop in (Decimal("0"), Decimal("-5"), Decimal("100.05"), Decimal("105")):
        with pytest.raises(SpotPaperError, match="stop"):
            broker.open_long(
                symbol="SOLUSDT_SPOT",
                strategy="s",
                qty=Decimal("0.1"),
                price=Decimal("100"),
                stop_loss=bad_stop,
                take_profit=Decimal("110"),
                now=T0,
            )

    # Below min_quote_amount ($2.00 < $3.00)
    with pytest.raises(SpotPaperError, match="min_quote_amount"):
        broker.open_long(
            symbol="SOLUSDT_SPOT",
            strategy="s",
            qty=Decimal("0.02"),
            price=Decimal("100"),
            stop_loss=Decimal("95"),
            take_profit=Decimal("110"),
            min_quote_amount=Decimal("3"),
            now=T0,
        )

    # Below min_base_amount
    with pytest.raises(SpotPaperError, match="min_base_amount"):
        broker.open_long(
            symbol="BTCUSDT_SPOT",
            strategy="s",
            qty=Decimal("0.00005"),
            price=Decimal("100000"),
            stop_loss=Decimal("95000"),
            take_profit=Decimal("110000"),
            min_base_amount=Decimal("0.0001"),
            now=T0,
        )

    # Cash exhaustion (zero leverage: 0.20 SOL * $100.05 = $20.01 > $20 cash)
    with pytest.raises(SpotPaperError, match="cash"):
        broker.open_long(
            symbol="SOLUSDT_SPOT",
            strategy="s",
            qty=Decimal("0.2"),
            price=Decimal("100"),
            stop_loss=Decimal("95"),
            take_profit=Decimal("110"),
            now=T0,
        )


def test_mark_to_market_tracks_mfe_mae_and_auto_closes_on_take_profit_and_stop_loss(
    tmp_path: Path,
) -> None:
    broker = SpotPaperBroker(tmp_path / "mtm.json", kill_switch_check=lambda: False)

    # Zero slippage & fee here to verify exact R-multiple, MFE_R, MAE_R math cleanly
    # Entry = 100, stop = 90 (risk = 10/unit, total risk = 1.0 USDT on 0.1 qty), TP = 120 (+2R)
    broker.open_long(
        symbol="SOLUSDT_SPOT",
        strategy="spot_trend_4h",
        qty=Decimal("0.1"),
        price=Decimal("100"),
        stop_loss=Decimal("90"),
        take_profit=Decimal("120"),
        fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
        now=T0,
    )

    # Price dips to 95 (-0.5R MAE), then rallies to 110 (+1.0R MFE)
    snap1 = broker.mark_to_market(
        {"SOLUSDT_SPOT": Decimal("95")},
        now=T0 + timedelta(minutes=30),
        fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
    )
    assert len(snap1.positions) == 1
    assert snap1.positions[0].mae_price == Decimal("95")
    assert snap1.positions[0].mfe_price == Decimal("100")

    snap2 = broker.mark_to_market(
        {"SOLUSDT_SPOT": Decimal("110")},
        now=T0 + timedelta(hours=1),
        fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
    )
    assert snap2.positions[0].mfe_price == Decimal("110")
    assert snap2.positions[0].mae_price == Decimal("95")

    # Price hits TP = 120 -> auto-closes with +2.0R, MFE_R = 2.0, MAE_R = -0.5, holding 7200s
    snap3 = broker.mark_to_market(
        {"SOLUSDT_SPOT": Decimal("120")},
        now=T0 + timedelta(hours=2),
        fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
    )
    assert snap3.positions == ()
    assert len(snap3.closed_trades) == 1
    trade = snap3.closed_trades[0]
    assert trade.exit_reason == "take_profit"
    assert trade.net_pnl_usdt == Decimal("2.0")
    assert trade.r_multiple == Decimal("2")
    assert trade.mfe_r == Decimal("2")
    assert trade.mae_r == Decimal("-0.5")
    assert trade.holding_seconds == 7200
    assert snap3.cash_usdt == Decimal("22.0")
    assert snap3.equity_usdt == Decimal("22.0")

    # Second trade hits stop-loss with real 0.2% fees & 5 bps slippage
    broker.open_long(
        symbol="ETHUSDT_SPOT",
        strategy="spot_trend_4h",
        qty=Decimal("0.005"),
        price=Decimal("2000"),
        stop_loss=Decimal("1900"),
        take_profit=Decimal("2300"),
        fee_rate=Decimal("0.002"),
        slippage_bps=Decimal("5"),
        now=T0 + timedelta(hours=3),
    )
    snap4 = broker.mark_to_market(
        {"ETHUSDT_SPOT": Decimal("1890")},
        now=T0 + timedelta(hours=4),
        fee_rate=Decimal("0.002"),
        slippage_bps=Decimal("5"),
    )
    assert snap4.positions == ()
    assert len(snap4.closed_trades) == 2
    sl_trade = snap4.closed_trades[1]
    assert sl_trade.exit_reason == "stop_loss"
    assert sl_trade.fees_usdt > Decimal("0")
    assert sl_trade.net_pnl_usdt < Decimal("0")
    assert sl_trade.r_multiple < Decimal("-1")


def test_manual_close_allowed_when_kill_switch_engaged_and_corrupt_json_fails_closed(
    tmp_path: Path,
) -> None:
    killed = False
    state_path = tmp_path / "manual.json"
    broker = SpotPaperBroker(state_path, kill_switch_check=lambda: killed)
    broker.open_long(
        symbol="SOLUSDT_SPOT",
        strategy="s",
        qty=Decimal("0.1"),
        price=Decimal("100"),
        stop_loss=Decimal("90"),
        take_profit=None,
        now=T0,
    )

    killed = True
    closed = broker.close_position(
        "SOLUSDT_SPOT",
        exit_price=Decimal("105"),
        now=T0 + timedelta(minutes=15),
        reason="manual_close",
    )
    assert closed.exit_reason == "manual_close"
    assert broker.snapshot().positions == ()

    # Corrupt JSON fails closed
    state_path.write_text("{corrupt json", encoding="utf-8")
    with pytest.raises(SpotPaperError, match="Corrupt"):
        broker.snapshot()


def test_peak_equity_persists_across_growth_and_drawdown_restarts(tmp_path: Path) -> None:
    state_path = tmp_path / "peak.json"
    broker = SpotPaperBroker(state_path, kill_switch_check=lambda: False)
    assert broker.snapshot().peak_equity_usdt == Decimal("20.00")

    # Open 0.1 SOL at $100 (zero fee/slippage) -> cash=$10, equity=$20
    broker.open_long(
        symbol="SOLUSDT_SPOT",
        strategy="spot_trend_4h",
        qty=Decimal("0.1"),
        price=Decimal("100"),
        stop_loss=Decimal("80"),
        take_profit=None,
        fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
        now=T0,
    )

    # Price rallies to $200 -> equity = $10 + $20 = $30 -> peak rises to $30 and persists!
    snap_high = broker.mark_to_market(
        {"SOLUSDT_SPOT": Decimal("200")},
        now=T0 + timedelta(hours=1),
        fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
    )
    assert snap_high.equity_usdt == Decimal("30.00")
    assert snap_high.peak_equity_usdt == Decimal("30.00")

    # Restart broker and close at $160 -> equity = $10 + $16 = $26 -> peak MUST stay $30!
    restarted = SpotPaperBroker(state_path, kill_switch_check=lambda: False)
    restarted.close_position(
        "SOLUSDT_SPOT",
        exit_price=Decimal("160"),
        now=T0 + timedelta(hours=2),
        fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    restarted2 = SpotPaperBroker(state_path, kill_switch_check=lambda: False)
    snap_dd = restarted2.snapshot()
    assert snap_dd.equity_usdt == Decimal("26.00")
    assert snap_dd.peak_equity_usdt == Decimal("30.00")


def test_corrupt_position_with_stop_equal_to_entry_fails_closed_on_load(tmp_path: Path) -> None:
    import json

    state_path = tmp_path / "corrupt_stop.json"
    state_path.write_text(
        json.dumps(
            {
                "start_equity_usdt": "20.00",
                "cash_usdt": "10.00",
                "positions": [
                    {
                        "position_id": "sp-bad1",
                        "symbol": "SOLUSDT_SPOT",
                        "strategy": "s",
                        "opened_at": T0.isoformat(),
                        "qty": "0.1",
                        "entry_price": "100",
                        "stop_loss": "100",
                        "take_profit": None,
                        "entry_fee_usdt": "0",
                        "mfe_price": "100",
                        "mae_price": "100",
                        "is_explore": False,
                    }
                ],
                "closed_trades": [],
            }
        ),
        encoding="utf-8",
    )
    broker = SpotPaperBroker(state_path, kill_switch_check=lambda: False)
    with pytest.raises(SpotPaperError, match="Corrupt"):
        broker.snapshot()


def test_apply_cashflow_deposit_withdrawal_and_insufficient_cash(tmp_path: Path) -> None:
    state_path = tmp_path / "cf.json"
    broker = SpotPaperBroker(state_path, kill_switch_check=lambda: False)

    # Deposit $10 onto $20 start -> equity_before=$20, new cash/equity/peak=$30
    eq_before, snap_dep = broker.apply_cashflow(kind="deposit", amount_usdt=Decimal("10"))
    assert eq_before == Decimal("20.00")
    assert snap_dep.cash_usdt == Decimal("30.00")
    assert snap_dep.equity_usdt == Decimal("30.00")
    assert snap_dep.peak_equity_usdt == Decimal("30.00")

    # Withdraw $5 -> equity_before=$30, new cash/equity=$25, peak adjusted to $25
    eq_before2, snap_wd = broker.apply_cashflow(kind="withdrawal", amount_usdt=Decimal("5"))
    assert eq_before2 == Decimal("30.00")
    assert snap_wd.cash_usdt == Decimal("25.00")
    assert snap_wd.equity_usdt == Decimal("25.00")
    assert snap_wd.peak_equity_usdt == Decimal("25.00")

    # Refuses withdrawal exceeding available cash
    with pytest.raises(SpotPaperError, match="insufficient available cash"):
        broker.apply_cashflow(kind="withdrawal", amount_usdt=Decimal("26"))
    # State unchanged after refused withdrawal
    assert SpotPaperBroker(state_path, kill_switch_check=lambda: False).snapshot().cash_usdt == (
        Decimal("25.00")
    )


def test_read_snapshot_never_writes_the_state_file_even_when_a_new_peak_is_seen(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "spot_paper.json"
    broker = SpotPaperBroker(state_path, kill_switch_check=lambda: False)
    broker.open_long(
        symbol="SOLUSDT_SPOT",
        strategy="spot_trend_4h",
        qty=Decimal("0.1"),
        price=Decimal("100"),
        stop_loss=Decimal("95"),
        take_profit=Decimal("112"),
        fee_rate=Decimal("0.002"),
        slippage_bps=Decimal("5"),
        min_quote_amount=Decimal("3"),
        min_base_amount=Decimal("0.001"),
        is_explore=False,
        now=T0,
    )
    before = state_path.read_bytes()
    marks = {"SOLUSDT_SPOT": Decimal("150")}

    snap = broker.read_snapshot(marks)

    assert state_path.read_bytes() == before
    assert snap.peak_equity_usdt > Decimal("20")  # the new peak is reported, not stored
    assert [p.symbol for p in snap.positions] == ["SOLUSDT_SPOT"]


def test_read_snapshot_of_a_missing_file_does_not_create_it(tmp_path: Path) -> None:
    state_path = tmp_path / "none" / "spot_paper.json"
    snap = SpotPaperBroker(state_path, kill_switch_check=lambda: False).read_snapshot()
    assert snap.positions == ()
    assert not state_path.exists()
