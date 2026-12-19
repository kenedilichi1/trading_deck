"""The bar-by-bar engine against hand-crafted bars and scripted blocks.

Unless a test says otherwise: EURUSD, hourly bars, ask = bid + 1 pip, slippage 0.2 pip
(0.00002), commission 3.5 USD per side per lot, 10,000 USD equity risking 0.5% (50 USD).
A full stop-out must cost at most the 50 USD: a 20-pip stop loses 0.0020 + 0.00002 slippage
+ 2 x 0.000035 commission = 0.00209 USD per unit, so it sizes 23,000 units (50 / 0.00209 =
23,923) and costs 0.805 USD commission per side.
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
from desk.risk.domain.sizing import UnsupportedConversion, size_position
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks import exits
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
    assert trade.units == 23_000
    assert trade.exit_time == bars.index[2]
    assert trade.exit_reason == "stop"
    assert trade.exit_price == pytest.approx(1.09810)  # stop - 0.2 pip
    assert trade.commission == pytest.approx(1.61)
    # (1.09810 - 1.10012) * 23,000 = -46.46, less 1.61 commission: within the 50 USD budget.
    assert trade.pnl == pytest.approx(-48.07, abs=0.005)
    assert trade.r_multiple == pytest.approx(-48.07 / 46)  # R is against the 20-pip risk


def test_equity_is_marked_to_market_at_each_close() -> None:
    result, bars = run([FLAT, UP, (1.1020, 1.1025, 1.0970, 1.0980)], long_at(0))
    # Start, bar 0 (flat), bar 1 (open: 10,000 - 0.805 + (1.1020 - 1.10012) * 23,000), bar 2.
    assert list(result.equity.round(4)) == [10_000, 10_000, 10_042.435, 9_951.93]
    assert result.equity.index[0] == bars.index[0]
    assert list(result.equity.index[1:]) == [t + pd.Timedelta(hours=1) for t in bars.index]
    assert list(result.in_market) == [False, True, True]


def test_equity_is_float_even_without_trades() -> None:
    # The default start equity is the int 10,000: the curve must not become int64 when
    # nothing trades, or curves with and without trades compare unequal.
    result, _ = run([FLAT, FLAT], ScriptedEntry())
    assert result.equity.dtype == np.float64


def test_short_entry_fills_at_next_bid_open_minus_slippage_and_hits_target() -> None:
    rows = [FLAT, (1.1000, 1.1010, 1.0980, 1.0990), (1.0990, 1.0995, 1.0940, 1.0945)]
    result, _ = run(rows, short_at(0), exits=[every_close(ExitInstruction(target=1.0950))])
    trade = only_trade(result)
    assert trade.side is Side.SELL
    assert trade.entry_price == pytest.approx(1.09998)  # bid 1.1000 - 0.2 pip
    assert trade.initial_stop == pytest.approx(1.10198)
    assert trade.exit_reason == "target"
    assert trade.exit_price == pytest.approx(1.0950)  # ask low 1.0941 reached it; no slippage
    # (1.09998 - 1.0950) * 23,000 = 114.54, less 1.61.
    assert trade.pnl == pytest.approx(112.93, abs=0.005)
    assert trade.r_multiple == pytest.approx(112.93 / 46)


def test_round_trip_costs_spread_slippage_and_commission_to_the_cent() -> None:
    close_next = every_close(ExitInstruction(close=True, reason="out"))
    result, _ = run([FLAT, FLAT, FLAT], long_at(0), exits=[close_next])
    trade = only_trade(result)
    # Spread 1 pip (2.30) + slippage 2 x 0.2 pip (0.92) + commission 2 x 0.805 (1.61).
    assert trade.pnl == pytest.approx(-4.83, abs=0.005)
    assert result.metrics.net_pnl == pytest.approx(-4.83, abs=0.005)


def test_costs_come_from_the_config() -> None:
    close_next = every_close(ExitInstruction(close=True, reason="out"))
    config = BacktestConfig(costs=CostModel(commission_per_lot=7.0, slippage_pips=0.0))
    result, _ = run([FLAT, FLAT, FLAT], long_at(0), exits=[close_next], config=config)
    trade = only_trade(result)
    # 50 / (0.0020 + 2 x 0.00007) = 23,364 -> 23,000 units.
    assert trade.entry_price == pytest.approx(1.1001)
    assert trade.commission == pytest.approx(3.22)
    assert trade.pnl == pytest.approx(-2.30 - 3.22, abs=0.005)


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


@pytest.mark.parametrize(
    ("entry", "stop"),
    [
        # Long: fill 1.10012 at ask open 1.1001; bid open 1.1000. Stops at or above the bid
        # open are inside the spread: a broker would refuse them.
        (long_at(0), LevelStop(1.10005)),
        (long_at(0), LevelStop(1.1000)),
        # Short: fill 1.09998 at bid open 1.1000; ask open 1.1001.
        (short_at(0), LevelStop(1.10005)),
        (short_at(0), LevelStop(1.1001)),
    ],
)
def test_a_stop_inside_the_spread_at_the_entry_open_skips_the_trade(
    entry: ScriptedEntry, stop: LevelStop
) -> None:
    result, _ = run([FLAT, (1.1000, 1.1010, 1.0990, 1.1005), FLAT], entry, stop=stop)
    assert result.trades == ()
    assert [s.reason for s in result.skipped] == ["invalid_stop"]


def test_a_stop_inside_a_wide_rollover_spread_skips_the_trade() -> None:
    # 10-pip spread at the entry open; a 5-pip stop from the 1.10102 fill sits at 1.10052,
    # above the 1.1000 bid open: the long would be stopped the moment it opened.
    rows = [FLAT, (1.1000, 1.1005, 1.0999, 1.1002), FLAT]
    result, _ = run(rows, long_at(0), stop=DistanceStop(0.0005), spread=0.0010)
    assert result.trades == ()
    assert [s.reason for s in result.skipped] == ["invalid_stop"]


def test_a_stop_just_beyond_the_exit_side_open_is_valid_and_can_stop_on_the_entry_bar() -> None:
    result, _ = run([FLAT, (1.1000, 1.1010, 1.0985, 1.1005)], long_at(0), stop=LevelStop(1.0990))
    trade = only_trade(result)
    assert trade.exit_reason == "stop"
    assert trade.exit_price == pytest.approx(1.0990 - 0.00002)
    assert trade.exit_time == trade.entry_time


def test_stop_and_target_in_one_bar_assumes_the_stop_first() -> None:
    rows = [FLAT, UP, (1.1020, 1.1050, 1.0970, 1.1000)]
    result, _ = run(rows, long_at(0), exits=[every_close(ExitInstruction(target=1.1040))])
    assert only_trade(result).exit_reason == "stop"


@pytest.mark.parametrize(
    ("entry", "next_bar", "target", "expected_fill", "better_open"),
    [
        # Long, target 1.1040: the bar's bid range [1.1040, 1.1070] holds it.
        (long_at(0), (1.1050, 1.1070, 1.1040, 1.1065), 1.1040, 1.1040, 1.1050),
        # Short, target 1.0980: the ask range [1.0941, 1.0980] holds it.
        (short_at(0), (1.0950, 1.0979, 1.0940, 1.0955), 1.0980, 1.0980, 1.0951),
    ],
)
def test_a_gap_through_the_target_fills_at_the_target_not_the_better_open(
    entry: ScriptedEntry, next_bar: Row, target: float, expected_fill: float, better_open: float
) -> None:
    # Conservative (M1-DESIGN.md): the better open price is ignored.
    rows = [FLAT, (1.1000, 1.1010, 1.0995, 1.1000), next_bar]
    result, _ = run(rows, entry, exits=[every_close(ExitInstruction(target=target))])
    trade = only_trade(result)
    assert trade.exit_reason == "target"
    assert trade.exit_price == pytest.approx(expected_fill)
    assert trade.exit_price != pytest.approx(better_open)


@pytest.mark.parametrize(
    ("entry", "next_bar", "target", "worst_traded"),
    [
        # Long, target 1.1040; the bar never trades below 1.1050 (bid low).
        (long_at(0), (1.1060, 1.1070, 1.1050, 1.1065), 1.1040, 1.1050),
        # Short, target 1.0980; the bar never trades above 1.0961 (ask high).
        (short_at(0), (1.0950, 1.0960, 1.0940, 1.0955), 1.0980, 1.0961),
    ],
)
def test_a_bar_wholly_beyond_the_target_fills_at_its_worst_traded_price(
    entry: ScriptedEntry, next_bar: Row, target: float, worst_traded: float
) -> None:
    # The target itself never traded in that bar: the fill is the price nearest the target
    # that did, still no better than the open.
    rows = [FLAT, (1.1000, 1.1010, 1.0995, 1.1000), next_bar]
    result, _ = run(rows, entry, exits=[every_close(ExitInstruction(target=target))])
    trade = only_trade(result)
    assert trade.exit_reason == "target"
    assert trade.exit_price == pytest.approx(worst_traded)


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


@pytest.mark.parametrize("pips", [0.5, 0.99])
def test_a_stop_closer_than_min_stop_pips_skips_the_trade(pips: float) -> None:
    # A 0.1-pip spread keeps the stop below the bid open, so only its distance is at fault.
    rows = [FLAT, UP, FLAT]
    result, bars = run(rows, long_at(0), stop=DistanceStop(pips * 0.0001), spread=0.00001)
    assert result.trades == ()
    assert [(s.signal_time, s.reason) for s in result.skipped] == [
        (bars.index[0], "stop_too_close")
    ]


def test_min_stop_pips_comes_from_the_config() -> None:
    config = BacktestConfig(min_stop_pips=25)
    result, _ = run([FLAT, UP, FLAT], long_at(0), config=config)
    assert [s.reason for s in result.skipped] == ["stop_too_close"]


def test_size_is_capped_at_max_leverage_times_equity() -> None:
    # 5% of 10,000 over a 1-pip stop asks for millions of units; 30:1 allows 300,000 USD.
    config = BacktestConfig(risk_pct=5.0)
    rows = [FLAT, (1.1000, 1.1010, 1.0995, 1.1005), FLAT]
    result, _ = run(rows, long_at(0), stop=DistanceStop(0.00015), config=config)
    trade = only_trade(result)
    assert trade.units * trade.entry_price <= 30 * 10_000
    assert trade.units == 272_000  # 300,000 / 1.10012 = 272,697


def test_a_full_stop_out_loses_at_most_the_risk_budget_after_costs() -> None:
    # Many random trades on EURUSD and USDJPY: random equity, risk, stop distance, spread
    # and costs. The entry bar falls through the stop without gapping, so the loss is the
    # stop distance plus stop slippage plus both commissions: never more than risk_pct.
    rng = np.random.default_rng(11)
    checked = 0
    for _ in range(300):
        instrument = INSTRUMENTS[str(rng.choice(["EURUSD", "USDJPY"]))]
        pip = float(instrument.pip_size)
        price = 1.1 if instrument.symbol == "EURUSD" else 150.0
        config = BacktestConfig(
            start_equity=float(rng.uniform(2_000, 200_000)),
            risk_pct=float(rng.uniform(0.1, 3.0)),
            costs=CostModel(
                commission_per_lot=float(rng.uniform(0, 10)),
                slippage_pips=float(rng.uniform(0, 2)),
            ),
        )
        distance = float(rng.uniform(1.5, 80)) * pip
        spread = float(rng.uniform(0.1, 3)) * pip
        side = Side.BUY if rng.random() < 0.5 else Side.SELL
        # The entry bar opens at `price` and trades 2x the stop distance both ways.
        span = 2 * distance + 10 * pip
        rows = [(price, price, price, price), (price, price + span, price - span, price)]
        entry = long_at(0) if side is Side.BUY else short_at(0)
        bars = bars_from_ohlc(rows, spread=spread)
        strategy = make_strategy(entry, stop=DistanceStop(distance))
        result = run_backtest(strategy, bars, instrument, config)
        if not result.trades:
            continue
        trade = only_trade(result)
        assert trade.exit_reason == "stop"
        budget = config.start_equity * config.risk_pct / 100
        assert -trade.pnl <= budget * (1 + 1e-9), (instrument.symbol, side, config, distance)
        checked += 1
    assert checked > 250


def test_sizing_uses_equity_after_earlier_trades() -> None:
    close_next = every_close(ExitInstruction(close=True))
    result, _ = run(
        [FLAT] * 6, long_at(0, 3), exits=[close_next], config=BacktestConfig(risk_pct=0.9825)
    )
    first, second = result.trades
    assert first.units == 47_000  # 98.25 USD / 0.00209 = 47,009
    assert first.pnl == pytest.approx(-9.87, abs=0.005)  # spread 4.70, slip 1.88, comm 3.29
    assert second.units == 46_000  # 0.9825% of 9,990.13 = 98.15 USD: 46,963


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


def test_once_per_day_entries_count_only_permitted_signals() -> None:
    # The entry fires at bars 0, 1 and 3 of one UTC day and asks for one signal per side
    # per day. A filter blocks bar 0, so bar 1 is the day's signal; bar 3 is not used.
    entry = ScriptedEntry(long_at=frozenset({0, 1, 3}), max_one_per_day=True)
    blocked_first = ScriptedFilter(long=(False, True, True, True, True, True))
    close_next = every_close(ExitInstruction(close=True, reason="out"))
    result, bars = run([FLAT] * 6, entry, filters=[blocked_first], exits=[close_next])
    trade = only_trade(result)
    assert trade.signal_time == bars.index[1]


def test_direction_limits_the_side() -> None:
    result, _ = run([FLAT, UP, FLAT], long_at(0), direction="short")
    assert result.trades == ()
    result, _ = run([FLAT, UP, FLAT], short_at(0), direction="short")
    assert len(result.trades) == 1


def test_one_position_at_a_time_and_signals_while_open_are_skipped_as_in_position() -> None:
    entry = ScriptedEntry(long_at=frozenset({0, 1, 2}), short_at=frozenset({2}))
    result, bars = run([FLAT, UP, UP, UP], entry)
    assert len(result.trades) == 1
    assert [(s.signal_time, s.side, s.reason) for s in result.skipped] == [
        (bars.index[1], Side.BUY, "in_position"),
        (bars.index[2], None, "in_position"),
    ]


OPPOSITE = exits.OppositeSignal(exits.OppositeSignalParams())


@pytest.mark.parametrize(
    ("entry", "first", "second"),
    [
        (ScriptedEntry(long_at=frozenset({0}), short_at=frozenset({2})), Side.BUY, Side.SELL),
        (ScriptedEntry(short_at=frozenset({0}), long_at=frozenset({2})), Side.SELL, Side.BUY),
    ],
)
def test_opposite_signal_reverses_at_the_same_open(
    entry: ScriptedEntry, first: Side, second: Side
) -> None:
    # The signal at bar 2's close both closes the trade (opposite_signal) and opens the
    # reverse one: the exit fills at bar 3's open, then the new entry at the same open.
    rows = [FLAT, FLAT, FLAT, FLAT, FLAT]
    result, bars = run(rows, entry, exits=[OPPOSITE], exit_names=["opposite_signal"])
    old, new = result.trades
    assert (old.side, old.exit_reason, old.exit_time) == (first, "opposite_signal", bars.index[3])
    assert (new.side, new.signal_time, new.entry_time) == (second, bars.index[2], bars.index[3])
    assert new.exit_reason == "end_of_data"
    assert result.skipped == ()
    assert list(result.in_market) == [False, True, True, True, True]


def test_re_entry_on_the_bar_whose_close_exits() -> None:
    close_at_2 = ScriptedExit(lambda i, trade: ExitInstruction(close=i == 2, reason="out"))
    result, bars = run([FLAT] * 5, long_at(0, 2), exits=[close_at_2])
    first, second = result.trades
    assert (first.exit_reason, first.exit_time) == ("out", bars.index[3])
    assert (second.signal_time, second.entry_time) == (bars.index[2], bars.index[3])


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


def test_long_still_open_at_the_end_closes_at_the_last_bid_close_less_slippage() -> None:
    result, _ = run([FLAT, UP], long_at(0))
    trade = only_trade(result)
    assert trade.exit_reason == "end_of_data"
    assert trade.exit_price == pytest.approx(1.10198)  # bid close 1.1020 less 0.2 pip
    # (1.10198 - 1.10012) * 23,000 = 42.78, less 1.61.
    assert trade.pnl == pytest.approx(41.17, abs=0.005)
    assert result.equity.iloc[-1] == pytest.approx(10_041.17)


def test_short_still_open_at_the_end_closes_at_the_last_ask_close_plus_slippage() -> None:
    result, _ = run([FLAT, FLAT], short_at(0))
    trade = only_trade(result)
    assert trade.exit_reason == "end_of_data"
    assert trade.exit_price == pytest.approx(1.10012)  # ask close 1.1001 plus 0.2 pip


def test_the_end_of_data_exit_without_slippage_is_the_plain_close() -> None:
    config = BacktestConfig(costs=CostModel(slippage_pips=0.0))
    result, _ = run([FLAT, UP], long_at(0), config=config)
    assert only_trade(result).exit_price == pytest.approx(1.1020)


def test_usd_base_pair_converts_pnl_at_the_exit_price() -> None:
    usdjpy = INSTRUMENTS["USDJPY"]
    rows = [(150.0, 150.1, 149.9, 150.0), (150.0, 151.2, 149.95, 151.0)]
    result, _ = run(rows, long_at(0), instrument=usdjpy, spread=0.01, stop=DistanceStop(0.30))
    trade = only_trade(result)
    assert trade.entry_price == pytest.approx(150.012)  # ask 150.01 + 0.2 pip of 0.01
    # A stop-out exits at 149.710: 0.302 JPY per unit at 149.71 plus 0.00007 USD of
    # commission = 0.0020872 USD per unit; 50 USD / 0.0020872 = 23,955 -> 23,000 units.
    assert trade.units == 23_000
    # The end-of-data exit is the close 151.0 less 0.2 pip: 150.998.
    # (150.998 - 150.012) * 23,000 = 22,678 JPY at 150.998 = 150.19 USD, less 1.61.
    assert trade.exit_price == pytest.approx(150.998)
    assert trade.pnl == pytest.approx(22_678 / 150.998 - 1.61, abs=0.005)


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
    assert result.metrics.net_pnl == pytest.approx(-48.07, abs=0.005)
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


# --- one sizing formula: the risk manager's ------------------------------------------------


def test_the_engine_sizes_with_the_risk_managers_formula() -> None:
    # Whatever the engine sizes, risk.domain.sizing.size_position gives the same units for
    # the same fill, stop, equity, risk and costs: there is one formula, in Decimal.
    rng = np.random.default_rng(5)
    checked = 0
    for _ in range(200):
        instrument = INSTRUMENTS[str(rng.choice(["EURUSD", "USDJPY"]))]
        pip = float(instrument.pip_size)
        price = 1.1 if instrument.symbol == "EURUSD" else 150.0
        config = BacktestConfig(
            start_equity=float(rng.uniform(2_000, 200_000)),
            risk_pct=float(rng.uniform(0.1, 3.0)),
            max_leverage=float(rng.uniform(5, 50)),
            costs=CostModel(
                commission_per_lot=float(rng.uniform(0, 10)),
                slippage_pips=float(rng.uniform(0, 2)),
            ),
        )
        distance = float(rng.uniform(1.5, 80)) * pip
        side = Side.BUY if rng.random() < 0.5 else Side.SELL
        rows = [(price, price, price, price), (price, price + 3 * distance, price, price)]
        entry = long_at(0) if side is Side.BUY else short_at(0)
        bars = bars_from_ohlc(rows, spread=float(rng.uniform(0.1, 3)) * pip)
        result = run_backtest(
            make_strategy(entry, stop=DistanceStop(distance)), bars, instrument, config
        )
        if not result.trades:
            continue
        trade = only_trade(result)
        sizing = size_position(
            instrument,
            side=side,
            entry=Decimal(repr(round(trade.entry_price, 10))),
            stop=Decimal(repr(round(trade.initial_stop, 10))),
            equity=Money(amount=Decimal(repr(config.start_equity)), currency="USD"),
            risk_pct=Decimal(str(config.risk_pct)),
            multiplier=Decimal(1),
            max_leverage=Decimal(str(config.max_leverage)),
            slippage_pips=Decimal(str(config.costs.slippage_pips)),
            commission_per_lot=Decimal(str(config.costs.commission_per_lot)),
            min_stop_pips=Decimal(0),
        )
        assert trade.units == sizing.units
        checked += 1
    assert checked > 150


def test_research_keeps_no_second_sizing_formula() -> None:
    from desk.research.domain import sizing

    assert not hasattr(sizing, "position_units")
    assert not hasattr(sizing, "stop_out_loss_per_unit")
