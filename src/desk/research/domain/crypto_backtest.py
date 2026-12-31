"""Bar-by-bar crypto backtest engine (spot and perpetual futures).

Uses the same causal StrategySession as the FX engine, with crypto-specific execution
accounting:
- Fractional Decimal position sizing via `desk.risk.domain.crypto_sizing.size_crypto_position`.
- Percentage-based slippage (`slippage_bps / 10_000`) on market/stop fills.
- Maker/taker fee schedule (target limit fills pay maker fee without slippage; stops and
  market exits pay taker fee with slippage; entries default to taker unless `entry_is_maker`).
- 8-hour perpetual funding accrual (`crypto_perp` only; zero for `crypto_spot`), applied
  once per funding timestamp when a position is open across that timestamp.
- UTC-365 metrics via `crypto_sharpe` and `crypto_calmar`.
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final, Self

import numpy as np
import pandas as pd
from pydantic import Field

from desk.market_data.domain.funding import FundingRate
from desk.market_data.domain.instrument import Instrument
from desk.research.domain.crypto_benchmark import crypto_calmar, crypto_sharpe
from desk.research.domain.result import SkippedSignal
from desk.research.domain.sizing import quote_to_account
from desk.risk.domain.crypto_sizing import size_crypto_position
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.strategies.domain.blocks.base import BoolArray, TradeState
from desk.strategies.domain.session import (
    BarDecision,
    EntryIntent,
    PreparedBars,
    SessionState,
    StrategySession,
)
from desk.strategies.domain.spec import Strategy

_EPSILON: Final = 1e-9
_SECONDS_PER_YEAR: Final = 365.25 * 24 * 3600


class CryptoCostModel(Record):
    """Maker/taker fee rates and market-order slippage in basis points."""

    maker_fee_rate: Decimal = Field(default=Decimal("0.0002"), ge=0, lt=1, allow_inf_nan=False)
    taker_fee_rate: Decimal = Field(default=Decimal("0.00055"), ge=0, lt=1, allow_inf_nan=False)
    slippage_bps: Decimal = Field(default=Decimal("5"), ge=0, lt=1000, allow_inf_nan=False)

    @classmethod
    def gateio_perp(cls) -> Self:
        return cls(
            maker_fee_rate=Decimal("0.0002"),
            taker_fee_rate=Decimal("0.00055"),
            slippage_bps=Decimal("5"),
        )

    @classmethod
    def gateio_spot(cls) -> Self:
        return cls(
            maker_fee_rate=Decimal("0.0020"),
            taker_fee_rate=Decimal("0.0020"),
            slippage_bps=Decimal("5"),
        )


class CryptoBacktestConfig(Record):
    """Settings for a crypto backtest (M9 design defaults: 0.5% risk, 1x leverage)."""

    start_equity: float = Field(default=10_000.0, gt=0, allow_inf_nan=False)
    risk_pct: float = Field(default=0.5, gt=0, le=1.0, allow_inf_nan=False)
    account_currency: str = "USDT"
    costs: CryptoCostModel = Field(default_factory=CryptoCostModel.gateio_perp)
    max_leverage: float = Field(default=1.0, gt=0, le=2.0, allow_inf_nan=False)
    min_stop_pct: float = Field(default=0.1, ge=0, allow_inf_nan=False)
    entry_is_maker: bool = False


@dataclass(frozen=True)
class CryptoTrade:
    side: Side
    signal_time: datetime
    entry_time: datetime
    entry_price: float
    exit_time: datetime
    exit_price: float
    qty: Decimal
    initial_stop: float
    exit_reason: str
    fees: float  # entry + exit fees in account currency
    funding_pnl: float  # net funding while open (negative = paid, positive = received)
    pnl: float  # gross - fees + funding_pnl
    r_multiple: float


class CryptoMetrics(Record):
    net_pnl: float
    return_pct: float
    cagr_pct: float
    max_drawdown_pct: float
    sharpe: float
    calmar: float | None
    profit_factor: float | None
    win_rate_pct: float
    trades: int
    average_r: float
    exposure_pct: float
    total_fees: float
    total_funding_pnl: float


@dataclass(frozen=True)
class CryptoBacktestResult:
    trades: tuple[CryptoTrade, ...]
    skipped: tuple[SkippedSignal, ...]
    equity: pd.Series
    in_market: BoolArray
    metrics: CryptoMetrics


@dataclass
class _OpenCryptoPosition:
    side: Side
    signal_index: int
    entry_index: int
    entry_price: float
    initial_stop: float
    stop: float
    target: float | None
    best_price: float
    qty: Decimal
    entry_fee: float
    funding_pnl: float = 0.0

    @property
    def is_long(self) -> bool:
        return self.side is Side.BUY

    def state(self) -> TradeState:
        return TradeState(
            side=self.side,
            signal_index=self.signal_index,
            entry_index=self.entry_index,
            entry_price=self.entry_price,
            initial_stop=self.initial_stop,
            stop=self.stop,
            target=self.target,
            best_price=self.best_price,
        )


def run_crypto_backtest(
    strategy: Strategy,
    bars: pd.DataFrame,
    instrument: Instrument,
    config: CryptoBacktestConfig | None = None,
    *,
    funding_rates: Sequence[FundingRate] = (),
    entry_multiplier: Callable[[EntryIntent], Decimal] | None = None,
) -> CryptoBacktestResult:
    """Simulate `strategy` on crypto `bars`. Results are net of spread, slippage, fees and
    perpetual funding."""
    if bars.empty:
        raise ValueError("no bars to backtest")
    if instrument.market_kind == "fx":
        raise ValueError(f"crypto backtest does not accept fx instrument {instrument.symbol!r}")
    resolved_config = (
        config
        if config is not None
        else CryptoBacktestConfig(
            costs=(
                CryptoCostModel.gateio_spot()
                if instrument.market_kind == "crypto_spot"
                else CryptoCostModel.gateio_perp()
            )
        )
    )
    ordered_funding = _validate_funding_rates(funding_rates, instrument.symbol)
    rate = quote_to_account(instrument, resolved_config.account_currency)
    session = StrategySession(strategy, instrument, strategy.spec.timeframe)
    sim = _CryptoSimulation(
        bars=bars,
        instrument=instrument,
        config=resolved_config,
        rate=rate,
        prepared=session.prepare(bars),
        duration=strategy.spec.timeframe.duration,
        funding_rates=ordered_funding,
        entry_multiplier=entry_multiplier,
    )
    for i in range(len(bars)):
        sim.step(i)

    index = bars.index
    assert isinstance(index, pd.DatetimeIndex)
    times = pd.DatetimeIndex([index[0], *(index + strategy.spec.timeframe.duration)], name="time")
    equity = pd.Series(
        [resolved_config.start_equity, *sim.equity], index=times, name="equity", dtype=np.float64
    )
    return CryptoBacktestResult(
        trades=tuple(sim.trades),
        skipped=tuple(sim.skipped),
        equity=equity,
        in_market=sim.in_market,
        metrics=_compute_crypto_metrics(sim.trades, equity, sim.in_market),
    )


def _validate_funding_rates(
    funding_rates: Sequence[FundingRate], symbol: str
) -> tuple[FundingRate, ...]:
    seen: set[datetime] = set()
    for fr in funding_rates:
        if fr.symbol != symbol:
            raise ValueError(
                f"funding rate symbol {fr.symbol!r} does not match instrument {symbol!r}"
            )
        if fr.funding_time in seen:
            raise ValueError(
                f"duplicate funding rate timestamp {fr.funding_time.isoformat()} for {symbol!r}"
            )
        seen.add(fr.funding_time)
    return tuple(sorted(funding_rates, key=lambda fr: fr.funding_time))


def _decimal(value: float) -> Decimal:
    return Decimal(repr(round(value, 10)))


def _compute_crypto_metrics(
    trades: Sequence[CryptoTrade], equity: pd.Series, in_market: BoolArray
) -> CryptoMetrics:
    values = equity.to_numpy(dtype=np.float64)
    start, final = float(values[0]), float(values[-1])
    pnls = np.array([t.pnl for t in trades], dtype=np.float64)
    gross_loss = float(-pnls[pnls < 0].sum())
    cagr = _cagr_pct(equity)
    max_dd = _max_drawdown_pct(values)
    return CryptoMetrics(
        net_pnl=final - start,
        return_pct=(final / start - 1.0) * 100.0,
        cagr_pct=cagr,
        max_drawdown_pct=max_dd,
        sharpe=crypto_sharpe(equity),
        calmar=crypto_calmar(cagr, max_dd),
        profit_factor=float(pnls[pnls > 0].sum()) / gross_loss if gross_loss > 0.0 else None,
        win_rate_pct=float((pnls > 0).mean() * 100.0) if len(pnls) else 0.0,
        trades=len(trades),
        average_r=float(np.mean([t.r_multiple for t in trades])) if trades else 0.0,
        exposure_pct=float(np.mean(in_market) * 100.0) if len(in_market) else 0.0,
        total_fees=float(sum(t.fees for t in trades)),
        total_funding_pnl=float(sum(t.funding_pnl for t in trades)),
    )


def _cagr_pct(equity: pd.Series) -> float:
    start, final = float(equity.iloc[0]), float(equity.iloc[-1])
    years = (equity.index[-1] - equity.index[0]).total_seconds() / _SECONDS_PER_YEAR
    if final <= 0.0:
        return -100.0
    if years <= 0.0:
        return 0.0
    return float(((final / start) ** (1.0 / years) - 1.0) * 100.0)


def _max_drawdown_pct(values: np.ndarray) -> float:
    peaks = np.maximum.accumulate(values)
    return float(((peaks - values) / peaks).max() * 100.0)


class _CryptoSimulation:
    def __init__(
        self,
        bars: pd.DataFrame,
        instrument: Instrument,
        config: CryptoBacktestConfig,
        rate: Callable[[float], float],
        prepared: PreparedBars,
        duration: timedelta,
        funding_rates: tuple[FundingRate, ...],
        entry_multiplier: Callable[[EntryIntent], Decimal] | None = None,
    ) -> None:
        self.times = prepared.times
        self.col = {name: bars[name].to_numpy(dtype=np.float64) for name in bars.columns}
        self.n = len(bars)
        self.instrument = instrument
        self.config = config
        self.slippage_rate = float(config.costs.slippage_bps) / 10_000.0
        self.rate = rate
        self.prepared = prepared
        self.session_state = SessionState()
        self.duration = duration
        self.funding_rates = funding_rates
        self._funding_idx = 0
        self.entry_multiplier = entry_multiplier

        self.balance = float(config.start_equity)
        self.position: _OpenCryptoPosition | None = None
        self.pending_entry: EntryIntent | None = None
        self.pending_multiplier: Decimal = Decimal(1)
        self.pending_close: str | None = None
        self.trades: list[CryptoTrade] = []
        self.skipped: list[SkippedSignal] = []
        self.equity: list[float] = []
        self.in_market = np.zeros(self.n, dtype=np.bool_)

    def step(self, i: int) -> None:
        self._at_open(i)
        self.in_market[i] = self.position is not None
        if self.position is not None:
            self._intrabar(i, self.position)
        self._accrue_funding(i)
        trade = None
        if self.position is not None:
            if i == self.n - 1:
                self._exit(
                    i,
                    self._market_exit_price(i, self.position.is_long, "close"),
                    "end_of_data",
                    is_maker=False,
                )
            else:
                trade = self.position.state()
        decision = self.prepared.decide(i, trade, self.session_state)
        self.session_state = decision.state
        equity = self._mark(i)
        self._apply(decision)
        self.equity.append(equity)

    # --- the open -------------------------------------------------------------------------

    def _at_open(self, i: int) -> None:
        if self.position is not None and self.pending_close is not None:
            reason, self.pending_close = self.pending_close, None
            self._exit(i, self._market_exit_price(i, self.position.is_long), reason, is_maker=False)
        if self.pending_entry is not None:
            intent, multiplier = self.pending_entry, self.pending_multiplier
            self.pending_entry = None
            self.pending_multiplier = Decimal(1)
            self._enter(i, intent, multiplier)

    def _market_exit_price(self, i: int, long: bool, at: str = "open") -> float:
        if long:
            return float(self.col[f"bid_{at}"][i]) * (1.0 - self.slippage_rate)
        return float(self.col[f"ask_{at}"][i]) * (1.0 + self.slippage_rate)

    def _enter(self, i: int, intent: EntryIntent, multiplier: Decimal = Decimal(1)) -> None:
        side, signal_index = intent.side, intent.signal_index
        long = side is Side.BUY
        slip = 0.0 if self.config.entry_is_maker else self.slippage_rate
        if long:
            fill = float(self.col["ask_open"][i]) * (1.0 + slip)
        else:
            fill = float(self.col["bid_open"][i]) * (1.0 - slip)

        stop = intent.stop_for(fill)
        exit_side_open = float(self.col["bid_open" if long else "ask_open"][i])
        if not math.isfinite(stop) or side.sign * (exit_side_open - stop) <= 0:
            self._skip(signal_index, side, "invalid_stop")
            return
        distance_pct = abs(fill - stop) / fill * 100.0
        if distance_pct < self.config.min_stop_pct - _EPSILON:
            self._skip(signal_index, side, "stop_too_close")
            return

        costs = self.config.costs
        entry_fee_rate = (
            costs.maker_fee_rate if self.config.entry_is_maker else costs.taker_fee_rate
        )
        sizing = size_crypto_position(
            self.instrument,
            side=side,
            entry=_decimal(fill),
            stop=_decimal(stop),
            equity=Money(amount=_decimal(self.balance), currency=self.config.account_currency),
            risk_pct=Decimal(str(self.config.risk_pct)),
            multiplier=multiplier,
            max_leverage=Decimal(str(self.config.max_leverage)),
            slippage_bps=costs.slippage_bps,
            entry_fee_rate=entry_fee_rate,
            exit_fee_rate=costs.taker_fee_rate,
            min_stop_pct=Decimal(0),
        )
        if sizing.rejection is not None:
            self._skip(signal_index, side, "size_below_minimum")
            return

        entry_fee = float(sizing.qty) * fill * self.rate(fill) * float(entry_fee_rate)
        self.balance -= entry_fee
        best = float(self.col["bid_open" if long else "ask_open"][i])
        self.position = _OpenCryptoPosition(
            side=side,
            signal_index=signal_index,
            entry_index=i,
            entry_price=fill,
            initial_stop=stop,
            stop=stop,
            target=None,
            best_price=best,
            qty=sizing.qty,
            entry_fee=entry_fee,
        )

    # --- intrabar -------------------------------------------------------------------------

    def _intrabar(self, i: int, pos: _OpenCryptoPosition) -> None:
        c = self.col
        if pos.is_long:
            if c["bid_open"][i] <= pos.stop:
                self._exit(
                    i,
                    float(c["bid_open"][i]) * (1.0 - self.slippage_rate),
                    "stop_gap",
                    is_maker=False,
                )
            elif c["bid_low"][i] <= pos.stop:
                self._exit(
                    i,
                    pos.stop * (1.0 - self.slippage_rate),
                    "stop",
                    is_maker=False,
                )
            elif pos.target is not None and c["bid_high"][i] >= pos.target:
                self._exit(i, max(pos.target, float(c["bid_low"][i])), "target", is_maker=True)
        else:
            if c["ask_open"][i] >= pos.stop:
                self._exit(
                    i,
                    float(c["ask_open"][i]) * (1.0 + self.slippage_rate),
                    "stop_gap",
                    is_maker=False,
                )
            elif c["ask_high"][i] >= pos.stop:
                self._exit(
                    i,
                    pos.stop * (1.0 + self.slippage_rate),
                    "stop",
                    is_maker=False,
                )
            elif pos.target is not None and c["ask_low"][i] <= pos.target:
                self._exit(i, min(pos.target, float(c["ask_high"][i])), "target", is_maker=True)

    # --- funding accrual ------------------------------------------------------------------

    def _accrue_funding(self, i: int) -> None:
        rates = self.funding_rates
        if not rates:
            return
        bar_open = self.times[i]
        bar_close = bar_open + self.duration
        while self._funding_idx < len(rates) and rates[self._funding_idx].funding_time < bar_open:
            self._funding_idx += 1
        while self._funding_idx < len(rates) and rates[self._funding_idx].funding_time <= bar_close:
            fr = rates[self._funding_idx]
            self._funding_idx += 1
            pos = self.position
            if pos is None or self.instrument.market_kind != "crypto_perp":
                continue
            entry_time = self.times[pos.entry_index]
            if entry_time < fr.funding_time:
                mark_price = (
                    float(self.col["bid_close"][i]) + float(self.col["ask_close"][i])
                ) / 2.0
                cashflow = (
                    -pos.side.sign
                    * float(pos.qty)
                    * mark_price
                    * float(fr.rate)
                    * self.rate(mark_price)
                )
                self.balance += cashflow
                pos.funding_pnl += cashflow

    # --- the close ------------------------------------------------------------------------

    def _apply(self, decision: BarDecision) -> None:
        if self.position is not None:
            self._update_position(self.position, decision)
        self.skipped.extend(SkippedSignal(s.time, s.side, s.reason) for s in decision.skips)
        if decision.entry is not None:
            self._queue_entry(decision.entry)

    def _update_position(self, pos: _OpenCryptoPosition, decision: BarDecision) -> None:
        if decision.best_price is not None:
            pos.best_price = decision.best_price
        if decision.stop is not None:
            pos.stop = decision.stop
        if decision.target is not None:
            pos.target = decision.target
        if decision.close_reason is not None:
            self.pending_close = decision.close_reason

    def _queue_entry(self, entry: EntryIntent) -> None:
        multiplier = self._assess(entry)
        if multiplier == Decimal(0):
            self._skip(entry.signal_index, entry.side, "assessment_skip")
            return
        self.pending_entry = entry
        self.pending_multiplier = multiplier

    def _assess(self, entry: EntryIntent) -> Decimal:
        if self.entry_multiplier is None:
            return Decimal(1)
        multiplier = self.entry_multiplier(entry)
        if not multiplier.is_finite() or not Decimal(0) <= multiplier <= Decimal(1):
            raise ValueError(f"entry_multiplier must be finite and in [0, 1], got {multiplier}")
        return multiplier

    # --- bookkeeping ----------------------------------------------------------------------

    def _exit(self, i: int, price: float, reason: str, *, is_maker: bool) -> None:
        pos = self.position
        assert pos is not None
        qty_f = float(pos.qty)
        gross = pos.side.sign * (price - pos.entry_price) * qty_f * self.rate(price)
        fee_rate = (
            self.config.costs.maker_fee_rate if is_maker else self.config.costs.taker_fee_rate
        )
        exit_fee = qty_f * price * self.rate(price) * float(fee_rate)
        self.balance += gross - exit_fee
        total_fees = pos.entry_fee + exit_fee
        pnl = gross - total_fees + pos.funding_pnl
        risk = abs(pos.entry_price - pos.initial_stop) * qty_f * self.rate(pos.entry_price)
        self.trades.append(
            CryptoTrade(
                side=pos.side,
                signal_time=self.times[pos.signal_index],
                entry_time=self.times[pos.entry_index],
                entry_price=pos.entry_price,
                exit_time=self.times[i],
                exit_price=price,
                qty=pos.qty,
                initial_stop=pos.initial_stop,
                exit_reason=reason,
                fees=total_fees,
                funding_pnl=pos.funding_pnl,
                pnl=pnl,
                r_multiple=pnl / risk,
            )
        )
        self.position = None
        self.pending_close = None

    def _skip(self, signal_index: int, side: Side | None, reason: str) -> None:
        self.skipped.append(SkippedSignal(self.times[signal_index], side, reason))

    def _mark(self, i: int) -> float:
        pos = self.position
        if pos is None:
            return self.balance
        price = float(self.col["bid_close" if pos.is_long else "ask_close"][i])
        unrealised = pos.side.sign * (price - pos.entry_price) * float(pos.qty) * self.rate(price)
        return self.balance + unrealised
