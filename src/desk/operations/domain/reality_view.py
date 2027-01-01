"""The reality view: re-price each ledger trade as if it had run on a small account (pure).

Analytics only. It reuses the crypto sizer's loss model and the fee gate, and it never feeds a
trading decision, an order size or a risk check."""

from collections.abc import Iterable
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from pydantic import Field

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.operations.domain.trade_ledger import R_PLACES, LedgerTrade
from desk.risk.domain.crypto_policy import passes_fee_and_rr_gate
from desk.risk.domain.crypto_sizing import crypto_stop_out_loss_per_unit
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

_PCT = Decimal(100)
_BPS = Decimal(10_000)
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
    daily_loss_pct: Decimal = Field(default=Decimal("6"), gt=0, allow_inf_nan=False)
    weekly_loss_pct: Decimal = Field(default=Decimal("12"), gt=0, allow_inf_nan=False)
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


class CurveSkips(Record):
    """Why trades were left off the curve, by reason."""

    unplaceable: int = 0  # the exchange minimums make the smallest order too big for the account
    fee_gate: int = 0  # the fee gate would have refused it
    unpriced: int = 0  # no exit price, so no pnl
    after_daily_stop: int = 0  # opened after the UTC day's loss limit was hit
    after_weekly_stop: int = 0  # opened after the week's (Monday 00:00 UTC) loss limit was hit
    after_drawdown_stop: int = 0  # opened after the curve hit the micro max drawdown

    @property
    def total(self) -> int:
        return (
            self.unplaceable
            + self.fee_gate
            + self.unpriced
            + self.after_daily_stop
            + self.after_weekly_stop
            + self.after_drawdown_stop
        )


class CapitalCurve(Record):
    start_equity_usdt: Decimal
    points: tuple[CurvePoint, ...]
    trades_taken: int
    skips: CurveSkips
    stopped_at: UtcDatetime | None

    @property
    def trades_skipped(self) -> int:
        return self.skips.total


def curve_model_text(rules: RealityRules) -> str:
    """What the curve models, so the owner knows what it leaves out."""
    return (
        f"fixed ${rules.capital_usdt:g} size per trade (no compounding); fee gate and exchange "
        "minimums applied; micro drawdown, daily and weekly loss stops; "
        "no concurrency or group-risk limits"
    )


def _snap(quantity: Decimal, step: Decimal, rounding: str) -> Decimal:
    return (quantity / step).to_integral_value(rounding=rounding) * step


def unplaceable_reality(reason: str) -> TradeReality:
    """A trade that cannot be re-priced at all, with the reason."""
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
        return unplaceable_reality(f"unknown instrument {trade.symbol}")
    entry, stop = trade.entry_price, trade.initial_stop
    stop_distance = abs(entry - stop)
    if stop_distance <= 0:
        return unplaceable_reality("no stop distance")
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
    try:
        gate_ok, _ = passes_fee_and_rr_gate(
            side=trade.side,
            entry=entry,
            stop=stop,
            target=target,
            round_trip_fee_rate=fee * 2,
            min_fee_multiple=rules.min_fee_multiple,
            min_reward_risk=rules.min_reward_risk,
        )
    except ValueError:
        return unplaceable_reality(f"no valid target to check the fee gate (target {target:.2f})")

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
        slip = rules.slippage_bps / _BPS
        # Slippage works against the trade on both fills, as it does in the sizing above.
        fill_entry = entry * (1 + trade.side.sign * slip)
        fill_exit = trade.exit_price * (1 - trade.side.sign * slip)
        gross = trade.side.sign * (fill_exit - fill_entry) * qty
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


def _loss_limit_hit(
    taken: list[tuple[datetime, Decimal]],
    capital: Decimal,
    period_start: datetime,
    at: datetime,
    limit_pct: Decimal,
) -> bool:
    """True when the pnl realised from `period_start` to `at` is a loss of `limit_pct` of the
    equity at `period_start`. `taken` is (closed_at, pnl) of the trades already on the curve."""
    start_equity = capital + sum((p for t, p in taken if t < period_start), Decimal(0))
    realised = sum((p for t, p in taken if period_start <= t <= at), Decimal(0))
    return realised < 0 and -realised >= start_equity * limit_pct / _PCT


def build_capital_curve(
    trades: Iterable[tuple[LedgerTrade, TradeReality]], rules: RealityRules, start: datetime
) -> CapitalCurve:
    """The equity curve of the trades a small account could have taken, in close order,
    fixed-size (no compounding), starting at the capital.

    A trade is left off (and counted by reason) when it is unplaceable at the exchange minimums,
    when the fee gate fails, when it has no exit price, or when it opened after a stop: the micro
    daily loss limit (UTC day), the weekly loss limit (week from Monday 00:00 UTC), or the
    max-drawdown limit (the fall from the peak reaches `max_drawdown_pct`, or equity hits zero),
    after which the curve takes no more trades. Losses count once realised: a trade opened
    before an earlier trade's loss closed is not blocked by it. Concurrency and group-risk
    limits are not modelled."""
    ordered = sorted(trades, key=lambda pair: pair[0].closed_at)
    equity = peak = rules.capital_usdt
    points = [CurvePoint(time=start, equity_usdt=equity)]
    taken: list[tuple[datetime, Decimal]] = []
    counts = dict.fromkeys(CurveSkips.model_fields, 0)
    stopped_at: datetime | None = None
    for trade, reality in ordered:
        opened = trade.opened_at
        day_start = opened.replace(hour=0, minute=0, second=0, microsecond=0)
        week_start = day_start - timedelta(days=day_start.weekday())
        if not reality.placeable:
            counts["unplaceable"] += 1
        elif reality.fee_gate_passes is False:
            counts["fee_gate"] += 1
        elif reality.pnl_usdt is None:
            counts["unpriced"] += 1
        elif stopped_at is not None:
            counts["after_drawdown_stop"] += 1
        elif _loss_limit_hit(taken, rules.capital_usdt, day_start, opened, rules.daily_loss_pct):
            counts["after_daily_stop"] += 1
        elif _loss_limit_hit(taken, rules.capital_usdt, week_start, opened, rules.weekly_loss_pct):
            counts["after_weekly_stop"] += 1
        else:
            equity += reality.pnl_usdt
            peak = max(peak, equity)
            taken.append((trade.closed_at, reality.pnl_usdt))
            points.append(CurvePoint(time=trade.closed_at, equity_usdt=equity))
            if equity <= 0 or (peak - equity) / peak * _PCT >= rules.max_drawdown_pct:
                stopped_at = trade.closed_at
    return CapitalCurve(
        start_equity_usdt=rules.capital_usdt,
        points=tuple(points),
        trades_taken=len(taken),
        skips=CurveSkips(**counts),
        stopped_at=stopped_at,
    )
