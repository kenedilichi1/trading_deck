"""Owner-controlled crypto risk policy, UTC risk book, and pure risk evaluator.

Completely isolated from Forex (`policy.py` / `book.py` / `manager.py`):
- Daily and weekly loss baselines roll at **00:00 UTC** (Monday 00:00 UTC for weekly),
  never 17:00 New York.
- Allowed pairs and correlated groups are restricted strictly to `CRYPTO_INSTRUMENTS`.
- Fail-closed checks run in fixed order; max drawdown sets `triggers_kill_switch=True`.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_FLOOR, Decimal, localcontext
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS, get_crypto_instrument
from desk.risk.domain.crypto_sizing import size_crypto_position
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record

_PCT_DIVISOR = Decimal(100)


class CryptoPerTrade(Record):
    risk_pct: Decimal = Field(gt=0, le=Decimal("1.0"), allow_inf_nan=False)
    max_risk_pct: Decimal = Field(gt=0, le=Decimal("1.0"), allow_inf_nan=False)
    min_stop_pct: Decimal = Field(ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _risk_within_ceiling(self) -> Self:
        if self.risk_pct > self.max_risk_pct:
            raise ValueError("per_trade.risk_pct exceeds per_trade.max_risk_pct")
        return self


class CryptoLeverage(Record):
    default_leverage: Decimal = Field(gt=0, le=Decimal("2"), allow_inf_nan=False)
    max_leverage: Decimal = Field(gt=0, le=Decimal("2"), allow_inf_nan=False)

    @model_validator(mode="after")
    def _default_within_max(self) -> Self:
        if self.default_leverage > self.max_leverage:
            raise ValueError("leverage.default_leverage exceeds leverage.max_leverage")
        return self


class CryptoLossLimits(Record):
    daily_loss_pct: Decimal = Field(gt=0, le=Decimal("3.0"), allow_inf_nan=False)
    weekly_loss_pct: Decimal = Field(gt=0, le=Decimal("6.0"), allow_inf_nan=False)
    max_drawdown_pct: Decimal = Field(gt=0, le=Decimal("15.0"), allow_inf_nan=False)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if not self.daily_loss_pct <= self.weekly_loss_pct <= self.max_drawdown_pct:
            raise ValueError("loss limits must satisfy daily <= weekly <= max_drawdown")
        return self


class CryptoExposure(Record):
    max_open_positions: int = Field(ge=1, le=2)
    max_group_risk_pct: Decimal = Field(gt=0, le=Decimal("100"), allow_inf_nan=False)
    correlated_groups: dict[str, tuple[str, ...]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _groups_contain_only_crypto_instruments(self) -> Self:
        for group_name, symbols in self.correlated_groups.items():
            unknown = sorted(set(symbols) - set(CRYPTO_INSTRUMENTS))
            if unknown:
                raise ValueError(
                    f"correlated_groups[{group_name!r}] contains non-crypto or unknown"
                    f" symbols: {unknown}"
                )
        return self


class CryptoKillSwitch(Record):
    flag_file: Path
    global_flag_file: Path

    @model_validator(mode="after")
    def _distinct_flag_files(self) -> Self:
        if self.flag_file == self.global_flag_file:
            raise ValueError("kill_switch.flag_file and global_flag_file must be distinct")
        return self


class CryptoRiskPolicy(Record):
    account_mode: Literal["paper", "testnet", "live"] = "testnet"
    allowed_pairs: tuple[str, ...] = Field(min_length=1)
    per_trade: CryptoPerTrade
    leverage: CryptoLeverage
    loss_limits: CryptoLossLimits
    exposure: CryptoExposure
    kill_switch: CryptoKillSwitch

    @model_validator(mode="after")
    def _pairs_are_known_crypto(self) -> Self:
        unknown = sorted(set(self.allowed_pairs) - set(CRYPTO_INSTRUMENTS))
        if unknown:
            raise ValueError(f"unknown or non-crypto pairs in allowed_pairs: {unknown}")
        return self


class CryptoOpenPosition(Record):
    symbol: str
    side: Side
    qty: Decimal = Field(gt=0, allow_inf_nan=False)
    risk_amount: Decimal = Field(ge=0, allow_inf_nan=False)


class CryptoRiskBook(Record):
    equity: Money
    day_start_equity: Decimal = Field(allow_inf_nan=False)
    week_start_equity: Decimal = Field(allow_inf_nan=False)
    peak_equity: Decimal = Field(allow_inf_nan=False)
    utc_day: date
    utc_week_start: date
    open_positions: tuple[CryptoOpenPosition, ...] = ()

    @classmethod
    def initial(cls, equity: Money, now: datetime) -> Self:
        """Create a fresh UTC risk book with all baselines initialized to `equity`."""
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        if not equity.amount.is_finite() or equity.amount <= 0:
            raise ValueError(f"equity must be finite and positive, got {equity.amount}")
        today = now.astimezone(UTC).date()
        week_start = today - timedelta(days=today.weekday())
        return cls(
            equity=equity,
            day_start_equity=equity.amount,
            week_start_equity=equity.amount,
            peak_equity=equity.amount,
            utc_day=today,
            utc_week_start=week_start,
            open_positions=(),
        )

    def roll_utc(self, now: datetime, current_equity: Decimal) -> Self:
        """Roll day/week baselines at 00:00 UTC (Monday 00:00 UTC for weekly) and raise peak."""
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        if not current_equity.is_finite():
            raise ValueError(f"current_equity must be finite, got {current_equity}")

        now_utc = now.astimezone(UTC)
        today = now_utc.date()
        week_start = today - timedelta(days=today.weekday())

        day_start_equity = current_equity if today > self.utc_day else self.day_start_equity
        utc_day = today if today > self.utc_day else self.utc_day

        week_start_equity = (
            current_equity if week_start > self.utc_week_start else self.week_start_equity
        )
        utc_week_start = week_start if week_start > self.utc_week_start else self.utc_week_start

        peak_equity = max(self.peak_equity, current_equity)

        return type(self)(
            equity=Money(amount=current_equity, currency=self.equity.currency),
            day_start_equity=day_start_equity,
            week_start_equity=week_start_equity,
            peak_equity=peak_equity,
            utc_day=utc_day,
            utc_week_start=utc_week_start,
            open_positions=self.open_positions,
        )


class CryptoRiskVerdict(Record):
    approved: bool
    qty: Decimal
    reasons: tuple[str, ...]
    capped_by_leverage: bool
    triggers_kill_switch: bool = False


def _loss_limit_hit(equity: Decimal, baseline: Decimal, limit_pct: Decimal) -> bool:
    if baseline <= 0 or equity <= 0:
        return True
    return equity * _PCT_DIVISOR <= baseline * (_PCT_DIVISOR - limit_pct)


def _reject(reason: str, *, triggers_kill_switch: bool = False) -> CryptoRiskVerdict:
    return CryptoRiskVerdict(
        approved=False,
        qty=Decimal(0),
        reasons=(reason,),
        capped_by_leverage=False,
        triggers_kill_switch=triggers_kill_switch,
    )


def evaluate_crypto_risk(
    policy: CryptoRiskPolicy,
    book: CryptoRiskBook,
    *,
    symbol: str,
    side: Side,
    entry: Decimal,
    stop: Decimal,
    multiplier: Decimal,
    crypto_killed: bool,
    global_killed: bool,
    slippage_bps: Decimal,
    entry_fee_rate: Decimal,
    exit_fee_rate: Decimal,
) -> CryptoRiskVerdict:
    """Evaluate a proposed crypto trade against the policy and current book (fail-closed)."""
    # 1. Kill switches
    kill_reasons: list[str] = []
    if global_killed:
        kill_reasons.append("global_kill_switch")
    if crypto_killed:
        kill_reasons.append("crypto_kill_switch")
    if kill_reasons:
        return CryptoRiskVerdict(
            approved=False,
            qty=Decimal(0),
            reasons=tuple(kill_reasons),
            capped_by_leverage=False,
            triggers_kill_switch=False,
        )

    # 2. Allowed pairs
    if symbol not in policy.allowed_pairs:
        return _reject(f"symbol {symbol!r} is not in allowed_pairs")

    # 3. Size multiplier (Rule 4: desk can only reduce)
    if not multiplier.is_finite() or multiplier < Decimal(0) or multiplier > Decimal(1):
        raise ValueError(f"multiplier must be finite and in [0, 1], got {multiplier}")
    if multiplier == Decimal(0):
        return _reject("multiplier is 0")

    # 4. Loss limits (drawdown -> weekly -> daily)
    eq = book.equity.amount
    if _loss_limit_hit(eq, book.peak_equity, policy.loss_limits.max_drawdown_pct):
        return _reject(
            f"max_drawdown limit ({policy.loss_limits.max_drawdown_pct}%) hit:"
            f" equity {eq} vs peak {book.peak_equity}",
            triggers_kill_switch=True,
        )
    if _loss_limit_hit(eq, book.week_start_equity, policy.loss_limits.weekly_loss_pct):
        return _reject(
            f"weekly_loss limit ({policy.loss_limits.weekly_loss_pct}%) hit:"
            f" equity {eq} vs week start {book.week_start_equity}",
        )
    if _loss_limit_hit(eq, book.day_start_equity, policy.loss_limits.daily_loss_pct):
        return _reject(
            f"daily_loss limit ({policy.loss_limits.daily_loss_pct}%) hit:"
            f" equity {eq} vs day start {book.day_start_equity}",
        )

    # 5. Open position count
    if len(book.open_positions) >= policy.exposure.max_open_positions:
        return _reject(
            f"max_open_positions ({policy.exposure.max_open_positions}) reached",
        )

    # 6. Correlated group risk cap
    effective_multiplier = multiplier
    group_remaining: Decimal | None = None
    with localcontext() as ctx:
        ctx.rounding = ROUND_FLOOR
        group_cap = eq * policy.exposure.max_group_risk_pct / _PCT_DIVISOR
        for members in policy.exposure.correlated_groups.values():
            if symbol in members:
                used = sum(
                    (p.risk_amount for p in book.open_positions if p.symbol in members),
                    Decimal(0),
                )
                rem = group_cap - used
                group_remaining = rem if group_remaining is None else min(group_remaining, rem)

        if group_remaining is not None:
            if group_remaining <= Decimal(0):
                return _reject(
                    f"correlated group risk cap ({policy.exposure.max_group_risk_pct}%) reached"
                )
            base_budget = eq * policy.per_trade.risk_pct / _PCT_DIVISOR
            full_budget = base_budget * multiplier
            if base_budget > Decimal(0) and group_remaining < full_budget:
                capped_mult = group_remaining / base_budget
                effective_multiplier = min(multiplier, capped_mult)
                if effective_multiplier <= Decimal(0):
                    return _reject(
                        f"correlated group risk cap ({policy.exposure.max_group_risk_pct}%) reached"
                    )

    # 7. Size position
    instrument = get_crypto_instrument(symbol)
    sizing = size_crypto_position(
        instrument,
        side=side,
        entry=entry,
        stop=stop,
        equity=book.equity,
        risk_pct=policy.per_trade.risk_pct,
        multiplier=effective_multiplier,
        max_leverage=policy.leverage.max_leverage,
        slippage_bps=slippage_bps,
        entry_fee_rate=entry_fee_rate,
        exit_fee_rate=exit_fee_rate,
        min_stop_pct=policy.per_trade.min_stop_pct,
    )
    if sizing.rejection is not None:
        return CryptoRiskVerdict(
            approved=False,
            qty=Decimal(0),
            reasons=(sizing.rejection,),
            capped_by_leverage=sizing.capped_by_leverage,
            triggers_kill_switch=False,
        )

    return CryptoRiskVerdict(
        approved=True,
        qty=sizing.qty,
        reasons=(),
        capped_by_leverage=sizing.capped_by_leverage,
        triggers_kill_switch=False,
    )
