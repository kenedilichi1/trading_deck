"""Fixed-fractional position sizing in Decimal: the risk manager's formula.

A full stop-out (without a gap) must cost at most the risk budget: the stop distance, the
slippage on the stop fill and the commission both ways all come out of it. The notional in
the account currency is capped at `max_leverage` x equity.

Rounding always errs toward a smaller position: losses and notionals round up, budgets and
unit counts round down. So `units x loss_per_unit <= budget` holds exactly, not just within
float noise. The backtest engine sizes through this module too (one formula).
"""

from collections.abc import Generator
from contextlib import contextmanager
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext

from desk.market_data.domain.instrument import Instrument
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record

UNITS_PER_LOT = 100_000


class UnsupportedConversion(ValueError):
    """The pair's P&L can't be converted to the account currency without a second pair."""


class Sizing(Record):
    """The size of one trade, or why it can't be taken (then units is 0)."""

    units: int
    loss_per_unit: Decimal  # account currency lost per unit on a full stop-out
    budget: Decimal  # account currency the trade may lose
    capped_by_leverage: bool
    rejection: str | None


@contextmanager
def _rounding(mode: str) -> Generator[None]:
    with localcontext() as ctx:
        ctx.rounding = mode
        yield


def quote_to_account_rate(instrument: Instrument, account_currency: str, price: Decimal) -> Decimal:
    """Account currency per unit of the quote currency at that pair price.

    Quote is the account currency: 1. Base is the account currency: 1 / price. Crosses
    (neither side is the account currency) need a second pair's prices, which M2 doesn't have.
    """
    if instrument.quote == account_currency:
        return Decimal(1)
    if instrument.base == account_currency:
        with _rounding(ROUND_CEILING):
            return Decimal(1) / price
    raise UnsupportedConversion(
        f"{instrument.symbol}: P&L in {instrument.quote} can't be converted to"
        f" {account_currency} without a second pair (not supported yet)"
    )


def notional_per_unit(instrument: Instrument, account_currency: str, price: Decimal) -> Decimal:
    """One unit of the base currency in the account currency at that price (rounded up)."""
    if instrument.base == account_currency:
        return Decimal(1)
    rate = quote_to_account_rate(instrument, account_currency, price)
    with _rounding(ROUND_CEILING):
        return price * rate


def _net_loss_per_unit(
    instrument: Instrument,
    account_currency: str,
    side: Side,
    entry: Decimal,
    stop: Decimal,
    slippage_pips: Decimal,
    commission_per_lot: Decimal,
) -> Decimal:
    exit_price = stop - side.sign * slippage_pips * instrument.pip_size
    rate = quote_to_account_rate(instrument, account_currency, exit_price)
    with _rounding(ROUND_CEILING):
        return side.sign * (entry - exit_price) * rate + 2 * commission_per_lot / UNITS_PER_LOT


def stop_out_loss_per_unit(
    instrument: Instrument,
    account_currency: str,
    *,
    side: Side,
    entry: Decimal,
    stop: Decimal,
    slippage_pips: Decimal,
    commission_per_lot: Decimal,
) -> Decimal:
    """Account currency lost per unit when the trade exits at its stop less slippage (no
    gap), converted at that exit price, plus commission on entry and exit. Rounded up.

    `commission_per_lot` is in the account currency per side per 100,000 units.
    """
    return _net_loss_per_unit(
        instrument, account_currency, side, entry, stop, slippage_pips, commission_per_lot
    )


def risk_at_stop(
    instrument: Instrument,
    account_currency: str,
    *,
    side: Side,
    units: int,
    entry: Decimal,
    stop: Decimal,
    slippage_pips: Decimal,
    commission_per_lot: Decimal,
) -> Decimal:
    """What an open position still loses if stopped out: zero once the stop locks in enough
    profit to cover the costs."""
    per_unit = _net_loss_per_unit(
        instrument, account_currency, side, entry, stop, slippage_pips, commission_per_lot
    )
    return units * max(Decimal(0), per_unit)


def _floor_to_step(quantity: Decimal, unit_step: int) -> int:
    with _rounding(ROUND_FLOOR):
        steps = (quantity / unit_step).to_integral_value()
    return max(0, int(steps)) * unit_step


def units_for_risk(budget: Decimal, loss_per_unit: Decimal, *, unit_step: int) -> int:
    """The most whole unit steps whose full stop-out loses at most `budget`. Never negative."""
    if budget <= 0 or loss_per_unit <= 0:
        return 0
    with _rounding(ROUND_FLOOR):
        quantity = budget / loss_per_unit
    return _floor_to_step(quantity, unit_step)


def units_for_leverage(
    equity: Decimal, max_leverage: Decimal, notional_per_unit: Decimal, *, unit_step: int
) -> int:
    """The most whole unit steps whose notional is at most max_leverage x equity."""
    if equity <= 0 or notional_per_unit <= 0:
        return 0
    with _rounding(ROUND_FLOOR):
        quantity = max_leverage * equity / notional_per_unit
    return _floor_to_step(quantity, unit_step)


def size_position(
    instrument: Instrument,
    *,
    side: Side,
    entry: Decimal,
    stop: Decimal,
    equity: Money,
    risk_pct: Decimal,
    multiplier: Decimal,
    max_leverage: Decimal,
    slippage_pips: Decimal,
    commission_per_lot: Decimal,
    min_stop_pips: Decimal,
) -> Sizing:
    """Size one trade: `floor(equity x risk_pct/100 x multiplier / loss_per_unit)` to the
    unit step, capped by leverage. Rejects a stop on the wrong side of the entry, a stop
    closer than `min_stop_pips`, and a size below the instrument's minimum.

    `multiplier` is every size multiplier combined (desk x shock), each in [0, 1].
    Raises UnsupportedConversion for a pair whose P&L can't reach the account currency.
    """
    currency = equity.currency
    per_unit = stop_out_loss_per_unit(
        instrument,
        currency,
        side=side,
        entry=entry,
        stop=stop,
        slippage_pips=slippage_pips,
        commission_per_lot=commission_per_lot,
    )
    with _rounding(ROUND_FLOOR):
        budget = equity.amount * risk_pct / 100 * multiplier

    def rejected(reason: str) -> Sizing:
        return Sizing(
            units=0,
            loss_per_unit=per_unit,
            budget=budget,
            capped_by_leverage=False,
            rejection=reason,
        )

    distance = side.sign * (entry - stop)
    if distance <= 0:
        return rejected(f"stop {stop} is on the wrong side of the {side} entry {entry}")
    distance_pips = distance / instrument.pip_size
    if distance_pips < min_stop_pips:
        return rejected(
            f"stop {distance_pips} pips from entry is closer than min_stop_pips {min_stop_pips}"
        )

    by_risk = units_for_risk(budget, per_unit, unit_step=instrument.unit_step)
    by_leverage = units_for_leverage(
        equity.amount,
        max_leverage,
        notional_per_unit(instrument, currency, entry),
        unit_step=instrument.unit_step,
    )
    units = min(by_risk, by_leverage)
    if units < instrument.min_units:
        return rejected(
            f"size {units} units is below min_units {instrument.min_units}"
            f" (budget {budget:.2f} {currency}, {per_unit} {currency} per unit at stop)"
        )
    return Sizing(
        units=units,
        loss_per_unit=per_unit,
        budget=budget,
        capped_by_leverage=by_leverage < by_risk,
        rejection=None,
    )
