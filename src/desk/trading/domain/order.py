from pydantic import Field

from desk.shared.domain.primitives import Price, Side
from desk.shared.domain.record import Record


class OrderRequest(Record):
    """A market order. A stop-loss is required by type."""

    client_id: str  # idempotency key; a broker rejects a repeat
    symbol: str
    side: Side
    units: int = Field(gt=0)
    stop_price: Price
    take_profit_price: Price | None = None
