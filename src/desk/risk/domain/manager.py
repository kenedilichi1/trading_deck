"""The risk manager: the last word on every trade. Pure, Decimal throughout.

The checks run in the order of docs/M2-DESIGN.md and the first failure rejects with its
reason. A hit drawdown limit asks the caller to engage the kill switch whatever rejected
first, so an earlier failure can never hide it.
"""

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from decimal import ROUND_FLOOR, Decimal, localcontext
from typing import Literal, Self

from pydantic import Field, model_validator

from desk.market_data.domain.instrument import INSTRUMENTS, Instrument
from desk.market_data.domain.quote import Quote
from desk.risk.domain.book import RiskBook
from desk.risk.domain.policy import RiskPolicy
from desk.risk.domain.sizing import (
    Sizing,
    UnsupportedConversion,
    risk_at_stop,
    size_position,
    units_for_risk,
)
from desk.risk.domain.verdict import RiskVerdict
from desk.shared.domain.primitives import Price, Side
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime
from desk.trading.domain.account import AccountState
from desk.trading.domain.position import Position

ShockLevel = Literal["none", "elevated", "severe"]
LossLimit = Literal["daily", "weekly", "drawdown"]


class CurrencyEvents(Record):
    """News state of one currency at one instant (from the MarketEvents port)."""

    blackout: bool = False
    shock: ShockLevel = "none"


class TradeProposal(Record):
    """A trade the desk wants to open, before the risk manager sizes it."""

    symbol: str
    side: Side
    entry_price: Price  # expected fill: the ask for a buy, the bid for a sell
    stop_price: Price
    take_profit_price: Price | None = None
    size_multiplier: Decimal = Field(ge=0, le=1, allow_inf_nan=False)  # the desk only reduces
    strategy: str
    signal_time: UtcDatetime

    @model_validator(mode="after")
    def _levels_on_correct_side(self) -> Self:
        sign = self.side.sign
        if sign * (self.entry_price - self.stop_price) <= 0:
            raise ValueError("stop must be on the losing side of the entry price")
        tp = self.take_profit_price
        if tp is not None and sign * (tp - self.entry_price) <= 0:
            raise ValueError("take profit must be on the winning side of the entry price")
        return self


class RiskSettings(Record):
    """Operational settings beside the owner's policy. Cost defaults match research's."""

    max_quote_age: int = Field(default=30, gt=0)  # seconds
    min_stop_pips: Decimal = Field(default=Decimal("1.0"), ge=0, allow_inf_nan=False)
    slippage_pips: Decimal = Field(default=Decimal("0.2"), ge=0, allow_inf_nan=False)
    # Account currency per side per 100,000 units.
    commission_per_lot: Decimal = Field(default=Decimal("3.5"), ge=0, allow_inf_nan=False)


class Evaluation(Record):
    verdict: RiskVerdict
    engage_kill_switch: bool = False  # the drawdown limit is hit: the caller engages it
    loss_limit: LossLimit | None = None  # the loss limit that is hit, for the journal


class _Rejected(Exception):
    def __init__(self, reason: str, loss_limit: LossLimit | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.loss_limit = loss_limit


def evaluate(
    proposal: TradeProposal,
    policy: RiskPolicy,
    book: RiskBook,
    account: AccountState,
    positions: Sequence[Position],
    quotes: Mapping[str, Quote],
    now: datetime,
    events: Mapping[str, CurrencyEvents],
    settings: RiskSettings,
    *,
    kill_switch_engaged: bool,
) -> Evaluation:
    """Approve and size the proposal, or reject it with the first failing check's reason.

    `book` is brought up to date with `account` at `now` before the loss limits are read
    (the caller still persists its own update). `positions` are every open position of the
    account; `events` must hold the news state of both of the pair's currencies.
    Raises ValueError if the book belongs to another account or is newer than `now`.
    """
    current = book.update(account, now)
    equity = account.equity
    drawdown = current.drawdown_hit(policy, equity)
    drawdown_reason = (
        f"drawdown limit hit: equity {equity} is at or below"
        f" {policy.loss_limits.max_drawdown_pct}% under the peak {current.peak_equity}"
    )
    checks: Sequence[Callable[[], None]] = (
        lambda: _kill_switch(kill_switch_engaged),
        lambda: _leverage_cap(policy),
        lambda: _pair(proposal, policy),
        lambda: _quote(proposal, quotes, now, settings),
        lambda: _loss_limits(policy, current, account, drawdown_reason),
        lambda: _open_trades(policy, positions),
    )
    try:
        for check in checks:
            check()
        instrument = INSTRUMENTS[proposal.symbol]  # allowed pairs are known instruments
        shock_multiplier, notes = _news(instrument, policy, events)
        sizing = _size(proposal, instrument, policy, account, settings, shock_multiplier)
        units, exposure_notes = _exposure(instrument, policy, account, positions, settings, sizing)
    except _Rejected as rejection:
        reasons = [rejection.reason]
        if drawdown and rejection.loss_limit != "drawdown":
            reasons.append(drawdown_reason)
        return Evaluation(
            verdict=RiskVerdict(approved=False, units=0, reasons=tuple(reasons)),
            engage_kill_switch=drawdown,
            loss_limit=rejection.loss_limit or ("drawdown" if drawdown else None),
        )

    notes += exposure_notes
    if sizing.capped_by_leverage:
        notes.append(f"size capped by the leverage cap {policy.leverage.max_leverage}:1")
    at_stop = units * sizing.loss_per_unit
    currency = equity.currency
    notes.append(
        f"approved {units} units: {at_stop:.2f} {currency} at stop within the"
        f" {sizing.budget:.2f} {currency} budget"
    )
    return Evaluation(verdict=RiskVerdict(approved=True, units=units, reasons=tuple(notes)))


# --- the checks, in order -------------------------------------------------------------------


def _kill_switch(engaged: bool) -> None:
    if engaged:
        raise _Rejected("kill switch engaged: no new orders")


def _leverage_cap(policy: RiskPolicy) -> None:
    if policy.leverage.max_leverage is None:
        raise _Rejected("owner has not set a leverage cap (leverage.max_leverage)")


def _pair(proposal: TradeProposal, policy: RiskPolicy) -> None:
    if proposal.symbol not in policy.allowed_pairs:
        raise _Rejected(f"{proposal.symbol} is not in allowed_pairs")


def _quote(
    proposal: TradeProposal, quotes: Mapping[str, Quote], now: datetime, settings: RiskSettings
) -> None:
    quote = quotes.get(proposal.symbol)
    if quote is None:
        raise _Rejected(f"no quote for {proposal.symbol}")
    age = now - quote.time
    limit = timedelta(seconds=settings.max_quote_age)
    if age > limit:
        raise _Rejected(
            f"stale quote for {proposal.symbol}: {age.total_seconds()} s old"
            f" (max {settings.max_quote_age} s)"
        )
    if -age > limit:
        raise _Rejected(
            f"quote for {proposal.symbol} is {(-age).total_seconds()} s ahead of now"
            f" (max {settings.max_quote_age} s)"
        )


def _loss_limits(
    policy: RiskPolicy, book: RiskBook, account: AccountState, drawdown_reason: str
) -> None:
    equity = account.equity
    limits = policy.loss_limits
    if book.daily_limit_hit(policy, equity):
        raise _Rejected(
            f"daily loss limit hit: equity {equity} is at or below {limits.daily_pct}% under"
            f" the day-start {book.day_start_equity}; no new trades until the next trade date",
            "daily",
        )
    if book.weekly_limit_hit(policy, equity):
        raise _Rejected(
            f"weekly loss limit hit: equity {equity} is at or below {limits.weekly_pct}% under"
            f" the week-start {book.week_start_equity}; no new trades until Sunday 17:00"
            " New York",
            "weekly",
        )
    if book.drawdown_hit(policy, equity):
        raise _Rejected(drawdown_reason, "drawdown")


def _open_trades(policy: RiskPolicy, positions: Sequence[Position]) -> None:
    limit = policy.exposure.max_open_trades
    if len(positions) >= limit:
        raise _Rejected(f"{len(positions)} open trades: max_open_trades {limit} reached")


def _news(
    instrument: Instrument, policy: RiskPolicy, events: Mapping[str, CurrencyEvents]
) -> tuple[Decimal, list[str]]:
    """The shock size multiplier and its notes; rejects on a blackout or a severe shock."""
    multiplier, notes = Decimal(1), []
    for currency in (instrument.base, instrument.quote):
        state = events.get(currency)
        if state is None:
            raise _Rejected(f"no market-event data for {currency}")
        if state.blackout:
            raise _Rejected(f"news blackout on {currency}")
        if state.shock == "severe":
            raise _Rejected(f"severe shock on {currency}: no new trades")
        if state.shock == "elevated":
            multiplier = policy.shock.elevated_size_multiplier
            notes.append(f"elevated shock on {currency}: size x {multiplier}")
    return multiplier, notes


def _size(
    proposal: TradeProposal,
    instrument: Instrument,
    policy: RiskPolicy,
    account: AccountState,
    settings: RiskSettings,
    shock_multiplier: Decimal,
) -> Sizing:
    max_leverage = policy.leverage.max_leverage
    assert max_leverage is not None  # checked by _leverage_cap
    try:
        sizing = size_position(
            instrument,
            side=proposal.side,
            entry=proposal.entry_price,
            stop=proposal.stop_price,
            equity=account.equity,
            risk_pct=policy.per_trade.risk_pct,
            multiplier=proposal.size_multiplier * shock_multiplier,
            max_leverage=max_leverage,
            slippage_pips=settings.slippage_pips,
            commission_per_lot=settings.commission_per_lot,
            min_stop_pips=settings.min_stop_pips,
        )
    except UnsupportedConversion as e:
        raise _Rejected(str(e)) from e
    if sizing.rejection is not None:
        raise _Rejected(sizing.rejection)
    return sizing


def _exposure(
    instrument: Instrument,
    policy: RiskPolicy,
    account: AccountState,
    positions: Sequence[Position],
    settings: RiskSettings,
    sizing: Sizing,
) -> tuple[int, list[str]]:
    """Reduce units so each of the pair's currencies keeps its open risk at stop within
    max_risk_per_currency_pct of equity; reject if that leaves less than min_units."""
    equity = account.equity
    with localcontext() as ctx:
        ctx.rounding = ROUND_FLOOR
        cap = equity.amount * policy.exposure.max_risk_per_currency_pct / 100
    open_risk = _open_risk_by_currency(positions, equity.currency, settings)
    units, notes = sizing.units, []
    for currency in (instrument.base, instrument.quote):
        taken = open_risk.get(currency, Decimal(0))
        fits = units_for_risk(cap - taken, sizing.loss_per_unit, unit_step=instrument.unit_step)
        if fits >= units:
            continue
        if fits < instrument.min_units:
            raise _Rejected(
                f"{currency} exposure cap: open risk {taken:.2f} {equity.currency} at stop"
                f" leaves no room for {instrument.min_units} units within"
                f" {cap:.2f} {equity.currency}"
                f" ({policy.exposure.max_risk_per_currency_pct}% of equity)"
            )
        notes.append(
            f"units reduced from {units} to {fits} to fit the {currency} exposure cap"
            f" ({taken:.2f} of {cap:.2f} {equity.currency} already at risk)"
        )
        units = fits
    return units, notes


def _open_risk_by_currency(
    positions: Sequence[Position], account_currency: str, settings: RiskSettings
) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = {}
    for p in positions:
        instrument = INSTRUMENTS.get(p.symbol)
        if instrument is None:
            raise _Rejected(f"can't measure the open risk of position {p.id} on {p.symbol}")
        try:
            risk = risk_at_stop(
                instrument,
                account_currency,
                side=p.side,
                units=p.units,
                entry=p.entry_price,
                stop=p.stop_price,
                slippage_pips=settings.slippage_pips,
                commission_per_lot=settings.commission_per_lot,
            )
        except UnsupportedConversion as e:
            raise _Rejected(f"can't measure the open risk of position {p.id}: {e}") from e
        for currency in (instrument.base, instrument.quote):
            totals[currency] = totals.get(currency, Decimal(0)) + risk
    return totals
