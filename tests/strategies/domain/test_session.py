"""StrategySession: the one per-bar decision path, on scripted blocks and the real registry."""

import math
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, date, datetime

import numpy as np
import pandas as pd
import pytest

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import (
    NO_CHANGE,
    BlockDefinition,
    BlockParams,
    ExitInstruction,
    TradeState,
)
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.session import BarDecision, SessionState, StrategySession
from desk.strategies.domain.spec import Strategy
from tests.bar_fixtures import bars_from_closes, bars_from_ohlc
from tests.fake_blocks import DistanceStop, ScriptedEntry, ScriptedExit, ScriptedFilter, no_change
from tests.research.domain.test_engine import make_strategy
from tests.research.domain.test_engine_baselines import baseline

EURUSD = INSTRUMENTS["EURUSD"]
NO_POSITION_STATE = SessionState()
# 12 hourly bars from 2024-01-01 00:00 UTC (a Monday): bars 0-23 would be day one.
HOURLY = bars_from_closes([1.1000 + 0.0001 * k for k in range(12)])


def constant(bars: int) -> Callable[[BlockParams, Timeframe], int]:
    return lambda params, timeframe: bars


def fake_registry(strategy: Strategy, lookbacks: Mapping[str, int]) -> dict[str, BlockDefinition]:
    """Definitions for the scripted blocks' names, each with the lookback given (default 0)."""
    registry = {}
    for _, ref in strategy.spec.slots():
        registry[ref.block] = BlockDefinition(
            name=ref.block,
            kind="entry",
            params=BlockParams,
            build=lambda p: ScriptedEntry(),
            description="fake",
            lookback=constant(lookbacks.get(ref.block, 0)),
        )
    return registry


def session_for(strategy: Strategy, **lookbacks: int) -> StrategySession:
    return StrategySession(
        strategy,
        EURUSD,
        Timeframe.H1,
        registry=fake_registry(strategy, lookbacks),
    )


def long_state(entry_index: int = 1, best_price: float = 1.1000) -> TradeState:
    return TradeState(
        side=Side.BUY,
        signal_index=entry_index - 1,
        entry_index=entry_index,
        entry_price=1.1000,
        initial_stop=1.0980,
        stop=1.0980,
        target=None,
        best_price=best_price,
    )


def entry_strategy(**entry_args: object) -> Strategy:
    return make_strategy(ScriptedEntry(**entry_args))  # type: ignore[arg-type]


# --- warm-up -------------------------------------------------------------------------------


def test_warmup_bars_is_three_times_the_longest_block_lookback() -> None:
    strategy = make_strategy(
        ScriptedEntry(),
        filters=[ScriptedFilter()],
        exits=[ScriptedExit(no_change)],
        exit_names=["slow_exit"],
    )
    session = session_for(strategy, entry=10, filter_0=4, stop=2, slow_exit=7)
    assert session.warmup_bars == 30


def test_warmup_bars_of_a_real_baseline_covers_its_longest_indicator() -> None:
    strategy = baseline("ema_crossover")
    session = StrategySession(strategy, EURUSD, Timeframe.H4)
    lookbacks = []
    for _, ref in strategy.spec.slots():
        definition = BLOCKS[ref.block]
        assert definition.lookback is not None
        lookbacks.append(
            definition.lookback(definition.params.model_validate(ref.params), Timeframe.H4)
        )
    longest = max(lookbacks)
    assert session.warmup_bars == 3 * longest
    assert session.warmup_bars >= 3 * 200  # the 200-bar trend filter


def test_with_less_history_than_the_warmup_the_session_decides_nothing() -> None:
    session = session_for(entry_strategy(long_at=frozenset({4})), entry=10)  # warm-up 30
    decision = session.on_bar_close(HOURLY.iloc[:5], None, NO_POSITION_STATE)
    assert decision.warming_up
    assert decision.entry is None
    assert decision.skips == ()
    assert decision.close_reason is None
    assert decision.state == NO_POSITION_STATE


# --- entries -------------------------------------------------------------------------------


def test_a_signal_on_the_last_bar_gives_an_entry_intent() -> None:
    session = session_for(entry_strategy(long_at=frozenset({5})))
    decision = session.on_bar_close(HOURLY.iloc[:6], None, NO_POSITION_STATE)
    entry = decision.entry
    assert entry is not None
    assert entry.side is Side.BUY
    assert entry.signal_time == HOURLY.index[5].to_pydatetime()
    assert entry.signal_index == 5
    assert entry.take_profit is None
    assert entry.stop_for(1.1010) == pytest.approx(1.0990)  # the scripted 20-pip stop
    assert decision.skips == ()
    assert not decision.warming_up


def test_a_short_intent_puts_the_stop_above_the_fill() -> None:
    session = session_for(make_strategy(ScriptedEntry(short_at=frozenset({5}))))
    entry = session.on_bar_close(HOURLY.iloc[:6], None, NO_POSITION_STATE).entry
    assert entry is not None
    assert entry.side is Side.SELL
    assert entry.stop_for(1.1000) == pytest.approx(1.1020)


def test_a_signal_on_an_earlier_bar_is_not_acted_on() -> None:
    session = session_for(entry_strategy(long_at=frozenset({3})))
    decision = session.on_bar_close(HOURLY.iloc[:6], None, NO_POSITION_STATE)
    assert decision.entry is None
    assert decision.skips == ()


def test_signals_in_both_directions_are_skipped() -> None:
    entry = ScriptedEntry(long_at=frozenset({5}), short_at=frozenset({5}))
    decision = session_for(make_strategy(entry)).on_bar_close(
        HOURLY.iloc[:6], None, NO_POSITION_STATE
    )
    assert decision.entry is None
    assert [(s.side, s.reason) for s in decision.skips] == [(None, "both_directions")]
    assert decision.skips[0].time == HOURLY.index[5].to_pydatetime()


def test_filters_and_direction_remove_signals_before_the_session_sees_them() -> None:
    only_long = make_strategy(ScriptedEntry(short_at=frozenset({5})), direction="long")
    session = session_for(only_long)
    assert session.on_bar_close(HOURLY.iloc[:6], None, NO_POSITION_STATE).entry is None
    blocked = make_strategy(
        ScriptedEntry(long_at=frozenset({5})), filters=[ScriptedFilter(long=(False,) * 12)]
    )
    assert session_for(blocked).on_bar_close(HOURLY.iloc[:6], None, NO_POSITION_STATE).entry is None


# --- an open position ----------------------------------------------------------------------


def test_a_signal_while_the_position_stays_open_is_skipped_as_in_position() -> None:
    session = session_for(entry_strategy(short_at=frozenset({5})))
    decision = session.on_bar_close(HOURLY.iloc[:6], long_state(), NO_POSITION_STATE)
    assert decision.entry is None
    assert [(s.side, s.reason) for s in decision.skips] == [(Side.SELL, "in_position")]
    assert decision.close_reason is None


def test_both_directions_while_in_position_is_skipped_as_in_position_without_a_side() -> None:
    entry = ScriptedEntry(long_at=frozenset({5}), short_at=frozenset({5}))
    decision = session_for(make_strategy(entry)).on_bar_close(
        HOURLY.iloc[:6], long_state(), NO_POSITION_STATE
    )
    assert [(s.side, s.reason) for s in decision.skips] == [(None, "in_position")]


def test_a_close_and_an_opposite_signal_on_the_same_bar_is_a_reversal() -> None:
    close = ScriptedExit(lambda i, t: ExitInstruction(close=True, reason="flip"))
    strategy = make_strategy(ScriptedEntry(short_at=frozenset({5})), exits=[close])
    decision = session_for(strategy).on_bar_close(HOURLY.iloc[:6], long_state(), SessionState())
    assert decision.close_reason == "flip"
    assert decision.entry is not None
    assert decision.entry.side is Side.SELL
    assert decision.skips == ()


def test_the_close_reason_falls_back_to_the_exit_block_name() -> None:
    close = ScriptedExit(lambda i, t: ExitInstruction(close=True))
    strategy = make_strategy(ScriptedEntry(), exits=[close], exit_names=["time_stop"])
    decision = session_for(strategy).on_bar_close(HOURLY.iloc[:6], long_state(), SessionState())
    assert decision.close_reason == "time_stop"


def test_the_first_exit_in_spec_order_gives_the_close_reason() -> None:
    first = ScriptedExit(lambda i, t: ExitInstruction(close=True, reason="first"))
    second = ScriptedExit(lambda i, t: ExitInstruction(close=True, reason="second"))
    strategy = make_strategy(ScriptedEntry(), exits=[first, second])
    decision = session_for(strategy).on_bar_close(HOURLY.iloc[:6], long_state(), SessionState())
    assert decision.close_reason == "first"


def proposing(stop: float | None, target: float | None) -> ScriptedExit:
    return ScriptedExit(lambda i, t: ExitInstruction(stop=stop, target=target))


def propose(*stops: float | None, targets: tuple[float | None, ...] = ()) -> Strategy:
    n = max(len(stops), len(targets))
    exits = [
        proposing(stops[k] if k < len(stops) else None, targets[k] if k < len(targets) else None)
        for k in range(n)
    ]
    return make_strategy(ScriptedEntry(), exits=exits)


def test_the_stop_is_the_tightest_proposal_and_never_looser_than_the_current_one() -> None:
    session = session_for(propose(1.0990, 1.0995, math.nan, None))
    decision = session.on_bar_close(HOURLY.iloc[:6], long_state(), SessionState())
    assert decision.stop == pytest.approx(1.0995)
    # A proposal below the current stop changes nothing.
    loose = session_for(propose(1.0950)).on_bar_close(HOURLY.iloc[:6], long_state(), SessionState())
    assert loose.stop is None


def test_a_short_stop_tightens_downwards() -> None:
    state = replace(long_state(), side=Side.SELL, entry_price=1.1, initial_stop=1.102, stop=1.102)
    decision = session_for(propose(1.101, 1.1015)).on_bar_close(
        HOURLY.iloc[:6], state, SessionState()
    )
    assert decision.stop == pytest.approx(1.101)


def test_nan_proposals_alone_change_nothing() -> None:
    decision = session_for(propose(math.nan)).on_bar_close(
        HOURLY.iloc[:6], long_state(), SessionState()
    )
    assert decision.stop is None
    assert decision.target is None


def test_the_target_is_the_proposal_nearest_the_close() -> None:
    bars = HOURLY.iloc[:6]  # bid close 1.1005, ask close 1.1006
    session = session_for(propose(targets=(1.1100, 1.1020, math.nan)))
    decision = session.on_bar_close(bars, long_state(), SessionState())
    assert decision.target == pytest.approx(1.1020)
    short = replace(long_state(), side=Side.SELL)
    # For a short the nearest is measured from the ask close, 1.1006.
    session = session_for(propose(targets=(1.0900, 1.1000)))
    assert session.on_bar_close(bars, short, SessionState()).target == pytest.approx(1.1000)


def test_no_decision_without_a_position_proposes_stops_or_targets() -> None:
    decision = session_for(propose(1.0995, targets=(1.12,))).on_bar_close(
        HOURLY.iloc[:6], None, SessionState()
    )
    assert decision.stop is None
    assert decision.target is None
    assert decision.close_reason is None


def test_best_price_includes_the_last_bar() -> None:
    bars = bars_from_ohlc([(1.10, 1.11, 1.09, 1.10), (1.10, 1.13, 1.095, 1.12)])
    seen: list[float] = []

    def record(i: int, trade: TradeState) -> ExitInstruction:
        seen.append(trade.best_price)
        return NO_CHANGE

    strategy = make_strategy(ScriptedEntry(), exits=[ScriptedExit(record)])
    state = long_state(entry_index=0, best_price=1.11)
    decision = session_for(strategy).on_bar_close(bars, state, SessionState())
    assert seen == [1.13]  # the exit sees the bar's high already
    assert decision.best_price == pytest.approx(1.13)
    short = replace(state, side=Side.SELL, best_price=1.105)
    # The short's best is the lowest ask: the last bar's ask low is 1.095 + 0.0001.
    assert session_for(strategy).on_bar_close(bars, short, SessionState()).best_price == (
        pytest.approx(1.0951)
    )


# --- once per UTC day ----------------------------------------------------------------------

SIX_HOURLY = bars_from_closes([1.0] * 8, freq="6h")  # bars 0-3 on 2024-01-01, 4-7 on 01-02
DAY_ONE, DAY_TWO = date(2024, 1, 1), date(2024, 1, 2)


def once_per_day(long_at: set[int], short_at: set[int] | None = None) -> StrategySession:
    entry = ScriptedEntry(
        long_at=frozenset(long_at), short_at=frozenset(short_at or ()), max_one_per_day=True
    )
    return session_for(make_strategy(entry))


def walk(session: StrategySession, bars: pd.DataFrame) -> list[BarDecision]:
    """Close every bar in turn, threading the state."""
    state, out = SessionState(), []
    for t in range(len(bars)):
        decision = session.on_bar_close(bars.iloc[: t + 1], None, state)
        state = decision.state
        out.append(decision)
    return out


def test_only_the_first_permitted_signal_of_a_utc_day_enters() -> None:
    decisions = walk(once_per_day({1, 2, 3, 5, 7}), SIX_HOURLY)
    entered = [t for t, d in enumerate(decisions) if d.entry is not None]
    assert entered == [1, 5]
    assert all(d.skips == () for d in decisions)  # a repeat is dropped quietly, not skipped


def test_the_day_memory_is_explicit_in_the_returned_state() -> None:
    session = once_per_day({1}, {2})
    first = session.on_bar_close(SIX_HOURLY.iloc[:2], None, SessionState())
    assert first.state == SessionState(long_day=DAY_ONE)
    second = session.on_bar_close(SIX_HOURLY.iloc[:3], None, first.state)
    assert second.state == SessionState(long_day=DAY_ONE, short_day=DAY_ONE)
    # A bar with no signal leaves the state as it was.
    assert session.on_bar_close(SIX_HOURLY.iloc[:4], None, second.state).state == second.state


def test_a_signal_in_position_still_uses_up_the_day() -> None:
    # The engine counts permitted signals whether or not a position blocks them.
    session = once_per_day({1, 2})
    blocked = session.on_bar_close(SIX_HOURLY.iloc[:2], long_state(0), SessionState())
    assert blocked.entry is None
    assert blocked.state.long_day == DAY_ONE
    later = session.on_bar_close(SIX_HOURLY.iloc[:3], None, blocked.state)
    assert later.entry is None


def test_state_from_an_earlier_call_suppresses_a_repeat_the_window_cannot_see() -> None:
    session = once_per_day({0})  # the scripted signal is on the window's only bar
    window = SIX_HOURLY.iloc[3:4]  # a restart: the window starts at the signal bar (day one)
    assert session.on_bar_close(window, None, SessionState()).entry is not None
    assert session.on_bar_close(window, None, SessionState(long_day=DAY_ONE)).entry is None
    assert session.on_bar_close(window, None, SessionState(long_day=date(2023, 12, 31))).entry


def test_without_the_state_an_earlier_signal_in_the_window_still_counts() -> None:
    session = once_per_day({1, 2})
    assert session.on_bar_close(SIX_HOURLY.iloc[:3], None, SessionState()).entry is None


def test_the_once_per_day_rule_counts_after_filters() -> None:
    entry = ScriptedEntry(long_at=frozenset({1, 2}), max_one_per_day=True)
    allow = tuple(t != 1 for t in range(8))  # the filter blocks the first break
    strategy = make_strategy(entry, filters=[ScriptedFilter(long=allow)])
    decisions = walk(session_for(strategy), SIX_HOURLY)
    assert [t for t, d in enumerate(decisions) if d.entry is not None] == [2]


def test_sides_use_the_day_separately() -> None:
    decisions = walk(once_per_day({1}, {2}), SIX_HOURLY)
    assert [(t, d.entry.side) for t, d in enumerate(decisions) if d.entry] == [
        (1, Side.BUY),
        (2, Side.SELL),
    ]


# --- the full-frame path and the rolling path agree -----------------------------------------


def test_the_prepared_full_frame_path_gives_what_on_bar_close_gives() -> None:
    entry = ScriptedEntry(long_at=frozenset({2, 5}), short_at=frozenset({6}), max_one_per_day=True)
    session = session_for(make_strategy(entry))
    prepared = session.prepare(SIX_HOURLY)
    state, trace = SessionState(), []
    for i in range(len(SIX_HOURLY)):
        decision = prepared.decide(i, None, state)
        state = decision.state
        trace.append(decision)
    rolling = walk(session, SIX_HOURLY)
    assert [(d.entry.side, d.entry.signal_index) if d.entry else None for d in trace] == [
        (d.entry.side, d.entry.signal_index) if d.entry else None for d in rolling
    ]
    assert [d.state for d in trace] == [d.state for d in rolling]


def test_a_decision_never_depends_on_bars_after_the_window() -> None:
    # Whatever follows bar t, the decision at t is the one made with bars[0..t] alone.
    rng = np.random.default_rng(3)
    bars = bars_from_closes(list(1.1 + np.cumsum(rng.normal(0, 0.001, 40))))
    strategy = Strategy(
        spec=make_strategy(ScriptedEntry()).spec,
        entry=ScriptedEntry(long_at=frozenset(range(0, 40, 3))),
        filters=(),
        stop=DistanceStop(0.002),
        exits=(ScriptedExit(no_change),),
    )
    session = session_for(strategy)
    prepared = session.prepare(bars)
    for t in (3, 9, 21):
        full = prepared.decide(t, None, SessionState())
        cut = session.on_bar_close(bars.iloc[: t + 1], None, SessionState())
        assert (full.entry is None) == (cut.entry is None)
        assert full.state == cut.state


def test_the_rate_differential_reaches_the_carry_filter() -> None:
    strategy = baseline("daily_trend_carry")
    session = StrategySession(strategy, INSTRUMENTS["EURUSD"], Timeframe.D1)
    n = session.warmup_bars + 30
    rising = bars_from_closes(list(1.0 + 0.001 * np.arange(n)), freq="1D")
    assert session.on_bar_close(rising, None, SessionState()).entry is None  # no rate data
    carry = np.full(n, 1.5)
    up = session.on_bar_close(rising, None, SessionState(), rate_differential=carry)
    assert up.entry is not None
    assert up.entry.side is Side.BUY
    against = session.on_bar_close(rising, None, SessionState(), rate_differential=-carry)
    assert against.entry is None


def test_the_signal_time_is_the_signal_bars_open_time_in_utc() -> None:
    session = session_for(entry_strategy(long_at=frozenset({5})))
    entry = session.on_bar_close(HOURLY.iloc[:6], None, SessionState()).entry
    assert entry is not None
    assert entry.signal_time == datetime(2024, 1, 1, 5, tzinfo=UTC)
