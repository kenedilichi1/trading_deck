"""The bar-by-bar engine against hand-crafted bars and scripted blocks.

Unless a test says otherwise: EURUSD, hourly bars, ask = bid + 1 pip, slippage 0.2 pip
(0.00002), commission 3.5 USD per side per lot, 10,000 USD equity risking 0.5% (50 USD).
A 20-pip stop then sizes 25,000 units and costs 0.875 USD commission per side.
"""

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import numpy as np
import pandas as pd
import pytest

from desk.market_data.domain.instrument import INSTRUMENTS, Instrument
from desk.research.domain.config import BacktestConfig, CostModel
from desk.research.domain.engine import run_backtest
from desk.research.domain.result import BacktestResult, Trade
from desk.research.domain.sizing import UnsupportedConversion
from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import (
    NO_CHANGE,
    EntryTrigger,
    ExitInstruction,
    ExitRule,
    Filter,
    MarketContext,
    StopRule,
    TradeState,
)
from desk.strategies.domain.spec import Strategy, StrategySpec
from tests.bar_fixtures import bars_from_ohlc, random_walk_bars
from tests.fake_blocks import (
    DistanceStop,
    LevelStop,
    ScriptedEntry,
    ScriptedExit,
    ScriptedFilter,
    SmaCrossEntry,
    no_change,
)

EURUSD = INSTRUMENTS["EURUSD"]
FLAT = (1.1000, 1.1010, 1.0990, 1.1000)
UP = (1.1000, 1.1030, 1.0995, 1.1020)  # a quiet bar that closes up
STOP_20 = DistanceStop(0.0020)

Row = tuple[float, float, float, float]


def make_strategy(
    entry: EntryTrigger,
    stop: StopRule = STOP_20,
    exits: Sequence[ExitRule] = (ScriptedExit(no_change),),
    filters: Sequence[Filter] = (),
    direction: str = "both",
    exit_names: Sequence[str] | None = None,
) -> Strategy:
    names = exit_names or [f"exit_{k}" for k in range(len(exits))]
    spec = StrategySpec.model_validate(
        {
            "name": "scripted",
            "version": 1,
            "source": "test",
            "pairs": ["EURUSD"],
            "timeframe": "H1",
            "direction": direction,
            "entry": {"block": "entry"},
            "filters": [{"block": f"filter_{k}"} for k in range(len(filters))],
            "stop": {"block": "stop"},
            "exits": [{"block": n} for n in names],
            "tunable": {"entry.params.x": [1, 2]},
        }
    )
    return Strategy(spec=spec, entry=entry, filters=tuple(filters), stop=stop, exits=tuple(exits))


def run(
    rows: Sequence[Row],
    entry: EntryTrigger,
    *,
    config: BacktestConfig | None = None,
    instrument: Instrument = EURUSD,
    spread: float = 0.0001,
    **strategy_args: object,
) -> tuple[BacktestResult, pd.DataFrame]:
    bars = bars_from_ohlc(rows, spread=spread)
    strategy = make_strategy(entry, **strategy_args)  # type: ignore[arg-type]
    return run_backtest(strategy, bars, instrument, config or BacktestConfig()), bars


def long_at(*i: int) -> ScriptedEntry:
    return ScriptedEntry(long_at=frozenset(i))


def short_at(*i: int) -> ScriptedEntry:
    return ScriptedEntry(short_at=frozenset(i))


def every_close(instruction: ExitInstruction) -> ScriptedExit:
    return ScriptedExit(lambda i, trade: instruction)


def only_trade(result: BacktestResult) -> Trade:
    assert len(result.trades) == 1, result.trades
    return result.trades[0]


# --- entries, stops and costs to the cent -------------------------------------------------


def test_long_entry_fills_at_next_ask_open_plus_slippage_and_stops_out() -> None:
    result, bars = run([FLAT, UP, (1.1020, 1.1025, 1.0970, 1.0980)], long_at(0))
    trade = only_trade(result)
    assert trade.side is Side.BUY
    assert trade.signal_time == bars.index[0]
    assert trade.entry_time == bars.index[1]  # the next bar's open, never the signal bar
    assert trade.entry_price == pytest.approx(1.10012)  # ask 1.1001 + 0.2 pip
    assert trade.initial_stop == pytest.approx(1.09812)
    assert trade.units == 25_000
    assert trade.exit_time == bars.index[2]
    assert trade.exit_reason == "stop"
    assert trade.exit_price == pytest.approx(1.09810)  # stop - 0.2 pip
    assert trade.commission == pytest.approx(1.75)
    # (1.09810 - 1.10012) * 25,000 = -50.50, less 1.75 commission.
    assert trade.pnl == pytest.approx(-52.25, abs=0.005)
    assert trade.r_multiple == pytest.approx(-52.25 / 50)


def test_equity_is_marked_to_market_at_each_close() -> None:
    result, bars = run([FLAT, UP, (1.1020, 1.1025, 1.0970, 1.0980)], long_at(0))
    # Start, bar 0 (flat), bar 1 (open: 10,000 - 0.875 + (1.1020 - 1.10012) * 25,000), bar 2.
    assert list(result.equity.round(4)) == [10_000, 10_000, 10_046.125, 9_947.75]
    assert result.equity.index[0] == bars.index[0]
    assert list(result.equity.index[1:]) == [t + pd.Timedelta(hours=1) for t in bars.index]
    assert list(result.in_market) == [False, True, True]


def test_short_entry_fills_at_next_bid_open_minus_slippage_and_hits_target() -> None:
    rows = [FLAT, (1.1000, 1.1010, 1.0980, 1.0990), (1.0990, 1.0995, 1.0940, 1.0945)]
    result, _ = run(rows, short_at(0), exits=[every_close(ExitInstruction(target=1.0950))])
    trade = only_trade(result)
    assert trade.side is Side.SELL
    assert trade.entry_price == pytest.approx(1.09998)  # bid 1.1000 - 0.2 pip
    assert trade.initial_stop == pytest.approx(1.10198)
    assert trade.exit_reason == "target"
    assert trade.exit_price == pytest.approx(1.0950)  # ask low 1.0941 reached it; no slippage
    # (1.09998 - 1.0950) * 25,000 = 124.50, less 1.75.
    assert trade.pnl == pytest.approx(122.75, abs=0.005)
    assert trade.r_multiple == pytest.approx(122.75 / 50)


def test_round_trip_costs_spread_slippage_and_commission_to_the_cent() -> None:
    close_next = every_close(ExitInstruction(close=True, reason="out"))
    result, _ = run([FLAT, FLAT, FLAT], long_at(0), exits=[close_next])
    trade = only_trade(result)
    # Spread 1 pip (2.50) + slippage 2 x 0.2 pip (1.00) + commission 2 x 0.875 (1.75).
    assert trade.pnl == pytest.approx(-5.25, abs=0.005)
    assert result.metrics.net_pnl == pytest.approx(-5.25, abs=0.005)


def test_costs_come_from_the_config() -> None:
    close_next = every_close(ExitInstruction(close=True, reason="out"))
    config = BacktestConfig(costs=CostModel(commission_per_lot=7.0, slippage_pips=0.0))
    result, _ = run([FLAT, FLAT, FLAT], long_at(0), exits=[close_next], config=config)
    trade = only_trade(result)
    assert trade.entry_price == pytest.approx(1.1001)
    assert trade.commission == pytest.approx(3.5)
    assert trade.pnl == pytest.approx(-2.5 - 3.5, abs=0.005)


# --- intrabar order: gap, stop, target ------------------------------------------------------


def test_gap_through_a_long_stop_exits_at_the_open_less_slippage() -> None:
    result, _ = run([FLAT, UP, (1.0970, 1.0975, 1.0950, 1.0960)], long_at(0))
    trade = only_trade(result)
    assert trade.exit_reason == "stop_gap"
    assert trade.exit_price == pytest.approx(1.09698)


def test_gap_through_a_short_stop_exits_at_the_ask_open_plus_slippage() -> None:
    rows = [FLAT, (1.1000, 1.1010, 1.0980, 1.0990), (1.1030, 1.1040, 1.1025, 1.1035)]
    result, _ = run(rows, short_at(0))
    trade = only_trade(result)
    assert trade.exit_reason == "stop_gap"
    assert trade.exit_price == pytest.approx(1.10312)  # ask open 1.1031 + 0.2 pip


def test_no_gap_check_on_the_entry_bar() -> None:
    # Stop 1.1 pip under the 1.10012 fill is above the 1.1000 bid open: the entry bar can
    # only stop out at the stop, not at the open.
    result, _ = run(
        [FLAT, (1.1000, 1.1010, 1.0995, 1.1005)], long_at(0), stop=DistanceStop(0.00011)
    )
    trade = only_trade(result)
    assert trade.exit_reason == "stop"
    assert trade.exit_price == pytest.approx(1.10001 - 0.00002)
    assert trade.exit_time == trade.entry_time


def test_stop_and_target_in_one_bar_assumes_the_stop_first() -> None:
    rows = [FLAT, UP, (1.1020, 1.1050, 1.0970, 1.1000)]
    result, _ = run(rows, long_at(0), exits=[every_close(ExitInstruction(target=1.1040))])
    assert only_trade(result).exit_reason == "stop"


@pytest.mark.parametrize(
    ("entry", "next_bar", "target", "expected_open"),
    [
        (long_at(0), (1.1060, 1.1070, 1.1050, 1.1065), 1.1040, 1.1060),
        (short_at(0), (1.0950, 1.0960, 1.0940, 1.0955), 1.0980, 1.0951),
    ],
)
def test_a_gap_through_the_target_fills_at_the_target_not_the_better_open(
    entry: ScriptedEntry, next_bar: Row, target: float, expected_open: float
) -> None:
    # Conservative (M1-DESIGN.md): the better open price is ignored.
    rows = [FLAT, (1.1000, 1.1010, 1.0995, 1.1000), next_bar]
    result, _ = run(rows, entry, exits=[every_close(ExitInstruction(target=target))])
    trade = only_trade(result)
    assert trade.exit_reason == "target"
    assert trade.exit_price == pytest.approx(target)
    assert trade.exit_price != pytest.approx(expected_open)


def test_target_alone_fills_at_the_target() -> None:
    rows = [FLAT, UP, (1.1020, 1.1050, 1.1000, 1.1045)]
    result, _ = run(rows, long_at(0), exits=[every_close(ExitInstruction(target=1.1040))])
    trade = only_trade(result)
    assert trade.exit_reason == "target"
    assert trade.exit_price == pytest.approx(1.1040)


def test_a_target_set_at_the_close_applies_from_the_next_bar_only() -> None:
    # The entry bar's high passes the target the exit will propose at that bar's close.
    rows = [FLAT, (1.1000, 1.1050, 1.0995, 1.1020), FLAT]
    result, _ = run(rows, long_at(0), exits=[every_close(ExitInstruction(target=1.1040))])
    assert only_trade(result).exit_reason == "end_of_data"


# --- exit instructions at the close --------------------------------------------------------


def test_stops_only_tighten() -> None:
    seen: list[tuple[int, float, float]] = []
    proposals = {1: 1.0990, 2: 1.0950}

    def trail(i: int, trade: TradeState) -> ExitInstruction:
        seen.append((i, trade.stop, trade.best_price))
        return ExitInstruction(stop=proposals.get(i))

    rows = [FLAT, UP, (1.1020, 1.1030, 1.0995, 1.1010), (1.1010, 1.1015, 1.0985, 1.0990)]
    result, _ = run(rows, long_at(0), exits=[ScriptedExit(trail)])
    assert [i for i, _, _ in seen] == [1, 2]
    assert [stop for _, stop, _ in seen] == pytest.approx([1.09812, 1.0990])  # 1.0950 ignored
    assert [best for _, _, best in seen] == pytest.approx([1.1030, 1.1030])
    trade = only_trade(result)
    assert trade.exit_reason == "stop"
    assert trade.exit_price == pytest.approx(1.0990 - 0.00002)
    assert trade.initial_stop == pytest.approx(1.09812)


def test_the_tightest_of_several_stop_proposals_wins() -> None:
    rows = [FLAT, UP, (1.1020, 1.1030, 1.0992, 1.1010)]
    exits = [every_close(ExitInstruction(stop=1.0980)), every_close(ExitInstruction(stop=1.0995))]
    result, _ = run(rows, long_at(0), exits=exits)
    assert only_trade(result).exit_price == pytest.approx(1.0995 - 0.00002)


def test_trade_state_seen_by_exits() -> None:
    seen: list[TradeState] = []

    def record(i: int, trade: TradeState) -> ExitInstruction:
        seen.append(trade)
        return NO_CHANGE

    rows = [FLAT, (1.1000, 1.1010, 1.0980, 1.0990), (1.0990, 1.0995, 1.0960, 1.0970), FLAT]
    run(rows, short_at(0), exits=[ScriptedExit(record)])
    first, second = seen
    assert (first.side, first.signal_index, first.entry_index) == (Side.SELL, 0, 1)
    assert first.entry_price == pytest.approx(1.09998)
    assert first.target is None
    assert first.best_price == pytest.approx(1.0981)  # lowest ask so far
    assert second.best_price == pytest.approx(1.0961)


def test_close_instruction_exits_at_the_next_open_at_market() -> None:
    def at_bar_2(i: int, trade: TradeState) -> ExitInstruction:
        return ExitInstruction(close=i == 2)

    rows = [FLAT, UP, (1.1020, 1.1030, 1.1010, 1.1025), (1.1030, 1.1040, 1.1020, 1.1035)]
    result, bars = run(rows, long_at(0), exits=[ScriptedExit(at_bar_2)], exit_names=["my_exit"])
    trade = only_trade(result)
    assert trade.exit_time == bars.index[3]
    assert trade.exit_price == pytest.approx(1.10298)  # bid open 1.1030 - 0.2 pip
    assert trade.exit_reason == "my_exit"  # the block name when the instruction gives none
    assert list(result.in_market) == [False, True, True, False]


def test_close_reason_comes_from_the_first_closing_exit() -> None:
    exits = [
        every_close(NO_CHANGE),
        every_close(ExitInstruction(close=True, reason="time_stop")),
        every_close(ExitInstruction(close=True, reason="session_end")),
    ]
    result, _ = run([FLAT, FLAT, FLAT], long_at(0), exits=exits)
    assert only_trade(result).exit_reason == "time_stop"


def test_the_nearest_target_wins() -> None:
    exits = [
        every_close(ExitInstruction(target=1.1100)),
        every_close(ExitInstruction(target=1.1050)),
    ]
    rows = [FLAT, UP, (1.1020, 1.1060, 1.1010, 1.1030)]
    result, _ = run(rows, long_at(0), exits=exits)
    trade = only_trade(result)
    assert trade.exit_reason == "target"
    assert trade.exit_price == pytest.approx(1.1050)


def test_a_target_stays_until_replaced() -> None:
    def once(i: int, trade: TradeState) -> ExitInstruction:
        return ExitInstruction(target=1.1050) if i == 1 else NO_CHANGE

    rows = [FLAT, UP, (1.1020, 1.1040, 1.1010, 1.1030), (1.1030, 1.1060, 1.1020, 1.1040)]
    result, bars = run(rows, long_at(0), exits=[ScriptedExit(once)])
    trade = only_trade(result)
    assert (trade.exit_reason, trade.exit_time) == ("target", bars.index[3])


# --- sizing and skipped signals ------------------------------------------------------------


def test_size_below_minimum_units_is_skipped() -> None:
    # 0.5% of 100 USD = 0.50 USD over 20 pips = 250 units, below the 1,000 minimum.
    result, bars = run([FLAT, UP, FLAT], long_at(0), config=BacktestConfig(start_equity=100))
    assert result.trades == ()
    (skip,) = result.skipped
    assert (skip.signal_time, skip.side, skip.reason) == (
        bars.index[0],
        Side.BUY,
        "size_below_minimum",
    )
    assert list(result.in_market) == [False, False, False]


@pytest.mark.parametrize("stop", [LevelStop(1.1050), LevelStop(1.10012), LevelStop(float("nan"))])
def test_a_stop_on_the_wrong_side_of_the_fill_skips_the_trade(stop: LevelStop) -> None:
    result, _ = run([FLAT, UP, FLAT], long_at(0), stop=stop)
    assert result.trades == ()
    assert [s.reason for s in result.skipped] == ["invalid_stop"]


@pytest.mark.parametrize("level", [1.0900, float("nan"), float("inf"), float("-inf")])
def test_invalid_short_stop_is_skipped(level: float) -> None:
    # NaN compares False both ways, so a warm-up NaN stop must be caught explicitly.
    result, _ = run([FLAT, UP, FLAT], short_at(0), stop=LevelStop(level))
    assert result.trades == ()
    assert [s.reason for s in result.skipped] == ["invalid_stop"]


def test_stops_and_exits_are_prepared_with_the_entry_signals() -> None:
    # Real blocks (channel_opposite, opposite_signal) raise at prepare without ctx.entries.
    class NeedsEntries:
        def prepare(self, ctx: MarketContext) -> Any:
            if ctx.entries is None or ctx.entries.long[0] is not np.True_:
                raise ValueError("needs entry signals")
            return self

        def initial_stop(self, signal_index: int, side: Side, entry_price: float) -> float:
            return entry_price - side.sign * 0.0020

        def on_close(self, i: int, trade: TradeState) -> ExitInstruction:
            return NO_CHANGE

    result, _ = run([FLAT, UP, FLAT], long_at(0), stop=NeedsEntries(), exits=[NeedsEntries()])
    assert len(result.trades) == 1


def test_sizing_uses_equity_after_earlier_trades() -> None:
    close_next = every_close(ExitInstruction(close=True))
    result, _ = run(
        [FLAT] * 6, long_at(0, 3), exits=[close_next], config=BacktestConfig(risk_pct=1.0)
    )
    first, second = result.trades
    assert first.units == 50_000  # 100 USD / 20 pips
    assert second.units == 49_000  # equity is now ~9,989.50: 99.895 / 0.0020 = 49,947


def test_both_directions_at_once_means_no_trade() -> None:
    entry = ScriptedEntry(long_at=frozenset({0}), short_at=frozenset({0}))
    result, _ = run([FLAT, UP, FLAT], entry)
    assert result.trades == ()
    assert [(s.side, s.reason) for s in result.skipped] == [(None, "both_directions")]


def test_filters_must_permit_the_side() -> None:
    blocked = ScriptedFilter(long=(False, True, True))
    result, _ = run([FLAT, UP, FLAT], long_at(0), filters=[ScriptedFilter(), blocked])
    assert result.trades == ()
    result, _ = run([FLAT, UP, FLAT], long_at(1), filters=[ScriptedFilter(), blocked])
    assert len(result.trades) == 1


def test_direction_limits_the_side() -> None:
    result, _ = run([FLAT, UP, FLAT], long_at(0), direction="short")
    assert result.trades == ()
    result, _ = run([FLAT, UP, FLAT], short_at(0), direction="short")
    assert len(result.trades) == 1


def test_one_position_at_a_time_and_signals_while_open_are_ignored() -> None:
    result, _ = run([FLAT, UP, UP, UP], long_at(0, 1, 2))
    assert len(result.trades) == 1
    assert result.skipped == ()


def test_re_entry_after_an_intrabar_exit() -> None:
    rows = [FLAT, UP, (1.1020, 1.1025, 1.0970, 1.0980), FLAT, FLAT]
    result, bars = run(rows, long_at(0, 2))
    first, second = result.trades
    assert first.exit_time == bars.index[2]
    assert second.signal_time == bars.index[2]
    assert second.entry_time == bars.index[3]


def test_a_signal_on_the_last_bar_never_fills() -> None:
    result, _ = run([FLAT, FLAT], long_at(1))
    assert result.trades == ()
    assert result.skipped == ()


# --- end of data, conversion ---------------------------------------------------------------


def test_long_still_open_at_the_end_closes_at_the_last_bid_close() -> None:
    result, _ = run([FLAT, UP], long_at(0))
    trade = only_trade(result)
    assert trade.exit_reason == "end_of_data"
    assert trade.exit_price == pytest.approx(1.1020)
    # (1.1020 - 1.10012) * 25,000 = 47.00, less 1.75.
    assert trade.pnl == pytest.approx(45.25, abs=0.005)
    assert result.equity.iloc[-1] == pytest.approx(10_045.25)


def test_short_still_open_at_the_end_closes_at_the_last_ask_close() -> None:
    result, _ = run([FLAT, FLAT], short_at(0))
    trade = only_trade(result)
    assert trade.exit_reason == "end_of_data"
    assert trade.exit_price == pytest.approx(1.1001)


def test_usd_base_pair_converts_pnl_at_the_exit_price() -> None:
    usdjpy = INSTRUMENTS["USDJPY"]
    rows = [(150.0, 150.1, 149.9, 150.0), (150.0, 151.2, 149.95, 151.0)]
    result, _ = run(rows, long_at(0), instrument=usdjpy, spread=0.01, stop=DistanceStop(0.30))
    trade = only_trade(result)
    assert trade.entry_price == pytest.approx(150.012)  # ask 150.01 + 0.2 pip of 0.01
    # 50 USD / (0.30 / 150.012) = 25,001 -> 25,000 units.
    assert trade.units == 25_000
    # (151.0 - 150.012) * 25,000 = 24,700 JPY at 151.0 = 163.58 USD, less 1.75.
    assert trade.pnl == pytest.approx(24_700 / 151.0 - 1.75, abs=0.005)


def test_cross_pairs_are_refused() -> None:
    eurgbp = Instrument(
        symbol="EURGBP",
        base="EUR",
        quote="GBP",
        digits=5,
        pip_size=Decimal("0.0001"),
        min_units=1000,
        unit_step=1000,
    )
    with pytest.raises(UnsupportedConversion):
        run([FLAT, UP], long_at(0), instrument=eurgbp)


def test_metrics_come_with_the_result() -> None:
    result, _ = run([FLAT, UP, (1.1020, 1.1025, 1.0970, 1.0980)], long_at(0))
    assert result.metrics.trades == 1
    assert result.metrics.net_pnl == pytest.approx(-52.25, abs=0.005)
    assert result.metrics.exposure_pct == pytest.approx(200 / 3)


# --- no lookahead --------------------------------------------------------------------------


def _trailing(i: int, trade: TradeState) -> ExitInstruction:
    stop = trade.best_price - trade.side.sign * 0.0020
    target = trade.entry_price + trade.side.sign * 2 * trade.initial_risk
    close = i - trade.entry_index >= 30
    return ExitInstruction(close=close, stop=stop, target=target)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_engine_never_reads_the_future(seed: int) -> None:
    bars = random_walk_bars(600, seed=seed)
    strategy = make_strategy(
        SmaCrossEntry(10), stop=DistanceStop(0.0015), exits=[ScriptedExit(_trailing)]
    )
    full = run_backtest(strategy, bars, EURUSD, BacktestConfig())
    assert len(full.trades) > 10
    rng = np.random.default_rng(seed)
    for t in sorted(rng.integers(50, 599, size=8)):
        cut = run_backtest(strategy, bars.iloc[: t + 1], EURUSD, BacktestConfig())
        before = bars.index[t]
        assert [x for x in cut.trades if x.exit_time < before] == [
            x for x in full.trades if x.exit_time < before
        ]
        assert [s for s in cut.skipped if s.signal_time < before] == [
            s for s in full.skipped if s.signal_time < before
        ]
        # Equity up to the close of bar t-1 (start point + bars 0..t-1).
        pd.testing.assert_series_equal(cut.equity.iloc[: t + 1], full.equity.iloc[: t + 1])
        assert list(cut.in_market[:t]) == list(full.in_market[:t])


def _shift_future(bars: pd.DataFrame, t: int, shift: float) -> pd.DataFrame:
    """Same bars up to t; every price after t moved by `shift` (still a valid frame)."""
    changed = bars.copy()
    prices = [c for c in bars.columns if c != "volume"]
    values = changed[prices].to_numpy(copy=True)
    values[t + 1 :] += shift
    changed[prices] = values
    return changed


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_a_different_future_changes_nothing_up_to_bar_t(seed: int) -> None:
    # Stronger than truncation: what exits see at each close up to t (TradeState, which
    # carries stop, target and best price), trades exited by bar t, and equity to t's close.
    bars = random_walk_bars(600, seed=seed)

    def observed(frame: pd.DataFrame) -> tuple[list[tuple[int, TradeState]], BacktestResult]:
        calls: list[tuple[int, TradeState]] = []

        def spy(i: int, trade: TradeState) -> ExitInstruction:
            calls.append((i, trade))
            return _trailing(i, trade)

        strategy = make_strategy(
            SmaCrossEntry(10), stop=DistanceStop(0.0015), exits=[ScriptedExit(spy)]
        )
        return calls, run_backtest(strategy, frame, EURUSD, BacktestConfig())

    base_calls, base = observed(bars)
    rng = np.random.default_rng(seed)
    open_bars = np.flatnonzero(base.in_market[:590])  # cut while a trade is open
    for t in sorted(rng.choice(open_bars, size=8, replace=False)):
        for shift in (0.0050, -0.0050):
            calls, other = observed(_shift_future(bars, t, shift))
            assert [c for c in calls if c[0] <= t] == [c for c in base_calls if c[0] <= t]
            last = bars.index[t]
            assert [x for x in other.trades if x.exit_time <= last] == [
                x for x in base.trades if x.exit_time <= last
            ]
            pd.testing.assert_series_equal(other.equity.iloc[: t + 2], base.equity.iloc[: t + 2])
