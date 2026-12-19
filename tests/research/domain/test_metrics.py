import math
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from desk.research.domain.metrics import compute_metrics, equity_by_trade_date
from desk.research.domain.result import Trade
from desk.shared.domain.primitives import Side

T0 = datetime(2024, 1, 1, tzinfo=UTC)


def trade(pnl: float, r: float) -> Trade:
    return Trade(
        side=Side.BUY,
        signal_time=T0,
        entry_time=T0,
        entry_price=1.1,
        exit_time=T0,
        exit_price=1.1,
        units=1000,
        initial_stop=1.09,
        exit_reason="stop",
        commission=0.07,
        pnl=pnl,
        r_multiple=r,
    )


def curve(values: list[float], *, start: datetime = T0, step: timedelta) -> pd.Series:
    index = pd.DatetimeIndex([start + k * step for k in range(len(values))], name="time")
    return pd.Series(values, index=index, dtype=np.float64)


def test_trade_statistics() -> None:
    trades = [trade(100, 2.0), trade(-50, -1.0), trade(-25, -0.5), trade(75, 1.5)]
    equity = curve([10_000, 10_100, 10_050, 10_025, 10_100], step=timedelta(days=1))
    m = compute_metrics(trades, equity, np.array([True, True, False, False]))
    assert m.trades == 4
    assert m.net_pnl == pytest.approx(100)
    assert m.return_pct == pytest.approx(1.0)
    assert m.win_rate_pct == pytest.approx(50.0)
    assert m.profit_factor == pytest.approx(175 / 75)
    assert m.average_r == pytest.approx(0.5)
    assert m.exposure_pct == pytest.approx(50.0)


def test_max_drawdown_is_from_the_running_peak() -> None:
    equity = curve([10_000, 11_000, 9_900, 10_500, 12_000, 11_400], step=timedelta(days=1))
    m = compute_metrics([], equity, np.zeros(5, np.bool_))
    assert m.max_drawdown_pct == pytest.approx(10.0)  # 11,000 -> 9,900


def test_cagr_over_two_years() -> None:
    equity = curve([10_000, 12_100], step=timedelta(days=2 * 365.25))
    m = compute_metrics([], equity, np.zeros(1, np.bool_))
    assert m.cagr_pct == pytest.approx(10.0)


def test_sharpe_from_daily_returns_annualised() -> None:
    # Hourly curve over 4 FX trade dates; only each trade date's last value counts, against
    # the start. 22:00 UTC is 17:00 New York in January: the close that ends a trade date.
    day_ends = [10_100.0, 10_000.0, 10_200.0, 10_100.0]
    values = [10_000.0]
    for end in day_ends:
        values += [end - 30, end]  # an intraday wiggle that must not count
    index = [T0] + [T0 + timedelta(days=d, hours=h) for d in range(4) for h in (11, 22)]
    equity = pd.Series(values, index=pd.DatetimeIndex(index, name="time"))
    m = compute_metrics([], equity, np.zeros(8, np.bool_))
    daily = np.array([10_000.0, *day_ends])
    returns = daily[1:] / daily[:-1] - 1
    expected = returns.mean() / returns.std(ddof=1) * math.sqrt(252)
    assert m.sharpe == pytest.approx(expected)


def fx_week_hourly_closes(weeks: int, start: str) -> pd.DatetimeIndex:
    """Close times of H1 bars from Sunday 17:00 to Friday 17:00 New York, `weeks` weeks."""
    opens = pd.date_range(start, periods=weeks * 7 * 24, freq="h", tz="UTC")
    ny = opens.tz_convert("America/New_York")
    after_sunday_open = (ny.day_of_week == 6) & (ny.hour >= 17)
    before_friday_close = (ny.day_of_week < 4) | ((ny.day_of_week == 4) & (ny.hour < 17))
    return opens[after_sunday_open | before_friday_close] + pd.Timedelta(hours=1)


def test_sharpe_is_the_same_for_an_h1_curve_and_the_same_pnl_at_the_ny_close() -> None:
    # Ten weeks across the March 2024 US DST change. Days bucket on the FX trade date (17:00
    # New York roll), so an intraday curve and a curve sampled only at the New York close
    # (as NY-close D1 bars are) have the same daily returns and the same Sharpe.
    closes = fx_week_hourly_closes(10, "2024-02-11 21:00")
    rng = np.random.default_rng(0)
    values = 10_000 * np.cumprod(1 + rng.normal(0.00002, 0.001, len(closes)))
    start = closes[0] - pd.Timedelta(hours=1)
    h1 = pd.Series([10_000.0, *values], index=pd.DatetimeIndex([start, *closes], name="time"))
    at_ny_close = closes.tz_convert("America/New_York").hour == 17
    d1 = pd.concat([h1.iloc[:1], h1.iloc[1:][at_ny_close]])
    assert len(d1) == 1 + 10 * 5
    h1_sharpe = compute_metrics([], h1, np.zeros(len(h1) - 1, np.bool_)).sharpe
    d1_sharpe = compute_metrics([], d1, np.zeros(len(d1) - 1, np.bool_)).sharpe
    assert h1_sharpe == pytest.approx(d1_sharpe)
    assert h1_sharpe != 0


def test_equity_by_trade_date_keeps_each_trade_dates_last_close() -> None:
    # 21:00 and 22:00 UTC closes end Monday's trade date; 23:00 UTC is Tuesday's.
    times = ["2024-01-08 12:00", "2024-01-08 21:00", "2024-01-08 22:00", "2024-01-08 23:00"]
    index = pd.DatetimeIndex([pd.Timestamp(t, tz="UTC") for t in times], name="time")
    equity = pd.Series([10_000.0, 10_010.0, 10_020.0, 10_030.0], index=index)
    daily = equity_by_trade_date(equity)
    assert [d.date() for d in daily.index] == [date(2024, 1, 8), date(2024, 1, 9)]
    assert list(daily["equity"]) == [10_020.0, 10_030.0]
    assert list(daily["time"]) == [index[2], index[3]]


def test_no_trades_and_flat_equity() -> None:
    equity = curve([10_000, 10_000, 10_000], step=timedelta(days=1))
    m = compute_metrics([], equity, np.zeros(2, np.bool_))
    assert m.trades == 0
    assert m.net_pnl == 0
    assert m.sharpe == 0
    assert m.win_rate_pct == 0
    assert m.average_r == 0
    assert m.profit_factor is None
    assert m.max_drawdown_pct == 0


def test_profit_factor_undefined_without_losses() -> None:
    equity = curve([10_000, 10_100], step=timedelta(days=1))
    m = compute_metrics([trade(100, 2.0)], equity, np.ones(1, np.bool_))
    assert m.profit_factor is None
    assert m.win_rate_pct == 100


def test_total_loss_gives_minus_100_cagr() -> None:
    equity = curve([10_000, 0], step=timedelta(days=365))
    assert compute_metrics([], equity, np.zeros(1, np.bool_)).cagr_pct == -100
