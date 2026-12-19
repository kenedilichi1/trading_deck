"""Parity: the engine's full-frame decisions and `on_bar_close` on rolling windows agree.

The engine takes every close decision from StrategySession over the whole frame. A live
desk only ever sees a window of recent bars. After the warm-up the two must agree on
what to do at every close: exit, stop, target, entry and skips.
"""

import math
from dataclasses import replace

import pandas as pd
import pytest

from desk.market_data.domain.bar import Timeframe
from desk.research.domain.engine import CloseDecision, run_backtest
from desk.strategies.domain.session import BarDecision, SessionState, StrategySession
from desk.strategies.domain.spec import Strategy
from tests.bar_fixtures import gappy_bars
from tests.research.domain.test_engine_baselines import CONFIG, EURUSD, RUNNABLE, baseline

FRAME_BARS = {Timeframe.M15: 3500, Timeframe.H1: 3500, Timeframe.H4: 3500, Timeframe.D1: 1800}
REL = 1e-9
# Fills to evaluate an entry's stop at: around where EURUSD trades in the fixtures.
FILLS = (0.95, 1.10, 1.25)


def same(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return (math.isnan(a) and math.isnan(b)) or a == pytest.approx(b, rel=REL, abs=1e-12)


def assert_same_decision(rolling: BarDecision, engine: BarDecision, where: str) -> None:
    assert rolling.close_reason == engine.close_reason, where
    assert same(rolling.stop, engine.stop), (where, rolling.stop, engine.stop)
    assert same(rolling.target, engine.target), (where, rolling.target, engine.target)
    assert same(rolling.best_price, engine.best_price), where
    assert rolling.skips == engine.skips, where
    assert (rolling.entry is None) == (engine.entry is None), where
    if rolling.entry is not None and engine.entry is not None:
        assert rolling.entry.side is engine.entry.side, where
        assert rolling.entry.signal_time == engine.entry.signal_time, where
        for fill in FILLS:
            assert same(rolling.entry.stop_for(fill), engine.entry.stop_for(fill)), (where, fill)


def engine_trace(strategy: Strategy, bars: pd.DataFrame) -> list[CloseDecision]:
    trace: list[CloseDecision] = []
    run_backtest(strategy, bars, EURUSD, CONFIG, trace=trace)
    return trace


def interesting(step: CloseDecision) -> bool:
    d = step.decision
    return bool(step.position or d.entry or d.skips or d.close_reason or step.index % 13 == 0)


@pytest.mark.parametrize("name", RUNNABLE)
def test_rolling_windows_reproduce_the_engine_decisions(name: str) -> None:
    strategy = baseline(name)
    timeframe = strategy.spec.timeframe
    bars = gappy_bars(FRAME_BARS[timeframe], timeframe, seed=3)
    session = StrategySession(strategy, EURUSD, timeframe)
    window = session.warmup_bars
    trace = [s for s in engine_trace(strategy, bars) if s.index >= window - 1]
    chosen = [s for s in trace if interesting(s)]
    assert len(chosen) > 100, "the sample must be large"
    # Guards against passing vacuously: every kind of decision is in the sample.
    assert any(s.decision.entry for s in chosen), name
    assert any(s.position for s in chosen), name
    assert any(s.decision.close_reason or s.decision.stop or s.decision.target for s in chosen)

    for step in chosen:
        start = step.index - window + 1
        rolling_bars = bars.iloc[start : step.index + 1]
        position = step.position
        if position is not None:
            position = replace(
                position,
                signal_index=position.signal_index - start,
                entry_index=position.entry_index - start,
            )
        # A fresh state each time: a restarted desk, which only has the window to go on.
        rolling = session.on_bar_close(rolling_bars, position, SessionState())
        assert not rolling.warming_up
        assert_same_decision(rolling, step.decision, f"{name} bar {step.index}")


def test_threading_the_state_through_every_bar_gives_the_same_entries() -> None:
    # london_breakout trades once per side per UTC day: the state carries that day to day.
    name = "london_breakout"
    strategy = baseline(name)
    bars = gappy_bars(FRAME_BARS[Timeframe.M15], Timeframe.M15, seed=3)
    session = StrategySession(strategy, EURUSD, Timeframe.M15)
    window = session.warmup_bars
    trace = {s.index: s for s in engine_trace(strategy, bars)}
    state = SessionState()
    entries = 0
    for i in range(window - 1, window + 900):
        decision = session.on_bar_close(bars.iloc[i - window + 1 : i + 1], None, state)
        state = decision.state
        engine = trace[i].decision
        assert (decision.entry is None) == (engine.entry is None), i
        if decision.entry is not None and engine.entry is not None:
            entries += 1
            assert decision.entry.side is engine.entry.side
            assert decision.entry.signal_time == engine.entry.signal_time
    assert entries >= 2


@pytest.mark.parametrize("name", RUNNABLE)
def test_the_session_refuses_to_decide_on_less_than_its_warmup(name: str) -> None:
    # The session refuses to decide on less than its warm-up, whatever the signals say.
    strategy = baseline(name)
    timeframe = strategy.spec.timeframe
    bars = gappy_bars(FRAME_BARS[timeframe], timeframe, seed=3)
    session = StrategySession(strategy, EURUSD, timeframe)
    short = bars.iloc[: session.warmup_bars - 1]
    assert session.on_bar_close(short, None, SessionState()).warming_up
    assert not session.on_bar_close(
        bars.iloc[: session.warmup_bars], None, SessionState()
    ).warming_up
