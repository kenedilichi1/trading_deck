"""Strategy B — Two-Leg Spot + Perpetual Funding-Rate Capture backtest engine.

Delta-neutral carry strategy: buys spot and shorts an equal quantity of the matching
perpetual futures contract (1x short perp margin) when 8-hour funding rates stay above
an entry threshold, collecting positive funding while hedging directional spot exposure,
and unwinds both legs on funding flip or if an upward perp move erodes short perp margin
below a safety buffer.

Strictly causal: signals at bar `i` close fill no earlier than bar `i + 1` open, all
results are net of spot/perp fees and slippage, and performance is measured with UTC-365
metrics against a spot buy-and-hold benchmark.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_FLOOR, Decimal, localcontext
from typing import Final, Literal, Self

import numpy as np
import pandas as pd
from pydantic import Field, model_validator

from desk.market_data.domain.funding import FundingRate
from desk.market_data.domain.instrument import Instrument
from desk.research.domain.crypto_backtest import CryptoMetrics
from desk.research.domain.crypto_benchmark import (
    BenchmarkComparison,
    CryptoBenchmarkResult,
    compare_against_benchmark,
    crypto_calmar,
    crypto_sharpe,
    run_buy_and_hold_benchmark,
)
from desk.shared.domain.record import Record
from desk.strategies.domain.blocks.base import BoolArray

_SECONDS_PER_YEAR: Final = 365.25 * 24 * 3600
_BPS_DENOMINATOR: Final = 10_000.0

ExitReason = Literal["funding_flip", "margin_buffer_stop", "end_of_data"]


class FundingCaptureConfig(Record):
    """Settings for Strategy B (at most 4 tunable strategy parameters)."""

    start_equity: float = Field(default=10_000.0, gt=0, allow_inf_nan=False)
    allocation_pct: float = Field(default=80.0, gt=0, le=100.0, allow_inf_nan=False)

    # Tunable parameters (4 max)
    entry_annualized_pct: float = Field(default=15.0, ge=0, allow_inf_nan=False)
    exit_annualized_pct: float = Field(default=0.0, allow_inf_nan=False)
    entry_confirm_periods: int = Field(default=3, ge=1, le=30)
    exit_confirm_periods: int = Field(default=2, ge=1, le=30)

    # Margin safety guardrail
    min_margin_buffer_pct: float = Field(default=20.0, gt=0, lt=100.0, allow_inf_nan=False)

    # Trading costs (always on)
    spot_fee_rate: Decimal = Field(default=Decimal("0.0010"), ge=0, lt=1, allow_inf_nan=False)
    perp_fee_rate: Decimal = Field(default=Decimal("0.00055"), ge=0, lt=1, allow_inf_nan=False)
    slippage_bps: Decimal = Field(default=Decimal("5"), ge=0, lt=1000, allow_inf_nan=False)

    @model_validator(mode="after")
    def _exit_below_entry(self) -> Self:
        if self.exit_annualized_pct >= self.entry_annualized_pct:
            raise ValueError(
                f"exit_annualized_pct ({self.exit_annualized_pct}) must be strictly less than "
                f"entry_annualized_pct ({self.entry_annualized_pct})"
            )
        return self


_DEFAULT_CONFIG: Final = FundingCaptureConfig()


@dataclass(frozen=True)
class FundingCaptureTrade:
    entry_time: datetime
    exit_time: datetime
    qty: Decimal
    spot_entry_price: float
    perp_entry_price: float
    spot_exit_price: float
    perp_exit_price: float
    funding_periods: int
    funding_collected: float
    basis_pnl: float
    total_fees: float
    net_pnl: float
    exit_reason: ExitReason


@dataclass(frozen=True)
class FundingCaptureResult:
    trades: tuple[FundingCaptureTrade, ...]
    equity: pd.Series
    in_market: BoolArray
    metrics: CryptoMetrics
    benchmark: CryptoBenchmarkResult
    comparison: BenchmarkComparison


@dataclass
class _OpenPairPosition:
    entry_index: int
    entry_time: datetime
    qty: Decimal
    spot_entry_price: float
    perp_entry_price: float
    perp_margin: float
    entry_fees: float
    funding_periods: int = 0
    funding_collected: float = 0.0


def run_funding_capture(
    spot_bars: pd.DataFrame,
    perp_bars: pd.DataFrame,
    funding_rates: Sequence[FundingRate],
    *,
    spot_instrument: Instrument,
    perp_instrument: Instrument,
    config: FundingCaptureConfig = _DEFAULT_CONFIG,
) -> FundingCaptureResult:
    """Simulate two-leg spot + perp funding-rate capture net of fees and slippage."""
    _validate_instruments(spot_instrument, perp_instrument)
    aligned_spot, aligned_perp = _align_bars(spot_bars, perp_bars)
    ordered_funding = _validate_funding_rates(funding_rates, perp_instrument.symbol)

    common = aligned_spot.index
    assert isinstance(common, pd.DatetimeIndex)
    duration_td = _infer_bar_duration(common)

    sim = _FundingCaptureSimulation(
        spot_bars=aligned_spot,
        perp_bars=aligned_perp,
        spot_instrument=spot_instrument,
        perp_instrument=perp_instrument,
        funding_rates=ordered_funding,
        duration=duration_td.to_pytimedelta(),
        config=config,
    )
    for i in range(len(common)):
        sim.step(i)

    times = pd.DatetimeIndex([common[0], *(common + duration_td)], name="time")
    equity = pd.Series(
        [config.start_equity, *sim.equity], index=times, name="equity", dtype=np.float64
    )
    metrics = _compute_metrics(sim.trades, equity, sim.in_market)
    benchmark = run_buy_and_hold_benchmark(
        aligned_spot,
        spot_instrument,
        start_equity=config.start_equity,
        fee_rate=config.spot_fee_rate,
        slippage_bps=config.slippage_bps,
    )
    comparison = compare_against_benchmark(
        strategy_return_pct=metrics.return_pct,
        strategy_sharpe=metrics.sharpe,
        strategy_max_drawdown_pct=metrics.max_drawdown_pct,
        benchmark=benchmark,
    )
    return FundingCaptureResult(
        trades=tuple(sim.trades),
        equity=equity,
        in_market=sim.in_market,
        metrics=metrics,
        benchmark=benchmark,
        comparison=comparison,
    )


def _validate_instruments(spot: Instrument, perp: Instrument) -> None:
    if spot.market_kind != "crypto_spot":
        raise ValueError(
            f"spot_instrument must have market_kind 'crypto_spot', got {spot.market_kind!r} "
            f"for {spot.symbol!r}"
        )
    if perp.market_kind != "crypto_perp":
        raise ValueError(
            f"perp_instrument must have market_kind 'crypto_perp', got {perp.market_kind!r} "
            f"for {perp.symbol!r}"
        )
    if spot.base != perp.base or spot.quote != perp.quote:
        raise ValueError(
            f"spot ({spot.base}/{spot.quote}) and perp ({perp.base}/{perp.quote}) "
            "base/quote currencies do not match"
        )


def _align_bars(
    spot_bars: pd.DataFrame, perp_bars: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame]:
    if spot_bars.empty:
        raise ValueError("spot_bars must not be empty")
    if perp_bars.empty:
        raise ValueError("perp_bars must not be empty")
    if not isinstance(spot_bars.index, pd.DatetimeIndex) or not isinstance(
        perp_bars.index, pd.DatetimeIndex
    ):
        raise ValueError("spot_bars and perp_bars must have DatetimeIndex")
    if spot_bars.index.tz is None or perp_bars.index.tz is None:
        raise ValueError("spot_bars and perp_bars must have timezone-aware UTC timestamps")
    if spot_bars.index.has_duplicates or perp_bars.index.has_duplicates:
        raise ValueError("spot_bars and perp_bars must not contain duplicate timestamps")

    spot_utc = spot_bars.copy()
    spot_utc.index = spot_bars.index.tz_convert("UTC")
    perp_utc = perp_bars.copy()
    perp_utc.index = perp_bars.index.tz_convert("UTC")

    common = spot_utc.index.intersection(perp_utc.index).sort_values()
    if common.empty:
        raise ValueError("no overlapping bar timestamps between spot_bars and perp_bars")
    return spot_utc.loc[common], perp_utc.loc[common]


def _validate_funding_rates(
    funding_rates: Sequence[FundingRate], perp_symbol: str
) -> tuple[FundingRate, ...]:
    seen: set[datetime] = set()
    for fr in funding_rates:
        if fr.symbol != perp_symbol:
            raise ValueError(
                f"funding rate symbol {fr.symbol!r} does not match perp instrument {perp_symbol!r}"
            )
        if fr.funding_time in seen:
            raise ValueError(
                f"duplicate funding rate timestamp {fr.funding_time.isoformat()} "
                f"for {perp_symbol!r}"
            )
        seen.add(fr.funding_time)
    return tuple(sorted(funding_rates, key=lambda fr: fr.funding_time))


def _infer_bar_duration(index: pd.DatetimeIndex) -> pd.Timedelta:
    if len(index) >= 2:
        diffs = index[1:] - index[:-1]
        positive = diffs[diffs > pd.Timedelta(0)]
        if len(positive) > 0:
            return pd.Timedelta(positive.min())
    if isinstance(index.freq, pd.offsets.Tick):
        return pd.Timedelta(index.freq)
    return pd.Timedelta(0)


def _decimal(value: float) -> Decimal:
    return Decimal(repr(round(value, 10)))


def _coarser_qty_step(spot: Instrument, perp: Instrument) -> Decimal:
    if spot.qty_step is not None and perp.qty_step is not None:
        return max(spot.qty_step, perp.qty_step)
    if spot.qty_step is not None:
        return spot.qty_step
    if perp.qty_step is not None:
        return perp.qty_step
    return Decimal(max(spot.unit_step, perp.unit_step))


def _compute_metrics(
    trades: Sequence[FundingCaptureTrade], equity: pd.Series, in_market: BoolArray
) -> CryptoMetrics:
    values = equity.to_numpy(dtype=np.float64)
    start, final = float(values[0]), float(values[-1])
    pnls = np.array([t.net_pnl for t in trades], dtype=np.float64)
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
        average_r=0.0,
        exposure_pct=float(np.mean(in_market) * 100.0) if len(in_market) else 0.0,
        total_fees=float(sum(t.total_fees for t in trades)),
        total_funding_pnl=float(sum(t.funding_collected for t in trades)),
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


class _FundingCaptureSimulation:
    def __init__(
        self,
        *,
        spot_bars: pd.DataFrame,
        perp_bars: pd.DataFrame,
        spot_instrument: Instrument,
        perp_instrument: Instrument,
        funding_rates: tuple[FundingRate, ...],
        duration: timedelta,
        config: FundingCaptureConfig,
    ) -> None:
        index = spot_bars.index
        assert isinstance(index, pd.DatetimeIndex)
        self.times: list[datetime] = [ts.to_pydatetime() for ts in index]
        self.n = len(self.times)
        self.spot_col = {name: spot_bars[name].to_numpy(dtype=np.float64) for name in spot_bars}
        self.perp_col = {name: perp_bars[name].to_numpy(dtype=np.float64) for name in perp_bars}
        self.spot_instrument = spot_instrument
        self.perp_instrument = perp_instrument
        self.qty_step = _coarser_qty_step(spot_instrument, perp_instrument)
        self.funding_rates = funding_rates
        self.duration = duration
        self.config = config
        self.slippage_rate = float(config.slippage_bps) / _BPS_DENOMINATOR
        self.spot_fee_rate = float(config.spot_fee_rate)
        self.perp_fee_rate = float(config.perp_fee_rate)

        self.balance = float(config.start_equity)
        self.position: _OpenPairPosition | None = None
        self.pending_entry = False
        self.pending_exit: ExitReason | None = None
        self._entry_streak = 0
        self._exit_streak = 0
        self._funding_idx = 0
        while self._funding_idx < len(funding_rates) and (
            funding_rates[self._funding_idx].funding_time < self.times[0]
        ):
            self._funding_idx += 1

        self.trades: list[FundingCaptureTrade] = []
        self.equity: list[float] = []
        self.in_market = np.zeros(self.n, dtype=np.bool_)

    def step(self, i: int) -> None:
        self._at_open(i)
        self.in_market[i] = self.position is not None

        stopped_this_bar = False
        if self.position is not None:
            stopped_this_bar = self._check_margin_buffer(i)

        observed = self._consume_funding(i)
        if self.position is not None:
            self._accrue_funding(i, observed)

        if self.position is not None and i == self.n - 1:
            self._close_position(i, at="close", reason="end_of_data")
        elif i < self.n - 1 and not stopped_this_bar:
            self._update_signals(observed)

        self.equity.append(self._mark(i))

    # --- bar open -------------------------------------------------------------------------

    def _at_open(self, i: int) -> None:
        if self.position is not None and self.pending_exit is not None:
            reason, self.pending_exit = self.pending_exit, None
            self._close_position(i, at="open", reason=reason)
        if self.position is None and self.pending_entry:
            self.pending_entry = False
            self._open_position(i)

    def _open_position(self, i: int) -> None:
        if self.balance <= 0.0:
            return
        spot_entry = float(self.spot_col["ask_open"][i]) * (1.0 + self.slippage_rate)
        perp_entry = float(self.perp_col["bid_open"][i]) * (1.0 - self.slippage_rate)
        if spot_entry <= 0.0 or perp_entry <= 0.0:
            return

        leg_notional = _decimal(self.balance) * _decimal(self.config.allocation_pct) / Decimal(200)
        denom = max(_decimal(spot_entry), _decimal(perp_entry))
        with localcontext() as ctx:
            ctx.rounding = ROUND_FLOOR
            steps = (leg_notional / denom / self.qty_step).to_integral_value(rounding=ROUND_FLOOR)
        qty = steps * self.qty_step

        if qty <= 0:
            return
        if self.spot_instrument.min_qty is not None and qty < self.spot_instrument.min_qty:
            return
        if self.perp_instrument.min_qty is not None and qty < self.perp_instrument.min_qty:
            return

        qty_f = float(qty)
        entry_fees = (
            qty_f * spot_entry * self.spot_fee_rate + qty_f * perp_entry * self.perp_fee_rate
        )
        self.balance -= entry_fees
        self.position = _OpenPairPosition(
            entry_index=i,
            entry_time=self.times[i],
            qty=qty,
            spot_entry_price=spot_entry,
            perp_entry_price=perp_entry,
            perp_margin=qty_f * perp_entry,
            entry_fees=entry_fees,
        )
        self._entry_streak = 0
        self._exit_streak = 0

    # --- intrabar margin safety -----------------------------------------------------------

    def _check_margin_buffer(self, i: int) -> bool:
        pos = self.position
        assert pos is not None
        perp_ask_high = float(self.perp_col["ask_high"][i])
        remaining_margin = pos.perp_margin - float(pos.qty) * (perp_ask_high - pos.perp_entry_price)
        buffer_pct = (remaining_margin / pos.perp_margin) * 100.0
        if buffer_pct < self.config.min_margin_buffer_pct:
            self._close_position(i, at="close", reason="margin_buffer_stop")
            return True
        return False

    # --- funding accrual and signal updates -----------------------------------------------

    def _consume_funding(self, i: int) -> list[FundingRate]:
        rates = self.funding_rates
        if self._funding_idx >= len(rates):
            return []
        bar_close = self.times[i] + self.duration
        observed: list[FundingRate] = []
        while self._funding_idx < len(rates) and rates[self._funding_idx].funding_time <= bar_close:
            observed.append(rates[self._funding_idx])
            self._funding_idx += 1
        return observed

    def _accrue_funding(self, i: int, observed: Sequence[FundingRate]) -> None:
        pos = self.position
        if pos is None or not observed:
            return
        perp_mid_close = (
            float(self.perp_col["bid_close"][i]) + float(self.perp_col["ask_close"][i])
        ) / 2.0
        qty_f = float(pos.qty)
        for fr in observed:
            # Accrue only funding timestamps strictly after entry_time (prevents counting
            # funding that settled at or before the entry fill).
            if fr.funding_time > pos.entry_time:
                cashflow = qty_f * perp_mid_close * float(fr.rate)
                self.balance += cashflow
                pos.funding_collected += cashflow
                pos.funding_periods += 1

    def _update_signals(self, observed: Sequence[FundingRate]) -> None:
        if not observed:
            return
        if self.position is None:
            for fr in observed:
                if float(fr.annualized_pct) >= self.config.entry_annualized_pct:
                    self._entry_streak += 1
                else:
                    self._entry_streak = 0
            if self._entry_streak >= self.config.entry_confirm_periods:
                self.pending_entry = True
        else:
            for fr in observed:
                if float(fr.annualized_pct) < self.config.exit_annualized_pct:
                    self._exit_streak += 1
                else:
                    self._exit_streak = 0
            if self._exit_streak >= self.config.exit_confirm_periods:
                self.pending_exit = "funding_flip"

    # --- bookkeeping ----------------------------------------------------------------------

    def _close_position(self, i: int, *, at: Literal["open", "close"], reason: ExitReason) -> None:
        pos = self.position
        assert pos is not None
        spot_exit = float(self.spot_col[f"bid_{at}"][i]) * (1.0 - self.slippage_rate)
        perp_exit = float(self.perp_col[f"ask_{at}"][i]) * (1.0 + self.slippage_rate)
        exit_time = self.times[i] if at == "open" else self.times[i] + self.duration

        qty_f = float(pos.qty)
        basis_pnl = (
            (spot_exit - pos.spot_entry_price) - (perp_exit - pos.perp_entry_price)
        ) * qty_f
        exit_fees = qty_f * spot_exit * self.spot_fee_rate + qty_f * perp_exit * self.perp_fee_rate
        total_fees = pos.entry_fees + exit_fees
        self.balance += basis_pnl - exit_fees
        net_pnl = basis_pnl + pos.funding_collected - total_fees

        self.trades.append(
            FundingCaptureTrade(
                entry_time=pos.entry_time,
                exit_time=exit_time,
                qty=pos.qty,
                spot_entry_price=pos.spot_entry_price,
                perp_entry_price=pos.perp_entry_price,
                spot_exit_price=spot_exit,
                perp_exit_price=perp_exit,
                funding_periods=pos.funding_periods,
                funding_collected=pos.funding_collected,
                basis_pnl=basis_pnl,
                total_fees=total_fees,
                net_pnl=net_pnl,
                exit_reason=reason,
            )
        )
        self.position = None
        self.pending_exit = None
        self._entry_streak = 0
        self._exit_streak = 0

    def _mark(self, i: int) -> float:
        pos = self.position
        if pos is None:
            return self.balance
        qty_f = float(pos.qty)
        unrealised_spot = (float(self.spot_col["bid_close"][i]) - pos.spot_entry_price) * qty_f
        unrealised_perp = -(float(self.perp_col["ask_close"][i]) - pos.perp_entry_price) * qty_f
        return self.balance + unrealised_spot + unrealised_perp
