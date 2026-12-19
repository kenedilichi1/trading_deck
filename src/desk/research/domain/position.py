"""The open trade's mutable state inside the engine."""

from dataclasses import dataclass

from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import TradeState


@dataclass
class OpenPosition:
    side: Side
    signal_index: int
    entry_index: int
    entry_price: float
    initial_stop: float
    stop: float
    target: float | None
    best_price: float
    units: int
    entry_commission: float

    @property
    def is_long(self) -> bool:
        return self.side is Side.BUY

    def state(self) -> TradeState:
        return TradeState(
            side=self.side,
            signal_index=self.signal_index,
            entry_index=self.entry_index,
            entry_price=self.entry_price,
            initial_stop=self.initial_stop,
            stop=self.stop,
            target=self.target,
            best_price=self.best_price,
        )
