"""Turning the strategy's float levels into prices on the instrument's grid."""

from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN, Decimal

from desk.market_data.domain.instrument import Instrument
from desk.shared.domain.primitives import Side

# Float arithmetic leaves noise (1.0980999999999999); it is cut off before snapping to the tick
# so that noise can never move a level by a whole tick.
_NOISE = Decimal("1e-10")


def _clean(value: float) -> Decimal:
    return Decimal(repr(value)).quantize(_NOISE)


def stop_on_grid(value: float, side: Side, instrument: Instrument) -> Decimal:
    """A stop on the tick grid, rounded toward the entry (tighter): up for a buy, down for a
    sell. `value` must be finite."""
    rounding = ROUND_CEILING if side is Side.BUY else ROUND_FLOOR
    return _clean(value).quantize(instrument.tick, rounding=rounding)


def target_on_grid(value: float, instrument: Instrument) -> Decimal:
    """A take-profit on the tick grid, to the nearest tick. `value` must be finite."""
    return _clean(value).quantize(instrument.tick, rounding=ROUND_HALF_EVEN)
