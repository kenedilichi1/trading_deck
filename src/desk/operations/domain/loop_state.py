"""What a desk loop remembers between bars (persisted, so a restart loses nothing)."""

from datetime import date

from pydantic import Field

from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime
from desk.strategies.domain.session import SessionState


class EntryMeta(Record):
    """What the broker's position does not carry about an open trade."""

    client_id: str
    side: Side
    signal_time: UtcDatetime  # open time of the bar that produced the signal
    entry_time: UtcDatetime
    initial_stop: float = Field(allow_inf_nan=False)  # stop_for(fill), unrounded
    best_price: float = Field(allow_inf_nan=False)  # most favourable price since entry


class LoopState(Record):
    account_id: str
    strategy: str
    symbol: str
    long_day: date | None = None  # SessionState: UTC day of the last permitted long signal
    short_day: date | None = None
    last_bar_close: UtcDatetime | None = None  # the last bar fully processed
    fills_cursor: UtcDatetime | None = None  # fills before this are journaled
    entries: tuple[EntryMeta, ...] = ()  # one per open position of this strategy
    updated_at: UtcDatetime

    @property
    def session(self) -> SessionState:
        return SessionState(long_day=self.long_day, short_day=self.short_day)

    def entry_for(self, client_id: str) -> EntryMeta | None:
        return next((e for e in self.entries if e.client_id == client_id), None)
