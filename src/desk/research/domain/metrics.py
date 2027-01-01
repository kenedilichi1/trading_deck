"""Backtest metrics, all net of costs (trade P&L already includes spread, slippage and
commission)."""

import math
from collections.abc import Sequence

import numpy as np
import pandas as pd

from desk.market_data.domain.calendar import closing_trade_dates
from desk.research.domain.result import Metrics, Trade
from desk.strategies.domain.blocks.base import BoolArray

TRADING_DAYS_PER_YEAR = 252
_SECONDS_PER_YEAR = 365.25 * 24 * 3600


def compute_metrics(trades: Sequence[Trade], equity: pd.Series, in_market: BoolArray) -> Metrics:
    """`equity` starts with the starting equity, then one value per bar close."""
    values = equity.to_numpy(dtype=np.float64)
    start, final = float(values[0]), float(values[-1])
    pnls = np.array([t.pnl for t in trades], dtype=np.float64)
    gross_loss = float(-pnls[pnls < 0].sum())
    return Metrics(
        net_pnl=final - start,
        return_pct=(final / start - 1) * 100,
        cagr_pct=_cagr_pct(equity),
        max_drawdown_pct=_max_drawdown_pct(values),
        sharpe=_sharpe(equity),
        profit_factor=float(pnls[pnls > 0].sum()) / gross_loss if gross_loss > 0 else None,
        win_rate_pct=float((pnls > 0).mean() * 100) if len(pnls) else 0.0,
        trades=len(trades),
        average_r=float(np.mean([t.r_multiple for t in trades])) if trades else 0.0,
        exposure_pct=float(np.mean(in_market) * 100) if len(in_market) else 0.0,
    )


def _cagr_pct(equity: pd.Series) -> float:
    start, final = float(equity.iloc[0]), float(equity.iloc[-1])
    years = (equity.index[-1] - equity.index[0]).total_seconds() / _SECONDS_PER_YEAR
    if final <= 0:
        return -100.0
    if years <= 0:
        return 0.0
    return float(((final / start) ** (1 / years) - 1) * 100)


def _max_drawdown_pct(values: np.ndarray) -> float:
    peaks = np.maximum.accumulate(values)
    return float(((peaks - values) / peaks).max() * 100)


def equity_by_trade_date(equity: pd.Series) -> pd.DataFrame:
    """The last of `equity` (values stamped at bar closes) on each FX trade date (17:00
    New York roll): indexed by trade date, with the close `time` and the `equity`. A close
    at exactly 17:00 New York ends its trade date, so intraday curves and NY-close D1 curves
    bucket the same way."""
    index = pd.DatetimeIndex(equity.index)
    frame = pd.DataFrame({"time": index, "equity": equity.to_numpy(dtype=np.float64)})
    frame.index = closing_trade_dates(index).rename("trade_date")
    return frame.groupby(level=0, sort=True).last()


def daily_returns(equity: pd.Series) -> pd.Series:
    """Returns per FX trade date (17:00 New York roll) of an equity curve that starts with
    the starting equity and then has one value per bar close, indexed by trade date."""
    day_ends = equity_by_trade_date(equity.iloc[1:])["equity"]
    daily = np.concatenate([[float(equity.iloc[0])], day_ends.to_numpy(dtype=np.float64)])
    return pd.Series(daily[1:] / daily[:-1] - 1, index=day_ends.index, name="return")


def _sharpe(equity: pd.Series) -> float:
    returns = daily_returns(equity).to_numpy(dtype=np.float64)
    if len(returns) < 2:
        return 0.0
    std = float(returns.std(ddof=1))
    if std == 0 or not math.isfinite(std):
        return 0.0
    return float(returns.mean() / std * math.sqrt(TRADING_DAYS_PER_YEAR))
