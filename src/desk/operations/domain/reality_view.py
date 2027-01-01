"""The reality view: re-price each ledger trade as if it had run on a small account (pure).

Analytics only. It reuses the crypto sizer's loss model and the fee gate, and it never feeds a
trading decision, an order size or a risk check."""

from collections.abc import Iterable
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from pydantic import Field

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.operations.domain.trade_ledger import R_PLACES, LedgerTrade
from desk.risk.domain.crypto_policy import passes_fee_and_rr_gate
from desk.risk.domain.crypto_sizing import crypto_stop_out_loss_per_unit
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

_PCT = Decimal(100)
_RISK_PLACES = Decimal("0.0001")


class VenueMinimums(Record):
    """What the exchange allows for one symbol. Quantities are in base units."""

    min_qty: Decimal = Field(gt=0, allow_inf_nan=False)
    qty_step: Decimal = Field(gt=0, allow_inf_nan=False)
    min_notional_usdt: Decimal = Field(default=Decimal(0), ge=0, allow_inf_nan=False)
    fee_rate: Decimal = Field(ge=0, allow_inf_nan=False)  # per side
    max_leverage: Decimal = Field(default=Decimal(1), gt=0, allow_inf_nan=False)


class RealityRules(Record):
    """The account size and the micro-mode rules the trades are re-priced under."""

    capital_usdt: Decimal = Field(gt=0, allow_inf_nan=False)
    base_risk_pct: Decimal = Field(gt=0, allow_inf_nan=False)
    max_risk_pct: Decimal = Field(gt=0, allow_inf_nan=False)
    min_fee_multiple: Decimal = Field(gt=0, allow_inf_nan=False)
    min_reward_risk: Decimal = Field(gt=0, allow_inf_nan=False)
    max_drawdown_pct: Decimal = Field(gt=0, allow_inf_nan=False)
    slippage_bps: Decimal = Field(default=Decimal("5"), ge=0, allow_inf_nan=False)


class TradeReality(Record):
    placeable: bool
    reason: str | None
    qty: Decimal | None
    effective_risk_pct: Decimal | None
    fee_share_of_r: Decimal | None
    fee_gate_passes: bool | None
    pnl_usdt: Decimal | None
    r_multiple: Decimal | None


class CurvePoint(Record):
    time: UtcDatetime
    equity_usdt: Decimal


class CapitalCurve(Record):
    start_equity_usdt: Decimal
    points: tuple[CurvePoint, ...]
    trades_taken: int
    trades_skipped: int
    stopped_at: UtcDatetime | None


def _snap(quantity: Decimal, step: Decimal, rounding: str) -> Decimal:
    return (quantity / step).to_integral_value(rounding=rounding) * step


def _unplaceable(reason: str) -> TradeReality:
    return TradeReality(
        placeable=False,
        reason=reason,
        qty=None,
        effective_risk_pct=None,
        fee_share_of_r=None,
        fee_gate_passes=None,
        pnl_usdt=None,
        r_multiple=None,
    )


def reprice_trade(trade: LedgerTrade, minimums: VenueMinimums, rules: RealityRules) -> TradeReality:
    """Re-price `trade` on `rules.capital_usdt` under the micro-mode rules.

    Size is the micro base risk sized like the crypto sizer (stop-out loss including slippage and
    fees), floored to the lot step, then rounded UP to the exchange minimum (lot and notional).
    The trade is unplaceable when that size risks more than `max_risk_pct` of the capital or its
    notional exceeds the leverage cap. The fee gate uses the trade's target when it is known,
    else the smallest target the R:R rule accepts."""
    instrument = CRYPTO_INSTRUMENTS.get(trade.symbol)
    if instrument is None:
        return _unplaceable(f"unknown instrument {trade.symbol}")
    entry, stop = trade.entry_price, trade.initial_stop
    stop_distance = abs(entry - stop)
    if stop_distance <= 0:
        return _unplaceable("no stop distance")
    fee = minimums.fee_rate
    per_unit = crypto_stop_out_loss_per_unit(
        instrument,
        "USDT",
        side=trade.side,
        entry=entry,
        stop=stop,
        slippage_bps=rules.slippage_bps,
        entry_fee_rate=fee,
        exit_fee_rate=fee,
    )
    budget = rules.capital_usdt * rules.base_risk_pct / _PCT
    by_risk = _snap(budget / per_unit, minimums.qty_step, ROUND_FLOOR)
    by_notional = _snap(minimums.min_notional_usdt / entry, minimums.qty_step, ROUND_CEILING)
    qty = max(by_risk, by_notional, minimums.min_qty)
    risk_pct = qty * per_unit / rules.capital_usdt * _PCT
    fee_share = (entry * fee * 2 / stop_distance).quantize(_RISK_PLACES)
    target = trade.take_profit or entry + trade.side.sign * rules.min_reward_risk * stop_distance
    gate_ok, _ = passes_fee_and_rr_gate(
        side=trade.side,
        entry=entry,
        stop=stop,
        target=target,
        round_trip_fee_rate=fee * 2,
        min_fee_multiple=rules.min_fee_multiple,
        min_reward_risk=rules.min_reward_risk,
    )

    reason: str | None = None
    if risk_pct > rules.max_risk_pct:
        reason = (
            f"smallest order risks {risk_pct:.2f}% of ${rules.capital_usdt:g}, "
            f"over the {rules.max_risk_pct:g}% limit"
        )
    elif qty * entry * (1 + fee) > rules.capital_usdt * minimums.max_leverage:
        reason = f"notional ${qty * entry:.2f} exceeds the leverage cap on ${rules.capital_usdt:g}"

    pnl: Decimal | None = None
    r_multiple: Decimal | None = None
    if trade.exit_price is not None:
        gross = trade.side.sign * (trade.exit_price - entry) * qty
        pnl = gross - fee * (entry + trade.exit_price) * qty
        r_multiple = (pnl / (stop_distance * qty)).quantize(R_PLACES)
    return TradeReality(
        placeable=reason is None,
        reason=reason,
        qty=qty,
        effective_risk_pct=risk_pct,
        fee_share_of_r=fee_share,
        fee_gate_passes=gate_ok,
        pnl_usdt=pnl,
        r_multiple=r_multiple,
    )


def build_capital_curve(
    trades: Iterable[tuple[LedgerTrade, TradeReality]], rules: RealityRules, start: datetime
) -> CapitalCurve:
    """The equity curve of the placeable, priced trades in close order, fixed-size (no
    compounding), starting at the capital. It stops at the first point where the fall from the
    peak reaches the micro `max_drawdown_pct` (or equity hits zero); later trades are skipped."""
    ordered = sorted(trades, key=lambda pair: pair[0].closed_at)
    equity = peak = rules.capital_usdt
    points = [CurvePoint(time=start, equity_usdt=equity)]
    taken = skipped = 0
    stopped_at: datetime | None = None
    for trade, reality in ordered:
        if stopped_at is not None or not reality.placeable or reality.pnl_usdt is None:
            skipped += 1
            continue
        equity += reality.pnl_usdt
        peak = max(peak, equity)
        taken += 1
        points.append(CurvePoint(time=trade.closed_at, equity_usdt=equity))
        if equity <= 0 or (peak - equity) / peak * _PCT >= rules.max_drawdown_pct:
            stopped_at = trade.closed_at
    return CapitalCurve(
        start_equity_usdt=rules.capital_usdt,
        points=tuple(points),
        trades_taken=taken,
        trades_skipped=skipped,
        stopped_at=stopped_at,
    )
