from datetime import UTC, datetime, timedelta
from decimal import Decimal

from desk.operations.application.crypto_executor import CryptoDecisionEntry, CryptoDecisionOutcome
from desk.operations.application.testnet_ledger import build_testnet_trades
from desk.shared.domain.primitives import Side
from desk.trading.domain.position_close import PositionClose

T0 = datetime(2026, 6, 1, 8, 0, 0, tzinfo=UTC)
STRAT = "crypto_trend_4h"


def entry(
    at: datetime,
    *,
    outcome: CryptoDecisionOutcome = "filled",
    reasons: tuple[str, ...] = (),
    side: Side = Side.BUY,
    symbol: str = "BTCUSDT",
    strategy: str = STRAT,
    price: str = "60000",
    stop: str = "59000",
    qty: str = "0.01",
    cid: str | None = None,
) -> CryptoDecisionEntry:
    return CryptoDecisionEntry(
        time=at,
        strategy=strategy,
        symbol=symbol,
        side=side,
        client_order_id=cid or f"cid-{symbol}-{at.isoformat()}-{outcome}",
        outcome=outcome,
        qty=Decimal(qty),
        entry_price=Decimal(price),
        stop_loss=Decimal(stop),
        bull_case="bull",
        bear_case="bear",
        reasons=reasons,
    )


def close(
    at: datetime,
    *,
    side: Side = Side.BUY,
    symbol: str = "BTCUSDT",
    opened: datetime | None = T0,
    entry_price: str = "60000",
    exit_price: str = "61000",
    qty: str = "0.01",
    pnl: str = "9.4",
    fees: str = "0.6",
) -> PositionClose:
    return PositionClose(
        symbol=symbol,
        side=side,
        opened_at=opened,
        closed_at=at,
        qty=Decimal(qty),
        entry_price=Decimal(entry_price),
        exit_price=Decimal(exit_price),
        pnl_usdt=Decimal(pnl),
        fees_usdt=Decimal(fees),
    )


def test_journal_close_row_and_exchange_close_make_one_priced_trade() -> None:
    opened = entry(T0 + timedelta(seconds=5))
    row = entry(
        T0 + timedelta(hours=4),
        reasons=("position_closed: opposite_signal",),
        price="61000",
    )
    exchange = close(T0 + timedelta(hours=4, seconds=3))

    build = build_testnet_trades([row, opened], [exchange])

    assert build.unresolved == 0
    assert build.open_trades == ()
    (trade,) = build.trades
    assert trade.desk == "testnet"
    assert trade.strategy == STRAT
    assert trade.symbol == "BTCUSDT"
    assert trade.side is Side.BUY
    assert trade.opened_at == T0 + timedelta(seconds=5)
    assert trade.closed_at == exchange.closed_at
    assert trade.entry_price == Decimal("60000")
    assert trade.initial_stop == Decimal("59000")
    assert trade.exit_price == Decimal("61000")
    assert trade.exit_reason == "strategy_exit"
    assert trade.qty == Decimal("0.01")
    assert trade.fees_usdt == Decimal("0.6")
    assert trade.pnl_usdt == Decimal("9.4")
    # risk = 1000 * 0.01 = 10 USDT; net pnl 9.4 -> 0.94 R
    assert trade.r_multiple == Decimal("0.9400")
    assert trade.source == "exchange"
    assert trade.regime is None


def test_an_exchange_stop_out_with_no_journal_row_is_found_and_labelled_stop() -> None:
    opened = entry(T0)
    stopped = close(T0 + timedelta(hours=2), exit_price="58990", pnl="-10.6", fees="0.6")

    (trade,) = build_testnet_trades([opened], [stopped]).trades

    assert trade.exit_reason == "stop"
    assert trade.r_multiple == Decimal("-1.0600")
    assert trade.source == "exchange"


def test_an_exit_at_the_tightened_stop_is_a_stop() -> None:
    opened = entry(T0)
    tightened = entry(
        T0 + timedelta(hours=4),
        reasons=("stop_tightened: 59000 -> 60500",),
        stop="60500",
    )
    hit = close(T0 + timedelta(hours=6), exit_price="60495", pnl="4", fees="0.6")

    (trade,) = build_testnet_trades([opened, tightened], [hit]).trades

    assert trade.exit_reason == "stop"
    assert trade.initial_stop == Decimal("59000")


def test_an_exit_in_the_middle_of_nowhere_is_unknown() -> None:
    (trade,) = build_testnet_trades(
        [entry(T0)], [close(T0 + timedelta(hours=1), exit_price="60400", pnl="3.4")]
    ).trades
    assert trade.exit_reason == "unknown"


def test_an_open_position_is_reported_open_not_as_a_trade() -> None:
    build = build_testnet_trades([entry(T0)], [])
    assert build.trades == ()
    assert build.unresolved == 0
    (open_trade,) = build.open_trades
    assert open_trade.strategy == STRAT
    assert open_trade.entry_price == Decimal("60000")
    assert open_trade.initial_stop == Decimal("59000")


def test_journal_close_row_alone_gives_an_estimated_trade_without_fees() -> None:
    opened = entry(T0)
    row = entry(T0 + timedelta(hours=4), reasons=("position_closed: time_stop",), price="59500")

    (trade,) = build_testnet_trades([opened, row], []).trades

    assert trade.source == "journal_estimate"
    assert trade.exit_reason == "time"
    assert trade.exit_price == Decimal("59500")
    assert trade.fees_usdt is None
    assert trade.pnl_usdt == Decimal("-5.00")  # -500 * 0.01
    assert trade.r_multiple == Decimal("-0.5000")


def test_a_later_open_proves_the_earlier_one_closed_even_without_data() -> None:
    first = entry(T0)
    second = entry(T0 + timedelta(hours=8), side=Side.SELL, price="59000", stop="60000")

    build = build_testnet_trades([first, second], [])

    assert build.trades == ()
    assert build.unresolved == 1
    assert [o.side for o in build.open_trades] == [Side.SELL]


def test_a_long_then_a_flip_to_short_match_their_own_closes() -> None:
    long_open = entry(T0)
    short_open = entry(
        T0 + timedelta(hours=8), side=Side.SELL, price="61000", stop="62000", qty="0.02"
    )
    long_close = close(T0 + timedelta(hours=6))
    short_close = close(
        T0 + timedelta(hours=12),
        side=Side.SELL,
        opened=T0 + timedelta(hours=8),
        entry_price="61000",
        exit_price="60000",
        qty="0.02",
        pnl="19.4",
    )

    build = build_testnet_trades([long_open, short_open], [short_close, long_close])

    assert [(t.side, t.pnl_usdt) for t in build.trades] == [
        (Side.BUY, Decimal("9.4")),
        (Side.SELL, Decimal("19.4")),
    ]
    assert build.open_trades == ()


def test_partial_closes_are_combined_into_one_trade() -> None:
    opened = entry(T0, qty="0.02")
    first = close(T0 + timedelta(hours=1), qty="0.01", exit_price="60500", pnl="4.7", fees="0.3")
    second = close(T0 + timedelta(hours=2), qty="0.01", exit_price="61500", pnl="14.7", fees="0.3")

    (trade,) = build_testnet_trades([opened], [first, second]).trades

    assert trade.qty == Decimal("0.02")
    assert trade.exit_price == Decimal("61000")  # quantity-weighted
    assert trade.pnl_usdt == Decimal("19.4")
    assert trade.fees_usdt == Decimal("0.6")
    assert trade.closed_at == T0 + timedelta(hours=2)
    assert trade.close_records == 2


def test_a_close_of_an_earlier_position_is_not_taken_as_this_trades_close() -> None:
    opened = entry(T0)
    old = close(T0 + timedelta(hours=1), opened=T0 - timedelta(days=2))

    build = build_testnet_trades([opened], [old])

    assert build.trades == ()
    assert len(build.open_trades) == 1


def test_each_exchange_close_is_used_once() -> None:
    first = entry(T0)
    second = entry(T0 + timedelta(hours=8))
    only = close(T0 + timedelta(hours=1))

    build = build_testnet_trades([first, second], [only])

    assert len(build.trades) == 1
    assert build.trades[0].opened_at == T0
    assert len(build.open_trades) == 1


def test_an_emergency_close_is_a_flatten_trade() -> None:
    opened = entry(T0, outcome="emergency_closed", reasons=("post-fill stop verification failed",))
    flat = close(T0 + timedelta(seconds=20), exit_price="59990", pnl="-0.2", fees="0.2")

    (trade,) = build_testnet_trades([opened], [flat]).trades

    assert trade.exit_reason == "flatten"
    assert trade.pnl_usdt == Decimal("-0.2")


def test_an_emergency_close_without_exchange_data_is_an_unpriced_trade() -> None:
    opened = entry(T0, outcome="emergency_closed")

    (trade,) = build_testnet_trades([opened], []).trades

    assert trade.exit_reason == "flatten"
    assert trade.source == "unpriced"
    assert trade.pnl_usdt is None
    assert trade.r_multiple is None


def test_unrelated_rows_are_ignored() -> None:
    rows = [
        entry(T0, outcome="rejected"),
        entry(T0, outcome="dry_run"),
        entry(T0, symbol="BTCUSDT_SPOT", outcome="filled"),
        entry(T0, reasons=("stop_tightened: 1 -> 2",)),
    ]
    build = build_testnet_trades(rows, [])
    assert build.trades == ()
    assert build.open_trades == ()


def test_another_strategys_close_row_does_not_name_the_reason() -> None:
    opened = entry(T0)
    other = entry(
        T0 + timedelta(hours=1),
        strategy="someone_else",
        reasons=("position_closed: time_stop",),
    )
    hit = close(T0 + timedelta(hours=2), exit_price="60400", pnl="3.4")

    (trade,) = build_testnet_trades([opened, other], [hit]).trades

    assert trade.source == "exchange"
    assert trade.exit_reason == "unknown"


def test_rebuilding_from_duplicated_sources_gives_the_same_ledger() -> None:
    opened = entry(T0, cid="one")
    hit = close(T0 + timedelta(hours=1), exit_price="58990", pnl="-10.6")

    once = build_testnet_trades([opened], [hit])
    again = build_testnet_trades([opened, opened], [hit, hit])

    assert again == once
    assert len(again.trades) == 1
