"""A scripted StrategySession and its pieces, so loop and replay tests state the decision
they need instead of building a strategy that happens to produce it."""

from collections.abc import Callable

import pandas as pd

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import TradeState
from desk.strategies.domain.session import BarDecision, EntryIntent, SessionState, StrategySession
from tests.fake_blocks import ScriptedEntry
from tests.research.domain.test_engine import make_strategy
from tests.strategies.domain.test_session import fake_registry

# What decides for a call: (call number from 0, bars, position, state) -> decision
Rule = Callable[[int, pd.DataFrame, TradeState | None, SessionState], BarDecision]


class FixedStop:
    """A stop rule: `distance` from the price it is asked about, or whatever `override` says."""

    def __init__(self, distance: float = 0.0020, override: float | None = None) -> None:
        self.distance, self.override = distance, override

    def initial_stop(self, signal_index: int, side: Side, entry_price: float) -> float:
        if self.override is not None:
            return self.override
        return entry_price - side.sign * self.distance


def entry_on(
    bars: pd.DataFrame, side: Side = Side.BUY, stop: FixedStop | None = None
) -> EntryIntent:
    """An entry signalled by the last bar of `bars`."""
    last = len(bars) - 1
    return EntryIntent(
        side=side,
        signal_time=pd.Timestamp(bars.index[last]).to_pydatetime(),
        signal_index=last,
        stop_rule=stop or FixedStop(),
    )


class ScriptedSession(StrategySession):
    """Returns the scripted decisions in order (or what `rule` says), and remembers what it
    was asked. `hook` runs at the start of every call."""

    def __init__(self, *, lookback: int = 0, timeframe: Timeframe = Timeframe.H1) -> None:
        strategy = make_strategy(ScriptedEntry())
        super().__init__(
            strategy,
            INSTRUMENTS["EURUSD"],
            timeframe,
            registry=fake_registry(strategy, {"entry": lookback}),
        )
        self.script: list[BarDecision] = []
        self.rule: Rule | None = None
        self.hook: Callable[[], None] | None = None
        self.calls: list[tuple[pd.DataFrame, TradeState | None, SessionState]] = []

    def on_bar_close(
        self,
        bars: pd.DataFrame,
        position: TradeState | None,
        state: SessionState,
        rate_differential: object = None,
    ) -> BarDecision:
        if self.hook is not None:
            self.hook()
        number = len(self.calls)
        self.calls.append((bars, position, state))
        if self.script:
            return self.script.pop(0)
        if self.rule is not None:
            return self.rule(number, bars, position, state)
        return BarDecision(state=state)
