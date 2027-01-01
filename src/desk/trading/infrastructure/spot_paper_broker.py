"""Live-price Spot Paper Broker with atomic JSON persistence and real Gate.io fees.

Safety invariants:
- Spot long-only, zero leverage (`notional + entry_fee <= cash_usdt`).
- Mandatory stop-loss below fill price (Rule 5).
- Kill switch checked before every opening order (Rule 8).
- Atomic persistence via temp file + fsync + os.replace; fail-closed on corrupt JSON.
"""

import json
import os
import tempfile
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Self
from uuid import uuid4

from pydantic import Field, ValidationError, model_validator

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime
from desk.shared.infrastructure.paths import REPO_ROOT

_BPS_DIVISOR = Decimal("10000")
_R_QUANT = Decimal("0.0001")
_DEFAULT_START_EQUITY = Decimal("20.00")


class SpotPaperError(RuntimeError):
    """Raised on SpotPaperBroker validation, safety, or corrupt-state errors."""


class SpotPaperPosition(Record):
    position_id: str
    symbol: str
    strategy: str
    opened_at: UtcDatetime
    qty: Decimal = Field(gt=0, allow_inf_nan=False)
    entry_price: Decimal = Field(gt=0, allow_inf_nan=False)
    stop_loss: Decimal = Field(gt=0, allow_inf_nan=False)
    take_profit: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    entry_fee_usdt: Decimal = Field(ge=0, allow_inf_nan=False)
    mfe_price: Decimal = Field(gt=0, allow_inf_nan=False)
    mae_price: Decimal = Field(gt=0, allow_inf_nan=False)
    is_explore: bool = False

    @model_validator(mode="after")
    def _stop_below_entry(self) -> Self:
        if self.stop_loss >= self.entry_price:
            raise ValueError(
                f"stop_loss ({self.stop_loss}) must be strictly below entry_price "
                f"({self.entry_price})"
            )
        return self


class SpotPaperClosedTrade(Record):
    position_id: str
    symbol: str
    strategy: str
    opened_at: UtcDatetime
    closed_at: UtcDatetime
    qty: Decimal = Field(gt=0, allow_inf_nan=False)
    entry_price: Decimal = Field(gt=0, allow_inf_nan=False)
    exit_price: Decimal = Field(gt=0, allow_inf_nan=False)
    stop_loss: Decimal = Field(gt=0, allow_inf_nan=False)
    take_profit: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    gross_pnl_usdt: Decimal = Field(allow_inf_nan=False)
    fees_usdt: Decimal = Field(ge=0, allow_inf_nan=False)
    net_pnl_usdt: Decimal = Field(allow_inf_nan=False)
    r_multiple: Decimal = Field(allow_inf_nan=False)
    mfe_r: Decimal = Field(allow_inf_nan=False)
    mae_r: Decimal = Field(allow_inf_nan=False)
    holding_seconds: int = Field(ge=0)
    exit_reason: str
    is_explore: bool = False


class SpotPaperSnapshot(Record):
    start_equity_usdt: Decimal = Field(gt=0, allow_inf_nan=False)
    cash_usdt: Decimal = Field(ge=0, allow_inf_nan=False)
    equity_usdt: Decimal = Field(ge=0, allow_inf_nan=False)
    peak_equity_usdt: Decimal = Field(ge=0, allow_inf_nan=False)
    realised_pnl_usdt: Decimal = Field(allow_inf_nan=False)
    unrealised_pnl_usdt: Decimal = Field(allow_inf_nan=False)
    total_fees_usdt: Decimal = Field(ge=0, allow_inf_nan=False)
    positions: tuple[SpotPaperPosition, ...] = ()
    closed_trades: tuple[SpotPaperClosedTrade, ...] = ()


class _SpotPaperState(Record):
    start_equity_usdt: Decimal = Field(default=_DEFAULT_START_EQUITY, gt=0, allow_inf_nan=False)
    cash_usdt: Decimal = Field(default=_DEFAULT_START_EQUITY, ge=0, allow_inf_nan=False)
    peak_equity_usdt: Decimal = Field(default=_DEFAULT_START_EQUITY, ge=0, allow_inf_nan=False)
    positions: tuple[SpotPaperPosition, ...] = ()
    closed_trades: tuple[SpotPaperClosedTrade, ...] = ()

    @model_validator(mode="before")
    @classmethod
    def _default_peak_equity(cls, data: Any) -> Any:
        if isinstance(data, dict) and "peak_equity_usdt" not in data:
            out = dict(data)
            if "start_equity_usdt" in out:
                out["peak_equity_usdt"] = out["start_equity_usdt"]
            return out
        return data


def _flag_exists_fail_closed(path: Path) -> bool:
    try:
        os.lstat(path)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _default_kill_switch_check() -> bool:
    runtime_dir = REPO_ROOT / "runtime"
    return _flag_exists_fail_closed(runtime_dir / "KILL_CRYPTO") or _flag_exists_fail_closed(
        runtime_dir / "KILL"
    )


def _require_utc(dt: datetime, name: str) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise SpotPaperError(f"{name} must be timezone-aware UTC")
    return dt.astimezone(UTC)


def _require_positive(value: Decimal, name: str) -> Decimal:
    if not value.is_finite() or value <= Decimal(0):
        raise SpotPaperError(f"{name} must be finite and > 0, got {value}")
    return value


def _require_non_negative(value: Decimal, name: str) -> Decimal:
    if not value.is_finite() or value < Decimal(0):
        raise SpotPaperError(f"{name} must be finite and >= 0, got {value}")
    return value


def _close_trade(
    pos: SpotPaperPosition,
    *,
    raw_exit_price: Decimal,
    now_utc: datetime,
    reason: str,
    fee_rate: Decimal,
    slippage_bps: Decimal,
) -> tuple[SpotPaperClosedTrade, Decimal]:
    _require_positive(raw_exit_price, "exit_price")
    _require_non_negative(fee_rate, "fee_rate")
    _require_non_negative(slippage_bps, "slippage_bps")

    mfe_price = max(pos.mfe_price, raw_exit_price)
    mae_price = min(pos.mae_price, raw_exit_price)

    exit_price = raw_exit_price * (Decimal(1) - slippage_bps / _BPS_DIVISOR)
    if exit_price <= Decimal(0):
        raise SpotPaperError(f"exit_price after slippage must be > 0, got {exit_price}")

    proceeds = pos.qty * exit_price
    exit_fee = proceeds * fee_rate
    gross_pnl = (exit_price - pos.entry_price) * pos.qty
    fees = pos.entry_fee_usdt + exit_fee
    net_pnl = gross_pnl - fees

    risk_per_unit = pos.entry_price - pos.stop_loss
    initial_risk = risk_per_unit * pos.qty
    r_multiple = (net_pnl / initial_risk).quantize(_R_QUANT)
    mfe_r = ((mfe_price - pos.entry_price) / risk_per_unit).quantize(_R_QUANT)
    mae_r = ((mae_price - pos.entry_price) / risk_per_unit).quantize(_R_QUANT)
    holding_seconds = max(0, int((now_utc - pos.opened_at).total_seconds()))

    trade = SpotPaperClosedTrade(
        position_id=pos.position_id,
        symbol=pos.symbol,
        strategy=pos.strategy,
        opened_at=pos.opened_at,
        closed_at=now_utc,
        qty=pos.qty,
        entry_price=pos.entry_price,
        exit_price=exit_price,
        stop_loss=pos.stop_loss,
        take_profit=pos.take_profit,
        gross_pnl_usdt=gross_pnl,
        fees_usdt=fees,
        net_pnl_usdt=net_pnl,
        r_multiple=r_multiple,
        mfe_r=mfe_r,
        mae_r=mae_r,
        holding_seconds=holding_seconds,
        exit_reason=reason,
        is_explore=pos.is_explore,
    )
    return trade, proceeds - exit_fee


class SpotPaperBroker:
    """Zero-leverage Spot paper broker with real Gate.io fee & slippage accounting."""

    def __init__(
        self,
        state_path: Path,
        *,
        kill_switch_check: Callable[[], bool] | None = None,
    ) -> None:
        self._state_path = state_path
        self._kill_switch_check: Callable[[], bool] = (
            kill_switch_check if kill_switch_check is not None else _default_kill_switch_check
        )

    @property
    def state_path(self) -> Path:
        return self._state_path

    def _load(self) -> _SpotPaperState:
        try:
            raw_text = self._state_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return _SpotPaperState()
        except OSError as exc:
            raise SpotPaperError(
                f"Failed to read spot paper state {self._state_path}: {exc}"
            ) from exc

        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise SpotPaperError(
                f"Corrupt JSON in spot paper state {self._state_path}: {exc}"
            ) from exc

        try:
            return _SpotPaperState.model_validate(payload)
        except ValidationError as exc:
            raise SpotPaperError(
                f"Corrupt spot paper state schema in {self._state_path}: {exc}"
            ) from exc

    def _save(self, state: _SpotPaperState) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        serialized = state.model_dump_json(indent=2) + "\n"
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self._state_path.parent,
                prefix=f".{self._state_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as fh:
                tmp_path = Path(fh.name)
                fh.write(serialized)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self._state_path)
            tmp_path = None
        except OSError as exc:
            raise SpotPaperError(
                f"Failed to persist spot paper state {self._state_path}: {exc}"
            ) from exc
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

    def _snapshot_from_state(
        self,
        state: _SpotPaperState,
        prices: Mapping[str, Decimal] | None = None,
    ) -> SpotPaperSnapshot:
        realised_pnl = sum((t.net_pnl_usdt for t in state.closed_trades), Decimal(0))
        closed_fees = sum((t.fees_usdt for t in state.closed_trades), Decimal(0))
        open_entry_fees = sum((p.entry_fee_usdt for p in state.positions), Decimal(0))
        total_fees = closed_fees + open_entry_fees

        market_value = Decimal(0)
        unrealised_pnl = Decimal(0)
        for pos in state.positions:
            mark = (
                prices.get(pos.symbol, pos.entry_price) if prices is not None else pos.entry_price
            )
            _require_positive(mark, f"price[{pos.symbol}]")
            market_value += pos.qty * mark
            unrealised_pnl += (mark - pos.entry_price) * pos.qty

        equity = state.cash_usdt + market_value
        peak_equity = max(state.peak_equity_usdt, equity)

        return SpotPaperSnapshot(
            start_equity_usdt=state.start_equity_usdt,
            cash_usdt=state.cash_usdt,
            equity_usdt=equity,
            peak_equity_usdt=peak_equity,
            realised_pnl_usdt=realised_pnl,
            unrealised_pnl_usdt=unrealised_pnl,
            total_fees_usdt=total_fees,
            positions=state.positions,
            closed_trades=state.closed_trades,
        )

    def reset(self, start_equity_usdt: Decimal = Decimal("20")) -> SpotPaperSnapshot:
        _require_positive(start_equity_usdt, "start_equity_usdt")
        fresh = _SpotPaperState(
            start_equity_usdt=start_equity_usdt,
            cash_usdt=start_equity_usdt,
            peak_equity_usdt=start_equity_usdt,
            positions=(),
            closed_trades=(),
        )
        self._save(fresh)
        return self._snapshot_from_state(fresh)

    def apply_cashflow(
        self,
        *,
        kind: Literal["deposit", "withdrawal"],
        amount_usdt: Decimal,
        prices: Mapping[str, Decimal] | None = None,
    ) -> tuple[Decimal, SpotPaperSnapshot]:
        _require_positive(amount_usdt, "amount_usdt")
        state = self._load()
        before_snap = self._snapshot_from_state(state, prices)
        equity_before = before_snap.equity_usdt
        base_peak = max(state.peak_equity_usdt, equity_before)

        if kind == "deposit":
            new_cash = state.cash_usdt + amount_usdt
            new_peak = max(state.peak_equity_usdt, equity_before + amount_usdt)
        elif kind == "withdrawal":
            if amount_usdt > state.cash_usdt:
                raise SpotPaperError(
                    f"insufficient available cash for withdrawal: "
                    f"requested {amount_usdt} USDT, available {state.cash_usdt} USDT"
                )
            new_cash = state.cash_usdt - amount_usdt
            new_peak = max(Decimal(0), base_peak - amount_usdt)
        else:
            raise SpotPaperError(f"unsupported cashflow kind {kind!r}")

        new_state = state.model_copy(
            update={
                "cash_usdt": new_cash,
                "peak_equity_usdt": new_peak,
            }
        )
        self._save(new_state)
        return equity_before, self._snapshot_from_state(new_state, prices)

    def open_long(
        self,
        *,
        symbol: str,
        strategy: str,
        qty: Decimal,
        price: Decimal,
        stop_loss: Decimal,
        take_profit: Decimal | None,
        fee_rate: Decimal = Decimal("0.002"),
        slippage_bps: Decimal = Decimal("5"),
        min_quote_amount: Decimal = Decimal("3"),
        min_base_amount: Decimal | None = None,
        is_explore: bool = False,
        now: datetime,
    ) -> SpotPaperPosition:
        if self._kill_switch_check():
            raise SpotPaperError("kill switch engaged")

        now_utc = _require_utc(now, "now")
        inst = CRYPTO_INSTRUMENTS.get(symbol)
        if inst is None or inst.market_kind != "crypto_spot":
            raise SpotPaperError(f"symbol {symbol!r} is not a known crypto_spot instrument")
        if not strategy.strip():
            raise SpotPaperError("strategy must not be empty")

        _require_positive(qty, "qty")
        _require_positive(price, "price")
        _require_non_negative(fee_rate, "fee_rate")
        _require_non_negative(slippage_bps, "slippage_bps")
        _require_non_negative(min_quote_amount, "min_quote_amount")
        if min_base_amount is not None:
            _require_positive(min_base_amount, "min_base_amount")

        fill_price = price * (Decimal(1) + slippage_bps / _BPS_DIVISOR)

        # Rule 5: mandatory valid stop-loss below fill price
        if not stop_loss.is_finite() or stop_loss <= Decimal(0) or stop_loss >= fill_price:
            raise SpotPaperError(f"invalid stop_loss {stop_loss} for long fill_price {fill_price}")
        if take_profit is not None and (not take_profit.is_finite() or take_profit <= fill_price):
            raise SpotPaperError(
                f"invalid take_profit {take_profit} for long fill_price {fill_price}"
            )

        if min_base_amount is not None and qty < min_base_amount:
            raise SpotPaperError(f"qty {qty} is below min_base_amount {min_base_amount}")

        notional = qty * fill_price
        if notional < min_quote_amount:
            raise SpotPaperError(
                f"notional {notional} USDT is below min_quote_amount {min_quote_amount} USDT"
            )

        entry_fee = notional * fee_rate
        total_cost = notional + entry_fee

        state = self._load()
        if any(p.symbol == symbol for p in state.positions):
            raise SpotPaperError(f"position already open for {symbol}")
        if total_cost > state.cash_usdt:
            raise SpotPaperError(
                f"insufficient cash: required {total_cost} USDT, available {state.cash_usdt} USDT"
            )

        pos = SpotPaperPosition(
            position_id=f"sp-{uuid4().hex[:12]}",
            symbol=symbol,
            strategy=strategy.strip(),
            opened_at=now_utc,
            qty=qty,
            entry_price=fill_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            entry_fee_usdt=entry_fee,
            mfe_price=fill_price,
            mae_price=fill_price,
            is_explore=is_explore,
        )
        new_state = state.model_copy(
            update={
                "cash_usdt": state.cash_usdt - total_cost,
                "positions": (*state.positions, pos),
            }
        )
        self._save(new_state)
        return pos

    def mark_to_market(
        self,
        prices: Mapping[str, Decimal],
        *,
        now: datetime,
        fee_rate: Decimal = Decimal("0.002"),
        slippage_bps: Decimal = Decimal("5"),
    ) -> SpotPaperSnapshot:
        now_utc = _require_utc(now, "now")
        _require_non_negative(fee_rate, "fee_rate")
        _require_non_negative(slippage_bps, "slippage_bps")

        state = self._load()
        remaining: list[SpotPaperPosition] = []
        closed = list(state.closed_trades)
        cash = state.cash_usdt
        changed = False

        for pos in state.positions:
            px = prices.get(pos.symbol)
            if px is None:
                remaining.append(pos)
                continue
            _require_positive(px, f"price[{pos.symbol}]")
            new_mfe = max(pos.mfe_price, px)
            new_mae = min(pos.mae_price, px)
            updated_pos = (
                pos.model_copy(update={"mfe_price": new_mfe, "mae_price": new_mae})
                if (new_mfe != pos.mfe_price or new_mae != pos.mae_price)
                else pos
            )
            if updated_pos is not pos:
                changed = True

            if px <= pos.stop_loss:
                trade, credit = _close_trade(
                    updated_pos,
                    raw_exit_price=px,
                    now_utc=now_utc,
                    reason="stop_loss",
                    fee_rate=fee_rate,
                    slippage_bps=slippage_bps,
                )
                cash += credit
                closed.append(trade)
                changed = True
            elif pos.take_profit is not None and px >= pos.take_profit:
                trade, credit = _close_trade(
                    updated_pos,
                    raw_exit_price=px,
                    now_utc=now_utc,
                    reason="take_profit",
                    fee_rate=fee_rate,
                    slippage_bps=slippage_bps,
                )
                cash += credit
                closed.append(trade)
                changed = True
            else:
                remaining.append(updated_pos)

        updated_state = state.model_copy(
            update={
                "cash_usdt": cash,
                "positions": tuple(remaining),
                "closed_trades": tuple(closed),
            }
        )
        snap = self._snapshot_from_state(updated_state, prices)
        if snap.peak_equity_usdt > state.peak_equity_usdt:
            updated_state = updated_state.model_copy(
                update={"peak_equity_usdt": snap.peak_equity_usdt}
            )
            changed = True

        if changed:
            self._save(updated_state)
            return self._snapshot_from_state(updated_state, prices)

        return snap

    def close_position(
        self,
        symbol: str,
        *,
        exit_price: Decimal,
        now: datetime,
        reason: str = "manual_close",
        fee_rate: Decimal = Decimal("0.002"),
        slippage_bps: Decimal = Decimal("5"),
    ) -> SpotPaperClosedTrade:
        now_utc = _require_utc(now, "now")
        state = self._load()

        target: SpotPaperPosition | None = None
        remaining: list[SpotPaperPosition] = []
        for pos in state.positions:
            if target is None and pos.symbol == symbol:
                target = pos
            else:
                remaining.append(pos)

        if target is None:
            raise SpotPaperError(f"no open spot paper position for {symbol!r}")

        trade, credit = _close_trade(
            target,
            raw_exit_price=exit_price,
            now_utc=now_utc,
            reason=reason,
            fee_rate=fee_rate,
            slippage_bps=slippage_bps,
        )
        new_cash = state.cash_usdt + credit
        remaining_tuple = tuple(remaining)
        current_equity = new_cash + sum(
            (p.qty * p.entry_price for p in remaining_tuple),
            Decimal(0),
        )
        new_peak = max(state.peak_equity_usdt, current_equity)
        new_state = state.model_copy(
            update={
                "cash_usdt": new_cash,
                "peak_equity_usdt": new_peak,
                "positions": remaining_tuple,
                "closed_trades": (*state.closed_trades, trade),
            }
        )
        self._save(new_state)
        return trade

    def snapshot(self, prices: Mapping[str, Decimal] | None = None) -> SpotPaperSnapshot:
        state = self._load()
        snap = self._snapshot_from_state(state, prices)
        if snap.peak_equity_usdt > state.peak_equity_usdt:
            updated = state.model_copy(update={"peak_equity_usdt": snap.peak_equity_usdt})
            self._save(updated)
            return self._snapshot_from_state(updated, prices)
        return snap

    def read_snapshot(self, prices: Mapping[str, Decimal] | None = None) -> SpotPaperSnapshot:
        """Like `snapshot`, but strictly read-only: it never writes the state file, so a reader
        cannot race the runner that saves fills. A new peak is reported but not stored."""
        return self._snapshot_from_state(self._load(), prices)
