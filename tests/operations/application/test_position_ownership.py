from datetime import UTC, datetime, timedelta
from decimal import Decimal

from desk.operations.application.crypto_executor import CryptoDecisionEntry, CryptoDecisionOutcome
from desk.operations.application.position_ownership import (
    has_loss_side_stop,
    latest_opening_entry,
    ownership_skip_reason,
    position_owner_entry,
    strategy_open_risk,
)
from desk.risk.domain.crypto_policy import CryptoOpenPosition
from desk.shared.domain.primitives import Side
from desk.trading.application.crypto_ports import CryptoOpenPosition as BrokerPosition

T0 = datetime(2026, 3, 20, 8, 0, tzinfo=UTC)
TESTNET: tuple[CryptoDecisionOutcome, ...] = ("filled",)
DRY: tuple[CryptoDecisionOutcome, ...] = ("dry_run", "filled")


def entry(
    strategy: str,
    minutes: int,
    *,
    symbol: str = "BTCUSDT",
    side: Side = Side.BUY,
    outcome: CryptoDecisionOutcome = "filled",
    reasons: tuple[str, ...] = (),
) -> CryptoDecisionEntry:
    return CryptoDecisionEntry(
        time=T0 + timedelta(minutes=minutes),
        strategy=strategy,
        symbol=symbol,
        side=side,
        client_order_id=f"{strategy}-{minutes}",
        outcome=outcome,
        qty=Decimal("0.01"),
        entry_price=Decimal("70000"),
        stop_loss=Decimal("68000"),
        bull_case="bull",
        bear_case="bear",
        reasons=reasons,
    )


def test_the_latest_opening_fill_wins_over_an_older_one() -> None:
    entries = [entry("a", 0), entry("b", 60)]
    found = latest_opening_entry(entries, symbol="BTCUSDT", outcomes=TESTNET)
    assert found is not None and found.strategy == "b"


def test_latest_is_by_time_not_by_file_order() -> None:
    entries = [entry("b", 60), entry("a", 0)]
    found = latest_opening_entry(entries, symbol="BTCUSDT", outcomes=TESTNET)
    assert found is not None and found.strategy == "b"


def test_on_equal_times_the_first_listed_entry_wins_as_the_journal_lists_newest_first() -> None:
    entries = [entry("newer_line", 60), entry("older_line", 60)]
    found = latest_opening_entry(entries, symbol="BTCUSDT", outcomes=TESTNET)
    assert found is not None and found.strategy == "newer_line"


def test_management_rejected_and_other_symbol_entries_are_not_opening_fills() -> None:
    entries = [
        entry("a", 0),
        entry("b", 10, reasons=("position_closed: strategy_exit",)),
        entry("c", 20, reasons=("stop_tightened: 1 -> 2",)),
        entry("d", 30, outcome="rejected", reasons=("invalid_entry_price",)),
        entry("e", 40, outcome="emergency_closed"),
        entry("f", 50, symbol="ETHUSDT"),
        entry("g", 60, outcome="dry_run"),
    ]
    found = latest_opening_entry(entries, symbol="BTCUSDT", outcomes=TESTNET)
    assert found is not None and found.strategy == "a"


def test_dry_run_outcomes_count_only_when_asked() -> None:
    entries = [entry("a", 0), entry("g", 60, outcome="dry_run")]
    found = latest_opening_entry(entries, symbol="BTCUSDT", outcomes=DRY)
    assert found is not None and found.strategy == "g"
    dry_close = [entry("a", 0), entry("g", 60, outcome="dry_run", reasons=("dry_run_close: x",))]
    closed = latest_opening_entry(dry_close, symbol="BTCUSDT", outcomes=DRY)
    assert closed is not None and closed.strategy == "a"


def test_no_opening_fill_means_no_entry() -> None:
    assert latest_opening_entry([], symbol="BTCUSDT", outcomes=TESTNET) is None
    only_rejected = [entry("a", 0, outcome="rejected")]
    assert latest_opening_entry(only_rejected, symbol="BTCUSDT", outcomes=TESTNET) is None


def test_owner_entry_needs_the_latest_fill_to_match_the_position_side() -> None:
    entries = [entry("a", 0, side=Side.BUY), entry("b", 60, side=Side.SELL)]
    sell = position_owner_entry(entries, symbol="BTCUSDT", side=Side.SELL, outcomes=TESTNET)
    assert sell is not None and sell.strategy == "b"
    # a long is open but the newest fill was a short: the long's opener is not known
    assert position_owner_entry(entries, symbol="BTCUSDT", side=Side.BUY, outcomes=TESTNET) is None


def test_skip_reason_is_none_for_the_owner_and_names_the_holder_otherwise() -> None:
    assert ownership_skip_reason("crypto_trend_4h", "crypto_trend_4h") is None
    assert ownership_skip_reason("crypto_trend_4h", "crypto_range_1h") == (
        "position_held_by:crypto_trend_4h"
    )
    assert ownership_skip_reason(None, "crypto_range_1h") == "position_owner_unknown"
    assert ownership_skip_reason("", "crypto_range_1h") == "position_owner_unknown"


def test_has_loss_side_stop_needs_a_stop_on_the_losing_side_of_the_entry() -> None:
    entry = Decimal("70000")
    assert has_loss_side_stop(Side.BUY, entry, Decimal("68000"))
    assert has_loss_side_stop(Side.SELL, entry, Decimal("72000"))
    assert not has_loss_side_stop(Side.BUY, entry, None)
    assert not has_loss_side_stop(Side.BUY, entry, Decimal("72000"))  # wrong side
    assert not has_loss_side_stop(Side.SELL, entry, Decimal("68000"))
    assert not has_loss_side_stop(Side.BUY, entry, Decimal("0"))
    assert not has_loss_side_stop(Side.BUY, entry, entry)


def open_position(symbol: str, risk: str) -> CryptoOpenPosition:
    return CryptoOpenPosition(
        symbol=symbol, side=Side.BUY, qty=Decimal("0.1"), risk_amount=Decimal(risk)
    )


def test_strategy_open_risk_sums_only_the_positions_the_strategy_owns() -> None:
    positions = [
        open_position("BTCUSDT", "30"),
        open_position("ETHUSDT", "12.5"),
        open_position("SOLUSDT", "7"),
    ]
    owners = {"BTCUSDT": "a", "ETHUSDT": "a", "SOLUSDT": "b"}
    assert strategy_open_risk(positions, owners, "a") == Decimal("42.5")
    assert strategy_open_risk(positions, owners, "b") == Decimal("7")
    assert strategy_open_risk(positions, owners, "c") == Decimal(0)


def test_a_position_with_an_unknown_owner_counts_for_nobody() -> None:
    positions = [open_position("BTCUSDT", "30")]
    assert strategy_open_risk(positions, {"BTCUSDT": None}, "a") == Decimal(0)
    assert strategy_open_risk(positions, {}, "a") == Decimal(0)


def _pos(symbol: str, side: Side, stop: str | None, avg: str = "100") -> BrokerPosition:
    return BrokerPosition(
        symbol=symbol,
        side=side,
        qty=Decimal("1"),
        avg_price=Decimal(avg),
        stop_loss=None if stop is None else Decimal(stop),
        unrealised_pnl=Decimal(0),
    )


def test_positions_missing_stop_names_every_unprotected_symbol_once() -> None:
    from desk.operations.application.position_ownership import positions_missing_stop

    positions = (
        _pos("BTCUSDT", Side.BUY, "90"),  # protected long
        _pos("SOLUSDT", Side.BUY, None),  # no stop
        _pos("XRPUSDT", Side.SELL, "90"),  # a short stop below entry is on the wrong side
        _pos("ETHUSDT", Side.SELL, "110"),  # protected short
        _pos("DOGEUSDT", Side.BUY, "100"),  # stop at the entry is not a loss-side stop
    )
    assert positions_missing_stop(positions) == ("SOLUSDT", "XRPUSDT", "DOGEUSDT")
    assert positions_missing_stop(()) == ()
