"""UTC-365 crypto performance metrics, buy-and-hold benchmark, and benchmark comparison.

Crypto markets trade 24/7 with daily rolls at 00:00 UTC (365 days/year), isolated from the
FX calendar (17:00 New York roll, 252 trading days/year).
"""

import math
from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal, localcontext
from typing import Final

import numpy as np
import pandas as pd

from desk.market_data.domain.instrument import Instrument
from desk.shared.domain.record import Record

CRYPTO_DAYS_PER_YEAR: Final = 365
_SECONDS_PER_YEAR: Final = 365.25 * 24 * 3600
_JUST_BEFORE: Final = pd.Timedelta(1, "ns")
_BPS_DENOMINATOR: Final = Decimal(10_000)


@dataclass(frozen=True)
class CryptoBenchmarkResult:
    """Net-of-costs result of a crypto buy-and-hold benchmark over a bar series."""

    symbol: str
    start_equity: float
    final_equity: float
    net_pnl: float
    return_pct: float
    cagr_pct: float
    max_drawdown_pct: float
    sharpe: float
    calmar: float | None
    total_fees: float
    equity: pd.Series


class BenchmarkComparison(Record):
    """Comparison of a strategy's net metrics against a crypto buy-and-hold benchmark."""

    strategy_return_pct: float
    benchmark_return_pct: float
    excess_return_pct: float
    strategy_sharpe: float
    benchmark_sharpe: float
    sharpe_diff: float
    strategy_max_drawdown_pct: float
    benchmark_max_drawdown_pct: float
    drawdown_reduction_pct: float
    beats_benchmark: bool


def crypto_equity_by_utc_date(equity: pd.Series) -> pd.DataFrame:
    """Bucket bar-close equity by UTC calendar date (00:00 UTC roll).

    A close at exactly 00:00:00 UTC ends the previous UTC day, matching how FX's
    `closing_trade_dates` handles the 17:00 New York roll.
    """
    index = pd.DatetimeIndex(equity.index)
    utc = index.tz_convert("UTC").tz_localize(None) if index.tz is not None else index
    utc_dates = (utc - _JUST_BEFORE).normalize().rename("utc_date")
    frame = pd.DataFrame({"time": index, "equity": equity.to_numpy(dtype=np.float64)})
    frame.index = utc_dates
    return frame.groupby(level=0, sort=True).last()


def crypto_daily_returns(equity: pd.Series) -> pd.Series:
    """Returns per UTC date of an equity curve that starts with the starting equity and then
    has one value per bar close, indexed by UTC date."""
    day_ends = crypto_equity_by_utc_date(equity.iloc[1:])["equity"]
    daily = np.concatenate([[float(equity.iloc[0])], day_ends.to_numpy(dtype=np.float64)])
    return pd.Series(daily[1:] / daily[:-1] - 1.0, index=day_ends.index, name="return")


def crypto_sharpe(equity: pd.Series) -> float:
    """Annualised Sharpe ratio from UTC daily equity returns (sqrt(365)).

    Returns 0.0 when fewer than 2 daily returns exist or standard deviation is zero/non-finite.
    """
    if len(equity) < 2:
        return 0.0
    returns = crypto_daily_returns(equity).to_numpy(dtype=np.float64)
    if len(returns) < 2:
        return 0.0
    std = float(returns.std(ddof=1))
    mean = float(returns.mean())
    if std == 0.0 or not math.isfinite(std) or not math.isfinite(mean):
        return 0.0
    return float(mean / std * math.sqrt(CRYPTO_DAYS_PER_YEAR))


def crypto_calmar(cagr_pct: float, max_drawdown_pct: float) -> float | None:
    """Calmar ratio (CAGR / max drawdown) when max drawdown > 0, else None."""
    if max_drawdown_pct <= 0.0:
        return None
    return float(cagr_pct / max_drawdown_pct)


def run_buy_and_hold_benchmark(
    bars: pd.DataFrame,
    instrument: Instrument,
    *,
    start_equity: float = 10_000.0,
    fee_rate: Decimal = Decimal("0.0010"),
    slippage_bps: Decimal = Decimal("5"),
) -> CryptoBenchmarkResult:
    """Simulate a net-of-costs crypto buy-and-hold benchmark on `bars`.

    Buys at bar 0 `ask_open` with slippage and entry fee, marks to market at each bar's
    `bid_close`, and liquidates on the final bar's `bid_close` net of exit slippage and fee.
    """
    if bars.empty:
        raise ValueError("cannot run benchmark on empty bars")
    if start_equity <= 0.0 or not math.isfinite(start_equity):
        raise ValueError(f"start_equity must be positive, got {start_equity!r}")
    if instrument.market_kind == "fx":
        raise ValueError(
            f"buy-and-hold crypto benchmark does not accept fx instrument {instrument.symbol!r}"
        )
    if not fee_rate.is_finite() or fee_rate < 0:
        raise ValueError(f"fee_rate must be finite and non-negative, got {fee_rate!r}")
    if not slippage_bps.is_finite() or slippage_bps < 0 or slippage_bps >= _BPS_DENOMINATOR:
        raise ValueError(
            f"slippage_bps must be finite and in [0, {_BPS_DENOMINATOR}), got {slippage_bps!r}"
        )

    start_dec = Decimal(str(start_equity))
    slip_frac = slippage_bps / _BPS_DENOMINATOR

    ask_open_0 = Decimal(str(float(bars["ask_open"].iloc[0])))
    if ask_open_0 <= 0:
        raise ValueError(f"entry ask_open must be positive, got {ask_open_0!r}")
    entry_price = ask_open_0 * (Decimal(1) + slip_frac)
    with localcontext() as ctx:
        ctx.rounding = ROUND_FLOOR
        raw_qty = start_dec / (entry_price * (Decimal(1) + fee_rate))
    if instrument.qty_step is not None:
        qty = (raw_qty // instrument.qty_step) * instrument.qty_step
    else:
        qty = raw_qty
    if instrument.min_qty is not None and qty < instrument.min_qty:
        raise ValueError(
            f"sized qty {qty} is below instrument min_qty {instrument.min_qty}"
            f" for {instrument.symbol}"
        )
    if qty <= 0:
        raise ValueError(f"sized qty must be positive, got {qty}")

    entry_notional = qty * entry_price
    entry_fee = entry_notional * fee_rate
    remaining_cash = start_dec - entry_notional - entry_fee

    bid_closes = bars["bid_close"].to_numpy(dtype=np.float64)
    qty_float = float(qty)
    cash_float = float(remaining_cash)
    bar_equity = cash_float + qty_float * bid_closes

    exit_bid = Decimal(str(float(bid_closes[-1])))
    exit_price = exit_bid * (Decimal(1) - slip_frac)
    exit_notional = qty * exit_price
    exit_fee = exit_notional * fee_rate
    final_equity = float(remaining_cash + exit_notional - exit_fee)
    bar_equity[-1] = final_equity

    index = pd.DatetimeIndex(bars.index)
    duration = _infer_bar_duration(index)
    times = pd.DatetimeIndex([index[0], *(index + duration)], name="time")
    equity = pd.Series(
        np.concatenate([[start_equity], bar_equity]),
        index=times,
        name="equity",
        dtype=np.float64,
    )

    cagr = _cagr_pct(equity)
    max_dd = _max_drawdown_pct(equity.to_numpy(dtype=np.float64))
    sharpe = crypto_sharpe(equity)
    return CryptoBenchmarkResult(
        symbol=instrument.symbol,
        start_equity=start_equity,
        final_equity=final_equity,
        net_pnl=final_equity - start_equity,
        return_pct=(final_equity / start_equity - 1.0) * 100.0,
        cagr_pct=cagr,
        max_drawdown_pct=max_dd,
        sharpe=sharpe,
        calmar=crypto_calmar(cagr, max_dd),
        total_fees=float(entry_fee + exit_fee),
        equity=equity,
    )


def compare_against_benchmark(
    *,
    strategy_return_pct: float,
    strategy_sharpe: float,
    strategy_max_drawdown_pct: float,
    benchmark: CryptoBenchmarkResult,
) -> BenchmarkComparison:
    """Compare a strategy's net return, Sharpe and drawdown against a crypto benchmark."""
    beats = (
        strategy_return_pct > 0.0
        and strategy_sharpe > benchmark.sharpe
        and strategy_max_drawdown_pct <= benchmark.max_drawdown_pct
    )
    return BenchmarkComparison(
        strategy_return_pct=strategy_return_pct,
        benchmark_return_pct=benchmark.return_pct,
        excess_return_pct=strategy_return_pct - benchmark.return_pct,
        strategy_sharpe=strategy_sharpe,
        benchmark_sharpe=benchmark.sharpe,
        sharpe_diff=strategy_sharpe - benchmark.sharpe,
        strategy_max_drawdown_pct=strategy_max_drawdown_pct,
        benchmark_max_drawdown_pct=benchmark.max_drawdown_pct,
        drawdown_reduction_pct=benchmark.max_drawdown_pct - strategy_max_drawdown_pct,
        beats_benchmark=beats,
    )


def _infer_bar_duration(index: pd.DatetimeIndex) -> pd.Timedelta:
    if len(index) >= 2:
        diffs = index[1:] - index[:-1]
        positive = diffs[diffs > pd.Timedelta(0)]
        if len(positive) > 0:
            return pd.Timedelta(positive.min())
    if isinstance(index.freq, pd.offsets.Tick):
        return pd.Timedelta(index.freq)
    return pd.Timedelta(0)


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
