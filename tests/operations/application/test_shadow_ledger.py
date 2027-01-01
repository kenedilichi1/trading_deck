from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pandas as pd

from desk.market_data.domain.bar import Timeframe
from desk.operations.application.crypto_executor import CryptoDecisionEntry
from desk.operations.application.shadow_ledger import (
    StrategyShadowInfo,
    score_shadow_signals,
    shadow_signals_from_journal,
)
from desk.operations.domain.shadow_ledger import ShadowOutcome
from desk.shared.domain.primitives import Side

D = Decimal
BAR = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)  # the signal bar's open time
JOURNALED = BAR + timedelta(hours=1, minutes=1)
CID = "d-btcusd-20260601T0800-abc123"


def row(**kw: object) -> CryptoDecisionEntry:
    base: dict[str, object] = {
        "time": JOURNALED,
        "strategy": "s1",
        "symbol": "BTCUSDT_SPOT",
        "side": Side.BUY,
        "client_order_id": CID,
        "outcome": "rejected",
        "qty": D(0),
        "entry_price": D("100"),
        "stop_loss": D("99"),
        "bull_case": "b",
        "bear_case": "r",
        "reasons": ("fee_gate_failed: expected move 0.86% < 8x round-trip fee (3.20%)",),
        "take_profit": D("103"),
    }
    base.update(kw)
    return CryptoDecisionEntry(**base)


def signals(*rows: CryptoDecisionEntry) -> list:  # type: ignore[type-arg]
    return shadow_signals_from_journal(rows, [])


def test_a_rejected_row_with_entry_and_stop_is_a_signal_on_its_bar() -> None:
    (sig,) = signals(row())
    assert (sig.desk, sig.strategy, sig.symbol, sig.reason) == (
        "spot_paper",
        "s1",
        "BTCUSDT_SPOT",
        "fee_gate",
    )
    assert sig.bar_time == BAR and sig.take_profit == D("103")
    assert sig.entry_price == D("100") and sig.stop_loss == D("99")


def test_futures_symbols_are_the_testnet_desk() -> None:
    (sig,) = signals(row(symbol="BTCUSDT"))
    assert sig.desk == "testnet"


def test_rows_that_were_taken_or_have_no_usable_entry_are_not_signals() -> None:
    assert (
        signals(
            row(outcome="filled"),
            row(outcome="dry_run"),
            row(outcome="emergency_closed"),
            row(entry_price=D(0), stop_loss=D(0)),
            row(stop_loss=D("101")),  # stop on the wrong side
            row(side=Side.SELL, stop_loss=D("99")),
            row(client_order_id="seed-1"),  # no bar in the id
            row(symbol="EURUSD"),
        )
        == []
    )


def test_a_spot_short_is_not_a_signal() -> None:
    assert signals(row(side=Side.SELL, stop_loss=D("101"), reasons=("spot_long_only",))) == []


def test_duplicates_of_the_same_bar_and_reason_count_once_keeping_the_first() -> None:
    later = row(time=JOURNALED + timedelta(minutes=58))
    found = signals(later, row())  # the journal is read newest first
    assert len(found) == 1 and found[0].journaled_at == JOURNALED


def test_another_reason_another_bar_or_another_strategy_is_another_signal() -> None:
    found = signals(
        row(),
        row(reasons=("position_held_by:other",)),
        row(client_order_id="d-btcusd-20260601T0900-abc123"),
        row(strategy="s2"),
    )
    assert len(found) == 4
    assert {s.reason for s in found} == {"fee_gate", "held_by_owner"}


def test_the_first_reason_decides_the_attribution() -> None:
    (sig,) = signals(row(reasons=("position_held_by:x", "fee_gate_failed: y")))
    assert sig.reason == "held_by_owner"


# --- scoring -------------------------------------------------------------------------------


def frame(*bars: tuple[int, str, str, str]) -> pd.DataFrame:
    """Bars k hours after the signal bar: (k, high, low, close)."""
    idx = pd.DatetimeIndex([BAR + timedelta(hours=k) for k, *_ in bars], name="time", tz="UTC")
    data = {
        "bid_open": [float(c) for *_, c in bars],
        "bid_high": [float(h) for _, h, _, _ in bars],
        "bid_low": [float(lo) for _, _, lo, _ in bars],
        "bid_close": [float(c) for *_, c in bars],
        "ask_open": [float(c) for *_, c in bars],
        "ask_high": [float(h) for _, h, _, _ in bars],
        "ask_low": [float(lo) for _, _, lo, _ in bars],
        "ask_close": [float(c) for *_, c in bars],
        "volume": [1.0] * len(bars),
    }
    return pd.DataFrame(data, index=idx)


class MemoryCache:
    def __init__(self) -> None:
        self.data: dict[str, ShadowOutcome] = {}

    def get(self, key: str) -> ShadowOutcome | None:
        return self.data.get(key)

    def put(self, key: str, outcome: ShadowOutcome) -> None:
        self.data[key] = outcome


INFO = {"s1": StrategyShadowInfo(timeframe=Timeframe.H1, time_stop_bars=3)}


def run(
    bars: pd.DataFrame,
    *,
    cache: MemoryCache | None = None,
    sigs: list | None = None,  # type: ignore[type-arg]
    warnings: list[str] | None = None,
    info: dict[str, StrategyShadowInfo] | None = None,
) -> list:  # type: ignore[type-arg]
    calls: list[tuple[str, Timeframe]] = []

    def bars_for(symbol: str, tf: Timeframe, since: datetime) -> pd.DataFrame:
        calls.append((symbol, tf))
        return bars

    return score_shadow_signals(
        sigs if sigs is not None else signals(row()),
        strategies=INFO if info is None else info,
        bars_for=bars_for,
        fee_rate_for=lambda symbol: D("0.002"),
        min_reward_risk=D("1.5"),
        cache=cache,
        warnings=warnings if warnings is not None else [],
    )


def test_a_signal_is_scored_on_the_bars_after_it_net_of_the_desks_fee() -> None:
    (scored,) = run(frame((1, "100.5", "99.5", "100.2"), (2, "103.2", "100", "103")))
    out = scored.outcome
    assert out.exit_reason == "target" and out.gross_r == D("3")
    # fee 2 x 0.2% = 0.4% plus 2 x 5 bps = 0.5% of a price of 100 on R = 1 -> 0.5R
    assert out.cost_r == D("0.5") and out.net_r == D("2.5")


def test_a_signal_without_a_take_profit_uses_min_reward_risk() -> None:
    sigs = signals(row(take_profit=None))
    (scored,) = run(frame((1, "101.6", "100", "101.5")), sigs=sigs)
    assert scored.outcome.exit_reason == "target" and scored.outcome.gross_r == D("1.5")


def test_the_strategys_time_stop_sets_the_time_limit() -> None:
    bars = frame(*[(k, "100.4", "99.6", "100.2") for k in (1, 2, 3, 4)])
    (scored,) = run(bars)
    assert scored.outcome.exit_reason == "time" and scored.outcome.exit_time == BAR + timedelta(
        hours=3
    )


def test_a_strategy_without_a_time_stop_gets_24_bars() -> None:
    info = {"s1": StrategyShadowInfo(timeframe=Timeframe.H1)}
    bars = frame(*[(k, "100.4", "99.6", "100.2") for k in range(1, 25)])
    (scored,) = run(bars, info=info)
    assert scored.outcome.exit_reason == "time" and scored.outcome.exit_time == BAR + timedelta(
        hours=24
    )


def test_not_enough_bars_is_pending() -> None:
    (scored,) = run(frame((1, "100.4", "99.6", "100.2")))
    assert scored.outcome.status == "pending"


def test_no_stored_bars_is_pending() -> None:
    (scored,) = run(frame())
    assert scored.outcome.status == "pending"


def test_an_unknown_strategy_stays_pending_with_a_warning() -> None:
    warnings: list[str] = []
    (scored,) = run(frame((1, "99", "98", "98.5")), info={}, warnings=warnings)
    assert scored.outcome.status == "pending"
    assert any("s1" in w for w in warnings)


def test_resolved_outcomes_are_cached_and_reused() -> None:
    cache = MemoryCache()
    bars = frame((1, "100.5", "98.5", "99"))
    (first,) = run(bars, cache=cache)
    assert first.outcome.exit_reason == "stop" and len(cache.data) == 1
    (second,) = run(frame(), cache=cache)  # the bars are gone, the cached result is not
    assert second.outcome == first.outcome


def test_pending_outcomes_are_never_cached() -> None:
    cache = MemoryCache()
    run(frame((1, "100.4", "99.6", "100.2")), cache=cache)
    assert cache.data == {}


def test_a_changed_input_is_a_cache_miss() -> None:
    cache = MemoryCache()
    bars = frame((1, "100.5", "97.5", "98"))
    run(bars, cache=cache)
    run(bars, cache=cache, sigs=signals(row(stop_loss=D("98"))))
    assert len(cache.data) == 2


# --- lane, taken signals and holes ---------------------------------------------------------


def test_the_desk_comes_from_the_lane_the_row_was_written_in() -> None:
    (spot,) = signals(row(execution_mode="spot_paper"))
    assert spot.desk == "spot_paper"
    (dry,) = signals(row(execution_mode="dry_run"))  # a spot pair run as a dry run
    assert dry.desk == "testnet"
    (perp,) = signals(row(symbol="BTCUSDT", execution_mode="testnet"))
    assert perp.desk == "testnet"


def test_a_row_without_a_lane_falls_back_to_the_symbols_market() -> None:
    assert signals(row())[0].desk == "spot_paper"
    assert signals(row(symbol="BTCUSDT"))[0].desk == "testnet"


def test_a_rejection_that_was_taken_later_on_the_same_bar_is_not_a_signal() -> None:
    taken = row(outcome="filled", reasons=("risk_approved",))
    assert signals(row(), taken) == []
    dry = row(outcome="dry_run", reasons=("risk_approved",))
    assert signals(row(), dry) == []
    other_bar = row(outcome="filled", client_order_id="d-btcusd-20260601T0900-abc123")
    assert len(signals(row(), other_bar)) == 1


def _scored_with(bars: pd.DataFrame, **kw: object) -> tuple[list, list[str]]:  # type: ignore[type-arg]
    warnings: list[str] = []
    return run(bars, warnings=warnings, **kw), warnings  # type: ignore[arg-type]


def test_a_hole_inside_the_window_warns_and_the_result_is_not_cached() -> None:
    cache = MemoryCache()
    bars = frame((1, "100.4", "99.6", "100.2"), (3, "100.5", "98.5", "99"))  # bar 2 is missing
    (scored,), warnings = _scored_with(bars, cache=cache)
    assert scored.outcome.exit_reason == "stop"
    assert cache.data == {}
    assert any("missing" in w for w in warnings)


def test_a_complete_window_is_cached_without_a_warning() -> None:
    cache = MemoryCache()
    (_,), warnings = _scored_with(
        frame((1, "100.4", "99.6", "100.2"), (2, "100.5", "98.5", "99")), cache=cache
    )
    assert len(cache.data) == 1 and warnings == []


def test_a_missing_window_with_later_bars_warns_instead_of_staying_silently_pending() -> None:
    bars = frame((10, "100.4", "99.6", "100.2"))  # the strategy's 3 bar window is missing
    (scored,), warnings = _scored_with(bars)
    assert scored.outcome.status == "pending"
    assert any("missing" in w for w in warnings)
