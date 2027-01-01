"""One closed futures position as the exchange reports it (read-only history)."""

from decimal import Decimal

from pydantic import Field

from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime


class PositionClose(Record):
    """A position's close as the exchange recorded it. `side` is the side of the position that
    was closed (BUY = a long). `qty` is in base units; money is in USDT.
    `pnl_usdt` is the exchange's net figure (price pnl plus funding plus fees)."""

    symbol: str
    side: Side
    opened_at: UtcDatetime | None
    closed_at: UtcDatetime
    qty: Decimal = Field(gt=0, allow_inf_nan=False)
    entry_price: Decimal = Field(gt=0, allow_inf_nan=False)
    exit_price: Decimal = Field(gt=0, allow_inf_nan=False)
    pnl_usdt: Decimal = Field(allow_inf_nan=False)
    fees_usdt: Decimal = Field(ge=0, allow_inf_nan=False)
    funding_usdt: Decimal = Field(default=Decimal(0), allow_inf_nan=False)
    text: str = ""
