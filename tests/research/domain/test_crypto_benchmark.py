"""Tests for UTC-365 crypto metrics, BTC buy-and-hold benchmark, and benchmark comparison."""

import math
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS, INSTRUMENTS
from desk.research.domain.crypto_benchmark import (
    CRYPTO_DAYS_PER_YEAR,
    BenchmarkComparison,
    CryptoBenchmarkResult,
    compare_against_benchmark,
    crypto_calmar,
    crypto_daily_returns,
    crypto_equity_by_utc_date,
    crypto_sharpe,
    run_buy_and_hold_benchmark,
)
from tests.bar_fixtures import bars_from_ohlc

BTCUSDT = CRYPTO_INSTRUMENTS["BTCUSDT"]
EURUSD = INSTRUMENTS["EURUSD"]
T0 = datetime(2024, 1, 1, tzinfo=UTC)


def _curve(values: list[float], *, start: datetime = T0, step: timedelta) -> pd.Series:
    index = pd.DatetimeIndex([start + k * step for k in range(len(values))], name="time")
    return pd.Series(values, index=index, dtype=np.float64)


# --- UTC-365 daily bucketing and Sharpe -------------------------------------------------


def test_crypto_days_per_year_is_365() -> None:
    assert CRYPTO_DAYS_PER_YEAR == 365


def test_crypto_equity_by_utc_date_rolls_at_midnight_utc_and_keeps_weekends() -> None:
    # 2024-01-06 is Saturday, 2024-01-07 is Sunday.
    # A close at exactly 00:00:00 UTC ends the previous UTC day.
    times = [
        "2024-01-06 12:00",
        "2024-01-06 23:00",
        "2024-01-07 00:00",  # ends 2024-01-06
        "2024-01-07 01:00",  # starts 2024-01-07
        "2024-01-08 00:00",  # ends 2024-01-07
    ]
    index = pd.DatetimeIndex([pd.Timestamp(t, tz="UTC") for t in times], name="time")
    equity = pd.Series([10_000.0, 10_050.0, 10_100.0, 10_080.0, 10_200.0], index=index)

    daily = crypto_equity_by_utc_date(equity)

    assert [d.date() for d in daily.index] == [date(2024, 1, 6), date(2024, 1, 7)]
    assert list(daily["equity"]) == [10_100.0, 10_200.0]
    assert list(daily["time"]) == [index[2], index[4]]


def test_crypto_sharpe_uses_utc_day_ends_and_sqrt_365() -> None:
    day_ends = [10_100.0, 10_000.0, 10_200.0, 10_150.0]
    values = [10_000.0]
    for end in day_ends:
        values += [end - 40.0, end]  # intraday wiggle at 12:00 UTC must not count
    index = [T0] + [
        T0 + timedelta(days=d, hours=h)
        for d in range(4)
        for h in (12, 24)  # 12:00 UTC and next-day 00:00 UTC
    ]
    equity = pd.Series(values, index=pd.DatetimeIndex(index, name="time"), dtype=np.float64)

    daily = np.array([10_000.0, *day_ends])
    returns = daily[1:] / daily[:-1] - 1
    expected = float(returns.mean() / returns.std(ddof=1) * math.sqrt(365))

    assert crypto_sharpe(equity) == pytest.approx(expected)


def test_crypto_sharpe_matches_between_h1_and_d1_across_weekends() -> None:
    # 14 full 24/7 days = 336 hourly closes (includes two weekends).
    closes = pd.date_range("2024-01-01 01:00", periods=14 * 24, freq="1h", tz="UTC")
    rng = np.random.default_rng(42)
    values = 10_000.0 * np.cumprod(1 + rng.normal(0.0002, 0.005, len(closes)))
    start = closes[0] - pd.Timedelta(hours=1)
    h1 = pd.Series([10_000.0, *values], index=pd.DatetimeIndex([start, *closes], name="time"))

    at_utc_midnight = closes.hour == 0
    d1 = pd.concat([h1.iloc[:1], h1.iloc[1:][at_utc_midnight]])
    assert len(d1) == 1 + 14

    h1_sharpe = crypto_sharpe(h1)
    d1_sharpe = crypto_sharpe(d1)
    assert h1_sharpe == pytest.approx(d1_sharpe)
    assert h1_sharpe != 0.0


def test_crypto_sharpe_returns_zero_when_too_short_or_flat() -> None:
    assert crypto_sharpe(_curve([10_000.0], step=timedelta(days=1))) == 0.0
    assert crypto_sharpe(_curve([10_000.0, 10_100.0], step=timedelta(days=1))) == 0.0
    assert crypto_sharpe(_curve([10_000.0, 10_000.0, 10_000.0], step=timedelta(days=1))) == 0.0


# --- Calmar -----------------------------------------------------------------------------


def test_crypto_calmar() -> None:
    assert crypto_calmar(40.0, 20.0) == pytest.approx(2.0)
    assert crypto_calmar(-10.0, 25.0) == pytest.approx(-0.4)
    assert crypto_calmar(30.0, 0.0) is None


# --- Buy-and-hold benchmark -------------------------------------------------------------


def test_buy_and_hold_refuses_invalid_inputs() -> None:
    bars = bars_from_ohlc([(50_000.0, 51_000.0, 49_000.0, 50_500.0)], spread=10.0, freq="1D")
    empty = bars.iloc[0:0]

    with pytest.raises(ValueError, match="empty"):
        run_buy_and_hold_benchmark(empty, BTCUSDT)

    with pytest.raises(ValueError, match="start_equity"):
        run_buy_and_hold_benchmark(bars, BTCUSDT, start_equity=0.0)

    with pytest.raises(ValueError, match="start_equity"):
        run_buy_and_hold_benchmark(bars, BTCUSDT, start_equity=-100.0)

    with pytest.raises(ValueError, match="fx"):
        run_buy_and_hold_benchmark(bars, EURUSD)


def test_buy_and_hold_refuses_equity_below_min_qty() -> None:
    # BTCUSDT min_qty is 0.0001 -> at $50,000, needs > $5.
    bars = bars_from_ohlc([(50_000.0, 51_000.0, 49_000.0, 50_500.0)], spread=10.0, freq="1D")
    with pytest.raises(ValueError, match="min_qty"):
        run_buy_and_hold_benchmark(bars, BTCUSDT, start_equity=1.0)


def test_buy_and_hold_exact_accounting_and_metrics() -> None:
    # 4 daily bars: up, drawdown, recovery, final close.
    # Spread = 10.0 so ask_open = bid_open + 10.0.
    rows = [
        (50_000.0, 52_500.0, 49_500.0, 52_000.0),
        (52_000.0, 52_500.0, 46_000.0, 47_000.0),
        (47_000.0, 56_000.0, 46_500.0, 55_000.0),
        (55_000.0, 61_000.0, 54_500.0, 60_000.0),
    ]
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq="1D", spread=10.0)
    fee_rate = Decimal("0.0010")
    slippage_bps = Decimal("5")

    result = run_buy_and_hold_benchmark(
        bars,
        BTCUSDT,
        start_equity=10_000.0,
        fee_rate=fee_rate,
        slippage_bps=slippage_bps,
    )

    assert isinstance(result, CryptoBenchmarkResult)
    assert result.symbol == "BTCUSDT"
    assert result.start_equity == 10_000.0

    # Hand calculation:
    # ask_open[0] = 50_010.0
    # entry_price = 50_010 * 1.0005 = 50_035.005
    # raw_qty = 10_000 / (50_035.005 * 1.001) = 0.1996605... -> floored to 0.0001 = 0.1996
    entry_price = Decimal("50010") * (Decimal(1) + slippage_bps / Decimal(10_000))
    step = Decimal("0.0001")
    qty = (Decimal("10000") / (entry_price * (Decimal(1) + fee_rate))) // step * step
    assert qty == Decimal("0.1996")
    entry_notional = qty * entry_price
    entry_fee = entry_notional * fee_rate
    remaining_cash = Decimal("10000") - entry_notional - entry_fee

    # Exit on final bar close: bid_close[-1] = 60_000
    exit_price = Decimal("60000") * (Decimal(1) - slippage_bps / Decimal(10_000))
    exit_notional = qty * exit_price
    exit_fee = exit_notional * fee_rate
    expected_final = float(remaining_cash + exit_notional - exit_fee)
    expected_fees = float(entry_fee + exit_fee)

    assert result.final_equity == pytest.approx(expected_final)
    assert result.total_fees == pytest.approx(expected_fees)
    assert result.net_pnl == pytest.approx(expected_final - 10_000.0)
    assert result.return_pct == pytest.approx((expected_final / 10_000.0 - 1.0) * 100.0)

    # Equity series: start + 4 bar closes
    assert len(result.equity) == 5
    assert result.equity.iloc[0] == pytest.approx(10_000.0)
    assert result.equity.iloc[1] == pytest.approx(float(remaining_cash + qty * Decimal("52000")))
    assert result.equity.iloc[2] == pytest.approx(float(remaining_cash + qty * Decimal("47000")))
    assert result.equity.iloc[3] == pytest.approx(float(remaining_cash + qty * Decimal("55000")))
    assert result.equity.iloc[4] == pytest.approx(expected_final)

    # Max drawdown occurs from bar 1 close (52k) to bar 2 close (47k)
    peak = float(remaining_cash + qty * Decimal("52000"))
    trough = float(remaining_cash + qty * Decimal("47000"))
    expected_dd = (peak - trough) / peak * 100.0
    assert result.max_drawdown_pct == pytest.approx(expected_dd)
    assert result.sharpe == pytest.approx(crypto_sharpe(result.equity))
    assert result.calmar == pytest.approx(crypto_calmar(result.cagr_pct, result.max_drawdown_pct))


def test_buy_and_hold_is_deterministic() -> None:
    rows = [
        (50_000.0, 51_000.0, 49_000.0, 50_500.0),
        (50_500.0, 52_000.0, 50_000.0, 51_500.0),
        (51_500.0, 52_500.0, 51_000.0, 52_000.0),
    ]
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq="4h", spread=10.0)
    r1 = run_buy_and_hold_benchmark(bars, BTCUSDT)
    r2 = run_buy_and_hold_benchmark(bars, BTCUSDT)
    assert r1.final_equity == r2.final_equity
    assert r1.sharpe == r2.sharpe
    assert r1.total_fees == r2.total_fees
    pd.testing.assert_series_equal(r1.equity, r2.equity)


# --- Benchmark comparison ---------------------------------------------------------------


def _dummy_benchmark(
    *, return_pct: float = 20.0, sharpe: float = 1.2, max_drawdown_pct: float = 25.0
) -> CryptoBenchmarkResult:
    return CryptoBenchmarkResult(
        symbol="BTCUSDT",
        start_equity=10_000.0,
        final_equity=10_000.0 * (1 + return_pct / 100.0),
        net_pnl=10_000.0 * (return_pct / 100.0),
        return_pct=return_pct,
        cagr_pct=return_pct,
        max_drawdown_pct=max_drawdown_pct,
        sharpe=sharpe,
        calmar=crypto_calmar(return_pct, max_drawdown_pct),
        total_fees=20.0,
        equity=_curve([10_000.0, 12_000.0], step=timedelta(days=365)),
    )


def test_compare_against_benchmark_beats_when_all_criteria_met() -> None:
    bench = _dummy_benchmark(return_pct=20.0, sharpe=1.2, max_drawdown_pct=25.0)
    cmp = compare_against_benchmark(
        strategy_return_pct=25.0,
        strategy_sharpe=1.6,
        strategy_max_drawdown_pct=15.0,
        benchmark=bench,
    )
    assert isinstance(cmp, BenchmarkComparison)
    assert cmp.excess_return_pct == pytest.approx(5.0)
    assert cmp.sharpe_diff == pytest.approx(0.4)
    assert cmp.drawdown_reduction_pct == pytest.approx(10.0)
    assert cmp.beats_benchmark is True


def test_compare_against_benchmark_allows_equal_drawdown() -> None:
    bench = _dummy_benchmark(return_pct=10.0, sharpe=1.0, max_drawdown_pct=20.0)
    cmp = compare_against_benchmark(
        strategy_return_pct=12.0,
        strategy_sharpe=1.1,
        strategy_max_drawdown_pct=20.0,
        benchmark=bench,
    )
    assert cmp.drawdown_reduction_pct == pytest.approx(0.0)
    assert cmp.beats_benchmark is True


@pytest.mark.parametrize(
    ("strat_ret", "strat_sharpe", "strat_dd"),
    [
        (0.0, 2.0, 5.0),  # non-positive strategy return
        (-5.0, 2.0, 5.0),  # negative strategy return (even if better Sharpe & lower DD)
        (30.0, 1.2, 10.0),  # Sharpe not strictly greater
        (30.0, 0.8, 10.0),  # Sharpe lower
        (30.0, 2.0, 25.1),  # higher drawdown than benchmark
    ],
)
def test_compare_against_benchmark_fails_when_any_criterion_missed(
    strat_ret: float, strat_sharpe: float, strat_dd: float
) -> None:
    bench = _dummy_benchmark(return_pct=20.0, sharpe=1.2, max_drawdown_pct=25.0)
    cmp = compare_against_benchmark(
        strategy_return_pct=strat_ret,
        strategy_sharpe=strat_sharpe,
        strategy_max_drawdown_pct=strat_dd,
        benchmark=bench,
    )
    assert cmp.beats_benchmark is False


# --- QA adversarial edge cases --------------------------------------------------------------


def test_utc_midnight_roll_boundary_second_precision() -> None:
    times = [
        "2024-01-01 23:59:59",
        "2024-01-02 00:00:00",  # exact midnight belongs to 2024-01-01
        "2024-01-02 00:00:01",  # 1s past midnight belongs to 2024-01-02
    ]
    index = pd.DatetimeIndex([pd.Timestamp(t, tz="UTC") for t in times], name="time")
    equity = pd.Series([10_000.0, 10_200.0, 10_050.0], index=index)

    daily = crypto_equity_by_utc_date(equity)
    assert [d.date() for d in daily.index] == [date(2024, 1, 1), date(2024, 1, 2)]
    assert list(daily["equity"]) == [10_200.0, 10_050.0]


def test_buy_and_hold_single_bar_with_and_without_freq() -> None:
    bars_with_freq = bars_from_ohlc(
        [(50_000.0, 52_000.0, 49_000.0, 51_000.0)],
        start="2024-01-01 00:00",
        freq="1D",
        spread=10.0,
    )
    res1 = run_buy_and_hold_benchmark(bars_with_freq, BTCUSDT)
    assert len(res1.equity) == 2
    assert res1.sharpe == 0.0
    assert math.isfinite(res1.return_pct)
    assert math.isfinite(res1.cagr_pct)

    # Single bar with freq=None (e.g. loaded from Parquet or sliced)
    bars_no_freq = bars_with_freq.copy()
    bars_no_freq.index = pd.DatetimeIndex(list(bars_with_freq.index), name="time")
    assert bars_no_freq.index.freq is None
    res2 = run_buy_and_hold_benchmark(bars_no_freq, BTCUSDT)
    assert len(res2.equity) == 2
    assert res2.cagr_pct == 0.0
    assert res2.sharpe == 0.0
    assert res2.final_equity == pytest.approx(res1.final_equity)


def test_buy_and_hold_huge_drawdown_equity_collapse() -> None:
    # 99.9% crash from 50,000 down to 50 over 4 days
    rows = [
        (50_000.0, 50_500.0, 20_000.0, 25_000.0),
        (25_000.0, 26_000.0, 4_000.0, 5_000.0),
        (5_000.0, 5_500.0, 400.0, 500.0),
        (500.0, 600.0, 40.0, 50.0),
    ]
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq="1D", spread=10.0)
    res = run_buy_and_hold_benchmark(bars, BTCUSDT, start_equity=10_000.0)

    assert res.final_equity > 0.0
    assert res.return_pct < -99.0
    assert res.max_drawdown_pct > 99.0
    assert math.isfinite(res.sharpe)
    assert res.calmar is not None and res.calmar < 0.0


def test_compare_against_benchmark_negative_strategy_beating_worse_btc_is_false() -> None:
    # Bear market: BTC crashed -60% with Sharpe -2.0 and 70% drawdown.
    # Strategy lost only -5% with Sharpe -0.2 and 10% drawdown.
    # Positive excess_return, positive sharpe_diff, positive drawdown_reduction,
    # yet beats_benchmark MUST be False because strategy_return_pct <= 0.
    crash_bench = _dummy_benchmark(return_pct=-60.0, sharpe=-2.0, max_drawdown_pct=70.0)
    cmp = compare_against_benchmark(
        strategy_return_pct=-5.0,
        strategy_sharpe=-0.2,
        strategy_max_drawdown_pct=10.0,
        benchmark=crash_bench,
    )
    assert cmp.excess_return_pct == pytest.approx(55.0)
    assert cmp.sharpe_diff == pytest.approx(1.8)
    assert cmp.drawdown_reduction_pct == pytest.approx(60.0)
    assert cmp.beats_benchmark is False


@pytest.mark.parametrize(
    "kwargs",
    [
        {"start_equity": float("nan")},
        {"start_equity": float("inf")},
        {"fee_rate": Decimal("-0.001")},
        {"fee_rate": Decimal("NaN")},
        {"fee_rate": Decimal("Infinity")},
        {"slippage_bps": Decimal("-1")},
        {"slippage_bps": Decimal("NaN")},
        {"slippage_bps": Decimal("Infinity")},
        {"slippage_bps": Decimal("10000")},
        {"slippage_bps": Decimal("20000")},
    ],
)
def test_buy_and_hold_rejects_invalid_or_non_finite_cost_and_equity_params(
    kwargs: dict[str, object],
) -> None:
    bars = bars_from_ohlc([(50_000.0, 51_000.0, 49_000.0, 50_500.0)], spread=10.0, freq="1D")
    with pytest.raises(ValueError):
        run_buy_and_hold_benchmark(bars, BTCUSDT, **kwargs)  # type: ignore[arg-type]


def test_crypto_daily_returns_are_per_utc_day_and_match_the_sharpe() -> None:
    # 6-hour bars: two closes on 2024-01-01 and two on 01-02; a close at 00:00 ends the day before.
    equity = _curve([1000, 1010, 1020, 1030, 1040, 1050], step=timedelta(hours=12))
    returns = crypto_daily_returns(equity)
    day_ends = crypto_equity_by_utc_date(equity.iloc[1:])["equity"].to_numpy()
    expected = np.concatenate([[1000.0], day_ends])
    assert list(returns.to_numpy()) == pytest.approx(list(expected[1:] / expected[:-1] - 1))
    assert crypto_sharpe(equity) == pytest.approx(
        returns.mean() / returns.std(ddof=1) * math.sqrt(CRYPTO_DAYS_PER_YEAR)
    )
