"""Owner-controlled crypto risk policy, UTC risk book, and pure risk evaluator.

Completely isolated from Forex (`policy.py` / `book.py` / `manager.py`):
- Daily and weekly loss baselines roll at **00:00 UTC** (Monday 00:00 UTC for weekly),
  never 17:00 New York.
- Allowed pairs and correlated groups are restricted strictly to `CRYPTO_INSTRUMENTS`.
- Fail-closed checks run in fixed order; max drawdown sets `triggers_kill_switch=True`.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS, get_crypto_instrument
from desk.risk.domain.crypto_sizing import size_crypto_position
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record

_BPS_DIVISOR = Decimal(10_000)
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
    max_open_positions: int = Field(ge=1, le=8)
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


class CryptoMicroMode(Record):
    enabled: bool = False
    equity_threshold_usdt: Decimal = Field(default=Decimal("100"), gt=0, allow_inf_nan=False)
    capital_cap_usdt: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    base_risk_pct: Decimal = Field(
        default=Decimal("1.5"), gt=0, le=Decimal("3.0"), allow_inf_nan=False
    )
    max_risk_pct: Decimal = Field(
        default=Decimal("3.0"), gt=0, le=Decimal("3.0"), allow_inf_nan=False
    )
    daily_loss_pct: Decimal = Field(
        default=Decimal("6.0"), gt=0, le=Decimal("6.0"), allow_inf_nan=False
    )
    weekly_loss_pct: Decimal = Field(
        default=Decimal("12.0"), gt=0, le=Decimal("12.0"), allow_inf_nan=False
    )
    max_drawdown_pct: Decimal = Field(
        default=Decimal("30.0"), gt=0, le=Decimal("30.0"), allow_inf_nan=False
    )
    max_group_risk_pct: Decimal = Field(
        default=Decimal("4.0"), gt=0, le=Decimal("4.0"), allow_inf_nan=False
    )
    anti_martingale_dd_pct: Decimal = Field(
        default=Decimal("10.0"), gt=0, lt=Decimal("30.0"), allow_inf_nan=False
    )
    min_fee_multiple: Decimal = Field(default=Decimal("8"), ge=Decimal("1"), allow_inf_nan=False)
    min_reward_risk: Decimal = Field(default=Decimal("1.5"), ge=Decimal("1"), allow_inf_nan=False)

    @model_validator(mode="after")
    def _validate_bounds(self) -> Self:
        if self.base_risk_pct > self.max_risk_pct:
            raise ValueError("micro_mode.base_risk_pct exceeds micro_mode.max_risk_pct")
        if not self.daily_loss_pct <= self.weekly_loss_pct <= self.max_drawdown_pct:
            raise ValueError("micro_mode loss limits must satisfy daily <= weekly <= max_drawdown")
        return self


class CryptoRealityView(Record):
    """Analytics only: the account size the ledger re-prices every trade at. It never feeds a
    trading decision, an order size or a risk check."""

    capital_usdt: Decimal = Field(default=Decimal("20"), gt=0, allow_inf_nan=False)


class CryptoResearchGate(Record):
    """Optional, research-only fee gate for testnet and paper runs. It never applies in live
    mode. The $20 reality view still judges every trade at the micro-mode multiple, and the
    scorecard's promotion numbers (`reality_*`, `placeable_rate`, PSR, `trades_needed`, the $20
    curve) count only trades that pass it. A fill is marked as research-gate only when the
    micro-mode multiple would have refused it; those trades appear in the research numbers and
    are counted as `research_gate_trades`."""

    min_fee_multiple: Decimal = Field(ge=Decimal("1"), allow_inf_nan=False)


class CryptoStrategySleeves(Record):
    """Optional per-strategy cap on combined open risk. It only ever adds a refusal: a trade
    that would push one strategy's open positions (all its symbols on a desk, as a share of
    equity) past the cap is rejected, never resized. Absent means no per-strategy cap."""

    max_open_risk_pct: Decimal = Field(gt=0, le=Decimal("100"), allow_inf_nan=False)


class CryptoAutoPause(Record):
    """When a strategy is paused (reduce-only: it keeps managing its open position but opens
    nothing new until the owner resumes it). On by default; the owner may tune the numbers but
    the block cannot be switched off. Measured in R on the strategy's closed trades since its
    last resume."""

    max_drawdown_r: Decimal = Field(
        default=Decimal(10), gt=0, le=Decimal(1000), allow_inf_nan=False
    )
    min_trades_for_expectancy: int = Field(default=40, ge=1, le=100_000, strict=True)


class FeeGateChoice(Record):
    min_fee_multiple: Decimal  # the multiple this run step applies
    research_active: bool  # True when that multiple is the research one


class FeeGateEvaluation(Record):
    approved: bool
    reasons: tuple[str, ...]
    # Set only when the research gate decided the outcome against the promotion gate: it
    # rejected the setup, or it alone let through a setup the micro-mode multiple refuses.
    # None when the micro multiple applied, or when both gates agree the setup passes.
    research_gate_multiple: Decimal | None


class EffectiveCryptoLimits(Record):
    is_micro_active: bool
    anti_martingale_halved: bool
    risk_pct: Decimal
    max_risk_pct: Decimal
    daily_loss_pct: Decimal
    weekly_loss_pct: Decimal
    max_drawdown_pct: Decimal
    max_group_risk_pct: Decimal


class CryptoRiskPolicy(Record):
    account_mode: Literal["paper", "testnet", "live"] = "testnet"
    allowed_pairs: tuple[str, ...] = Field(min_length=1)
    per_trade: CryptoPerTrade
    leverage: CryptoLeverage
    loss_limits: CryptoLossLimits
    exposure: CryptoExposure
    kill_switch: CryptoKillSwitch
    micro_mode: CryptoMicroMode = Field(default_factory=CryptoMicroMode)
    reality_view: CryptoRealityView = Field(default_factory=CryptoRealityView)
    research_gate: CryptoResearchGate | None = None
    strategy_sleeves: CryptoStrategySleeves | None = None
    auto_pause: CryptoAutoPause = Field(default_factory=CryptoAutoPause)

    @model_validator(mode="after")
    def _pairs_are_known_crypto(self) -> Self:
        unknown = sorted(set(self.allowed_pairs) - set(CRYPTO_INSTRUMENTS))
        if unknown:
            raise ValueError(f"unknown or non-crypto pairs in allowed_pairs: {unknown}")
        return self

    @model_validator(mode="after")
    def _every_pair_is_in_a_correlated_group(self) -> Self:
        """The group risk cap only counts grouped symbols, so an ungrouped pair would escape
        the cap that bounds total open risk."""
        grouped = {s for members in self.exposure.correlated_groups.values() for s in members}
        ungrouped = sorted(set(self.allowed_pairs) - grouped)
        if ungrouped:
            raise ValueError(
                f"allowed_pairs not in any correlated_groups entry (the group risk cap would "
                f"not bound them): {ungrouped}"
            )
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


def effective_crypto_limits(
    policy: CryptoRiskPolicy,
    book: CryptoRiskBook,
) -> EffectiveCryptoLimits:
    """Resolve active crypto limits (Micro Mode <= threshold with anti-martingale, else normal)."""
    mm = policy.micro_mode
    high_water = max(
        book.equity.amount,
        book.peak_equity,
        book.day_start_equity,
        book.week_start_equity,
    )
    if mm.enabled and high_water <= mm.equity_threshold_usdt:
        halved = False
        if book.peak_equity > Decimal(0):
            dd_pct = (book.peak_equity - book.equity.amount) / book.peak_equity * _PCT_DIVISOR
            halved = dd_pct >= mm.anti_martingale_dd_pct
        risk_pct = mm.base_risk_pct / Decimal(2) if halved else mm.base_risk_pct
        return EffectiveCryptoLimits(
            is_micro_active=True,
            anti_martingale_halved=halved,
            risk_pct=risk_pct,
            max_risk_pct=mm.max_risk_pct,
            daily_loss_pct=mm.daily_loss_pct,
            weekly_loss_pct=mm.weekly_loss_pct,
            max_drawdown_pct=mm.max_drawdown_pct,
            max_group_risk_pct=mm.max_group_risk_pct,
        )

    return EffectiveCryptoLimits(
        is_micro_active=False,
        anti_martingale_halved=False,
        risk_pct=policy.per_trade.risk_pct,
        max_risk_pct=policy.per_trade.max_risk_pct,
        daily_loss_pct=policy.loss_limits.daily_loss_pct,
        weekly_loss_pct=policy.loss_limits.weekly_loss_pct,
        max_drawdown_pct=policy.loss_limits.max_drawdown_pct,
        max_group_risk_pct=policy.exposure.max_group_risk_pct,
    )


def fee_gate_choice(policy: CryptoRiskPolicy) -> FeeGateChoice:
    """The fee-gate multiple a run step applies: the optional research multiple when the account
    mode is testnet or paper (whatever the execution mode), else the micro-mode multiple. Live
    mode never uses the research multiple."""
    gate = policy.research_gate
    if gate is not None and policy.account_mode in ("testnet", "paper"):
        return FeeGateChoice(min_fee_multiple=gate.min_fee_multiple, research_active=True)
    return FeeGateChoice(min_fee_multiple=policy.micro_mode.min_fee_multiple, research_active=False)


def evaluate_fee_gate(
    policy: CryptoRiskPolicy,
    *,
    side: Side,
    entry: Decimal,
    stop: Decimal,
    target: Decimal,
    round_trip_fee_rate: Decimal,
) -> FeeGateEvaluation:
    """Run the fee and reward:risk gate at the multiple that applies, and say whether the
    research multiple made the difference. `min_reward_risk` is always the micro-mode one."""
    choice = fee_gate_choice(policy)
    rr = policy.micro_mode.min_reward_risk

    def gate(multiple: Decimal) -> tuple[bool, tuple[str, ...]]:
        return passes_fee_and_rr_gate(
            side=side,
            entry=entry,
            stop=stop,
            target=target,
            round_trip_fee_rate=round_trip_fee_rate,
            min_fee_multiple=multiple,
            min_reward_risk=rr,
        )

    ok, reasons = gate(choice.min_fee_multiple)
    if not choice.research_active:
        return FeeGateEvaluation(approved=ok, reasons=reasons, research_gate_multiple=None)
    tag = f" (research gate {choice.min_fee_multiple:f}x)"
    if not ok:
        fee_failed = any(r.startswith("fee_gate_failed") for r in reasons)
        tagged = tuple(r + tag if r.startswith("fee_gate_failed") else r for r in reasons)
        return FeeGateEvaluation(
            approved=False,
            reasons=tagged,
            research_gate_multiple=choice.min_fee_multiple if fee_failed else None,
        )
    micro_ok, _ = gate(policy.micro_mode.min_fee_multiple)
    return FeeGateEvaluation(
        approved=True,
        reasons=reasons,
        research_gate_multiple=None if micro_ok else choice.min_fee_multiple,
    )


def passes_fee_and_rr_gate(
    *,
    side: Side,
    entry: Decimal,
    stop: Decimal,
    target: Decimal,
    round_trip_fee_rate: Decimal,
    min_fee_multiple: Decimal = Decimal("8"),
    min_reward_risk: Decimal = Decimal("1.5"),
) -> tuple[bool, tuple[str, ...]]:
    """Verify expected target move >= min_fee_multiple * round_trip_fee_rate and R:R >= minimum."""
    for name, val in (("entry", entry), ("stop", stop), ("target", target)):
        if not val.is_finite() or val <= Decimal(0):
            raise ValueError(f"{name} must be finite and > 0, got {val}")
    if not round_trip_fee_rate.is_finite() or round_trip_fee_rate < Decimal(0):
        raise ValueError(f"round_trip_fee_rate must be finite and >= 0, got {round_trip_fee_rate}")
    if not min_fee_multiple.is_finite() or min_fee_multiple <= Decimal(0):
        raise ValueError(f"min_fee_multiple must be finite and > 0, got {min_fee_multiple}")
    if not min_reward_risk.is_finite() or min_reward_risk <= Decimal(0):
        raise ValueError(f"min_reward_risk must be finite and > 0, got {min_reward_risk}")

    risk = side.sign * (entry - stop)
    if risk <= Decimal(0):
        return False, ("invalid_stop_side",)
    reward = side.sign * (target - entry)
    if reward <= Decimal(0):
        return False, ("invalid_target_side",)

    reasons: list[str] = []
    expected_move_rate = reward / entry
    min_move_rate = min_fee_multiple * round_trip_fee_rate
    if expected_move_rate < min_move_rate:
        reasons.append(
            f"fee_gate_failed: expected move {expected_move_rate * _PCT_DIVISOR:.2f}% "
            f"< {min_fee_multiple}x round-trip fee ({min_move_rate * _PCT_DIVISOR:.2f}%)"
        )

    rr = reward / risk
    if rr < min_reward_risk:
        reasons.append(f"reward_risk_below_minimum: {rr:.2f} < {min_reward_risk}")

    return len(reasons) == 0, tuple(reasons)


def _floor_to_step(quantity: Decimal, qty_step: Decimal) -> Decimal:
    if quantity <= Decimal(0) or qty_step <= Decimal(0):
        return Decimal(0)
    with localcontext() as ctx:
        ctx.rounding = ROUND_FLOOR
        steps = (quantity / qty_step).to_integral_value()
    if steps <= Decimal(0):
        return Decimal(0)
    return steps * qty_step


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
    cash_cap_usdt: Decimal | None = None,
    min_quote_amount: Decimal | None = None,
    strategy_open_risk_usdt: Decimal | None = None,
) -> CryptoRiskVerdict:
    """Evaluate a proposed crypto trade against the policy and current book (fail-closed).

    `strategy_open_risk_usdt` is the combined open risk of the proposing strategy on this desk;
    it is read only when `policy.strategy_sleeves` is set (then it is required)."""
    if cash_cap_usdt is not None and (not cash_cap_usdt.is_finite() or cash_cap_usdt < Decimal(0)):
        raise ValueError(f"cash_cap_usdt must be finite and >= 0, got {cash_cap_usdt}")
    if min_quote_amount is not None and (
        not min_quote_amount.is_finite() or min_quote_amount < Decimal(0)
    ):
        raise ValueError(f"min_quote_amount must be finite and >= 0, got {min_quote_amount}")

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

    limits = effective_crypto_limits(policy, book)

    # 4. Loss limits (drawdown -> weekly -> daily)
    eq = book.equity.amount
    if _loss_limit_hit(eq, book.peak_equity, limits.max_drawdown_pct):
        return _reject(
            f"max_drawdown limit ({limits.max_drawdown_pct}%) hit:"
            f" equity {eq} vs peak {book.peak_equity}",
            triggers_kill_switch=True,
        )
    if _loss_limit_hit(eq, book.week_start_equity, limits.weekly_loss_pct):
        return _reject(
            f"weekly_loss limit ({limits.weekly_loss_pct}%) hit:"
            f" equity {eq} vs week start {book.week_start_equity}",
        )
    if _loss_limit_hit(eq, book.day_start_equity, limits.daily_loss_pct):
        return _reject(
            f"daily_loss limit ({limits.daily_loss_pct}%) hit:"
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
        group_cap = eq * limits.max_group_risk_pct / _PCT_DIVISOR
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
                return _reject(f"correlated group risk cap ({limits.max_group_risk_pct}%) reached")
            base_budget = eq * limits.risk_pct / _PCT_DIVISOR
            full_budget = base_budget * multiplier
            if base_budget > Decimal(0) and group_remaining < full_budget:
                capped_mult = group_remaining / base_budget
                effective_multiplier = min(multiplier, capped_mult)
                if effective_multiplier <= Decimal(0):
                    return _reject(
                        f"correlated group risk cap ({limits.max_group_risk_pct}%) reached"
                    )

    # 7. Size position
    instrument = get_crypto_instrument(symbol)
    effective_max_leverage = (
        min(policy.leverage.max_leverage, Decimal(1))
        if instrument.market_kind == "crypto_spot"
        else policy.leverage.max_leverage
    )
    sizing = size_crypto_position(
        instrument,
        side=side,
        entry=entry,
        stop=stop,
        equity=book.equity,
        risk_pct=limits.risk_pct,
        multiplier=effective_multiplier,
        max_leverage=effective_max_leverage,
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

    qty = sizing.qty
    if cash_cap_usdt is not None:
        if cash_cap_usdt == Decimal(0):
            return _reject("cash_cap_usdt exhausted")
        assert instrument.qty_step is not None and instrument.min_qty is not None
        with localcontext() as ctx:
            ctx.rounding = ROUND_CEILING
            unit_cost = (
                entry * (Decimal(1) + slippage_bps / _BPS_DIVISOR) * (Decimal(1) + entry_fee_rate)
            )
        with localcontext() as ctx:
            ctx.rounding = ROUND_FLOOR
            raw_cash_qty = cash_cap_usdt / unit_cost
        cash_qty = _floor_to_step(raw_cash_qty, instrument.qty_step)
        if cash_qty < qty:
            qty = cash_qty
        if qty < instrument.min_qty:
            return _reject(
                f"size {qty} after cash_cap_usdt {cash_cap_usdt} is below min_qty"
                f" {instrument.min_qty}"
            )

    if min_quote_amount is not None and qty * entry < min_quote_amount:
        return _reject("below_min_quote_amount")

    # 8. Per-strategy sleeve (optional): one more refusal, never a resize or a relaxation.
    sleeve = policy.strategy_sleeves
    if sleeve is not None:
        if (
            strategy_open_risk_usdt is None
            or not strategy_open_risk_usdt.is_finite()
            or strategy_open_risk_usdt < Decimal(0)
        ):
            return _reject("strategy_sleeve: the strategy's open risk is unknown")
        new_risk = qty * sizing.loss_per_unit
        open_pct = strategy_open_risk_usdt / eq * _PCT_DIVISOR
        new_pct = new_risk / eq * _PCT_DIVISOR
        if open_pct + new_pct > sleeve.max_open_risk_pct:
            return _reject(
                f"strategy_sleeve: open risk {open_pct:.2f}% + new {new_pct:.2f}%"
                f" > {sleeve.max_open_risk_pct}%"
            )

    return CryptoRiskVerdict(
        approved=True,
        qty=qty,
        reasons=(),
        capped_by_leverage=sizing.capped_by_leverage,
        triggers_kill_switch=False,
    )
