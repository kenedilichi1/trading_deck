"""One closed futures position as the exchange reports it (read-only history)."""

from datetime import UTC, datetime
from decimal import Decimal

from pydantic import Field

from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class PositionClose(Record):
    """A position's close as the exchange recorded it. `side` is the side of the position that
    was closed (BUY = a long). `qty` is in base units; money is in USDT.
    `pnl_usdt` is the exchange's net figure (price pnl plus funding plus fees). `fees_usdt` keeps
    the exchange's sign: a positive number is a cost and a negative one is a maker rebate.
    `price_pnl_usdt` is the exchange's own price pnl, used to cross-check the price mapping;
    `price_mapping_suspect` is set when the entry and exit prices disagree with it."""

    symbol: str
    side: Side
    opened_at: UtcDatetime | None
    closed_at: UtcDatetime
    qty: Decimal = Field(gt=0, allow_inf_nan=False)
    entry_price: Decimal = Field(gt=0, allow_inf_nan=False)
    exit_price: Decimal = Field(gt=0, allow_inf_nan=False)
    pnl_usdt: Decimal = Field(allow_inf_nan=False)
    fees_usdt: Decimal = Field(allow_inf_nan=False)
    funding_usdt: Decimal = Field(default=Decimal(0), allow_inf_nan=False)
    text: str = ""
    price_pnl_usdt: Decimal | None = Field(default=None, allow_inf_nan=False)
    price_mapping_suspect: bool = False

    @property
    def natural_key(self) -> tuple[str, str, datetime | None, datetime]:
        """What identifies one exchange close, so a revised row replaces the earlier one."""
        return (self.symbol, self.side.value, self.opened_at, self.closed_at)

    @property
    def sort_key(self) -> tuple[datetime, str, str, datetime]:
        """A deterministic order: close time, symbol, side, then first-open time."""
        return (self.closed_at, self.symbol, self.side.value, self.opened_at or _EPOCH)


class PositionCloseFetch(Record):
    """The closes read from the exchange plus one warning per row that was skipped."""

    closes: tuple[PositionClose, ...]
    warnings: tuple[str, ...] = ()
