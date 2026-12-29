"""Pure Decimal position sizing for crypto spot and perpetual futures.

Rounding always errs toward a smaller position: losses and notionals round up
(`ROUND_CEILING`), budgets and base quantities round down (`ROUND_FLOOR`) to
`instrument.qty_step`. Thus `qty * loss_per_unit <= budget` and
`qty * notional_per_unit <= max_leverage * equity` hold exactly.
"""

from collections.abc import Generator
from contextlib import contextmanager
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext

from desk.market_data.domain.instrument import Instrument
from desk.risk.domain.sizing import notional_per_unit, quote_to_account_rate
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record

_BPS_DIVISOR = Decimal(10_000)
_PCT_DIVISOR = Decimal(100)
_CRYPTO_MARKET_KINDS = frozenset({"crypto_spot", "crypto_perp"})


class CryptoSizing(Record):
    """The size of one crypto trade, or why it cannot be taken (then qty is 0)."""

    qty: Decimal
    loss_per_unit: Decimal
    budget: Decimal
    capped_by_leverage: bool
    rejection: str | None


@contextmanager
def _rounding(mode: str) -> Generator[None]:
    with localcontext() as ctx:
        ctx.rounding = mode
        yield


def _require_positive(value: Decimal, name: str) -> None:
    if not value.is_finite() or value <= 0:
        raise ValueError(f"{name} must be finite and > 0, got {value}")


def _require_non_negative(value: Decimal, name: str) -> None:
    if not value.is_finite() or value < 0:
        raise ValueError(f"{name} must be finite and >= 0, got {value}")


def _floor_to_step(quantity: Decimal, qty_step: Decimal) -> Decimal:
    if quantity <= 0 or qty_step <= 0:
        return Decimal(0)
    with _rounding(ROUND_FLOOR):
        steps = (quantity / qty_step).to_integral_value()
    if steps <= 0:
        return Decimal(0)
    return steps * qty_step


def crypto_stop_out_loss_per_unit(
    instrument: Instrument,
    account_currency: str,
    *,
    side: Side,
    entry: Decimal,
    stop: Decimal,
    slippage_bps: Decimal,
    entry_fee_rate: Decimal,
    exit_fee_rate: Decimal,
) -> Decimal:
    """Account currency lost per 1 base unit on full stop-out including slippage and fees.

    Rounded up (`ROUND_CEILING`) so position sizes never under-estimate stop-out loss.
    """
    _require_positive(entry, "entry")
    _require_positive(stop, "stop")
    _require_non_negative(slippage_bps, "slippage_bps")
    _require_non_negative(entry_fee_rate, "entry_fee_rate")
    _require_non_negative(exit_fee_rate, "exit_fee_rate")

    slippage_rate = slippage_bps / _BPS_DIVISOR
    exit_price = stop * (Decimal(1) - side.sign * slippage_rate)
    if exit_price <= 0:
        raise ValueError(
            f"stop-out exit_price must be > 0, got {exit_price}"
            f" (stop={stop}, slippage_bps={slippage_bps})"
        )

    entry_rate = quote_to_account_rate(instrument, account_currency, entry)
    exit_rate = quote_to_account_rate(instrument, account_currency, exit_price)
    entry_fee_conv = max(entry_rate, exit_rate)
    with _rounding(ROUND_CEILING):
        price_loss = side.sign * (entry - exit_price) * exit_rate
        fee_loss = entry * entry_fee_rate * entry_fee_conv + exit_price * exit_fee_rate * exit_rate
        return price_loss + fee_loss


def size_crypto_position(
    instrument: Instrument,
    *,
    side: Side,
    entry: Decimal,
    stop: Decimal,
    equity: Money,
    risk_pct: Decimal,
    multiplier: Decimal,
    max_leverage: Decimal,
    slippage_bps: Decimal,
    entry_fee_rate: Decimal,
    exit_fee_rate: Decimal,
    min_stop_pct: Decimal = Decimal("0.1"),
) -> CryptoSizing:
    """Size one crypto trade in fractional base units snapped to `instrument.qty_step`.

    Raises ValueError on invalid inputs or non-crypto instruments (fail-closed).
    Returns a rejected CryptoSizing (qty=0) when the stop is invalid/too close,
    equity/budget is non-positive, or the sized quantity falls below `instrument.min_qty`.
    """
    if instrument.market_kind not in _CRYPTO_MARKET_KINDS:
        raise ValueError(
            f"{instrument.symbol}: expected a crypto instrument, got market_kind="
            f"{instrument.market_kind!r}"
        )
    if instrument.min_qty is None or instrument.qty_step is None:
        raise ValueError(f"{instrument.symbol}: crypto instrument must define min_qty and qty_step")
    if not multiplier.is_finite() or multiplier < Decimal(0) or multiplier > Decimal(1):
        raise ValueError(f"multiplier must be in [0, 1], got {multiplier}")
    if not equity.amount.is_finite():
        raise ValueError(f"equity.amount must be finite, got {equity.amount}")

    _require_positive(risk_pct, "risk_pct")
    _require_positive(max_leverage, "max_leverage")
    _require_positive(entry, "entry")
    _require_positive(stop, "stop")
    _require_non_negative(slippage_bps, "slippage_bps")
    _require_non_negative(entry_fee_rate, "entry_fee_rate")
    _require_non_negative(exit_fee_rate, "exit_fee_rate")
    _require_non_negative(min_stop_pct, "min_stop_pct")

    currency = equity.currency
    per_unit = crypto_stop_out_loss_per_unit(
        instrument,
        currency,
        side=side,
        entry=entry,
        stop=stop,
        slippage_bps=slippage_bps,
        entry_fee_rate=entry_fee_rate,
        exit_fee_rate=exit_fee_rate,
    )
    with _rounding(ROUND_FLOOR):
        budget = equity.amount * risk_pct / _PCT_DIVISOR * multiplier

    def rejected(reason: str) -> CryptoSizing:
        return CryptoSizing(
            qty=Decimal(0),
            loss_per_unit=per_unit,
            budget=budget,
            capped_by_leverage=False,
            rejection=reason,
        )

    distance = side.sign * (entry - stop)
    if distance <= 0:
        return rejected(f"stop {stop} is on the wrong side of the {side} entry {entry}")

    distance_pct = abs(entry - stop) / entry * _PCT_DIVISOR
    if distance_pct < min_stop_pct:
        return rejected(
            f"stop distance {distance_pct:.4f}% is closer than min_stop_pct {min_stop_pct}%"
        )

    if equity.amount <= 0 or budget <= 0:
        return rejected(
            f"non-positive equity ({equity.amount} {currency}) or risk budget ({budget} {currency})"
        )
    if per_unit <= 0:
        return rejected(f"non-positive stop-out loss per unit ({per_unit})")

    qty_step = instrument.qty_step
    min_qty = instrument.min_qty

    with _rounding(ROUND_FLOOR):
        raw_by_risk = budget / per_unit
        raw_by_leverage = (
            max_leverage * equity.amount / notional_per_unit(instrument, currency, entry)
        )
    by_risk = _floor_to_step(raw_by_risk, qty_step)
    by_leverage = _floor_to_step(raw_by_leverage, qty_step)
    qty = min(by_risk, by_leverage)

    if qty < min_qty:
        return rejected(
            f"size {qty} is below min_qty {min_qty}"
            f" (budget {budget:.2f} {currency}, {per_unit} {currency} per unit at stop)"
        )

    return CryptoSizing(
        qty=qty,
        loss_per_unit=per_unit,
        budget=budget,
        capped_by_leverage=by_leverage < by_risk,
        rejection=None,
    )
