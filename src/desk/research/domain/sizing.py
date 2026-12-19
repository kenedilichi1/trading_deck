"""Fixed-fractional position sizing, the leverage cap, and quote-to-account conversion.

A full stop-out (without a gap) must cost at most the risk budget: the stop distance, the
slippage on the stop fill and the commission both ways all come out of it. The notional
in the account currency is capped at `max_leverage` x equity.
"""

import math
from collections.abc import Callable

from desk.market_data.domain.instrument import Instrument

# Float noise can leave e.g. 24.999999999996 unit steps where the exact answer is 25.
_STEP_TOLERANCE = 1e-9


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


def stop_out_loss_per_unit(
    entry: float,
    stop: float,
    *,
    slippage: float,
    commission_per_unit: float,
    rate: Callable[[float], float],
) -> float:
    """Account currency lost per unit when the trade exits at its stop less slippage
    (no gap), converted at that exit price, plus commission on entry and exit."""
    direction = 1.0 if entry > stop else -1.0  # +1 for a long (stop below the entry)
    exit_price = stop - direction * slippage
    return abs(entry - exit_price) * rate(exit_price) + 2 * commission_per_unit


def position_units(
    equity: float,
    risk_pct: float,
    loss_per_unit: float,
    *,
    notional_per_unit: float,
    max_leverage: float,
    unit_step: int,
) -> int:
    """The most units, in whole unit steps, such that a full stop-out loses at most
    risk_pct of equity and the notional is at most max_leverage x equity. Never negative.

    `loss_per_unit` is stop_out_loss_per_unit(...); `notional_per_unit` is one unit of the
    base currency in the account currency (price x rate at the fill).
    """
    if equity <= 0 or loss_per_unit <= 0 or notional_per_unit <= 0:
        return 0
    by_risk = equity * risk_pct / 100 / loss_per_unit
    by_leverage = max_leverage * equity / notional_per_unit
    steps = min(by_risk, by_leverage) / unit_step
    return max(0, math.floor(steps + _STEP_TOLERANCE)) * unit_step
