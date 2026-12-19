"""Fixed-fractional position sizing and quote-to-account currency conversion."""

import math
from collections.abc import Callable

from desk.market_data.domain.instrument import Instrument

# Float noise can leave e.g. 24.999999999996 unit steps where the exact answer is 25.
_STEP_TOLERANCE = 1e-6


class UnsupportedConversion(ValueError):
    pass


def _one(price: float) -> float:
    return 1.0


def _inverse(price: float) -> float:
    return 1.0 / price


def quote_to_account(instrument: Instrument, account_currency: str) -> Callable[[float], float]:
    """Returns rate(price): account currency per unit of quote currency at that pair price.

    Quote is the account currency: 1. Base is the account currency: 1 / price. Crosses
    (neither side is the account currency) need a second pair's prices; not in M1.
    """
    if instrument.quote == account_currency:
        return _one
    if instrument.base == account_currency:
        return _inverse
    raise UnsupportedConversion(
        f"{instrument.symbol}: P&L in {instrument.quote} can't be converted to"
        f" {account_currency} without a second pair (not supported in M1)"
    )


def position_units(
    equity: float, risk_pct: float, entry: float, stop: float, rate: float, *, unit_step: int
) -> int:
    """floor(equity * risk% / (|entry - stop| * rate) / unit_step) * unit_step, never negative."""
    risk_per_unit = abs(entry - stop) * rate
    if equity <= 0 or risk_per_unit <= 0:
        return 0
    steps = equity * risk_pct / 100 / risk_per_unit / unit_step
    return max(0, math.floor(steps + _STEP_TOLERANCE)) * unit_step
