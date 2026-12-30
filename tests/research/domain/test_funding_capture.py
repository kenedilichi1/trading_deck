"""Tests for Strategy B: Two-Leg Spot + Perp Funding-Rate Capture."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from desk.market_data.domain.funding import FundingRate
from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS, INSTRUMENTS
from desk.research.domain.crypto_benchmark import (
    BenchmarkComparison,
    CryptoBenchmarkResult,
    run_buy_and_hold_benchmark,
)
from desk.research.domain.funding_capture import (
    FundingCaptureConfig,
    FundingCaptureResult,
    FundingCaptureTrade,
    run_funding_capture,
)
from tests.bar_fixtures import bars_from_ohlc

BTC_PERP = CRYPTO_INSTRUMENTS["BTCUSDT"]
BTC_SPOT = CRYPTO_INSTRUMENTS["BTCUSDT_SPOT"]
ETH_PERP = CRYPTO_INSTRUMENTS["ETHUSDT"]
ETH_SPOT = CRYPTO_INSTRUMENTS["ETHUSDT_SPOT"]
EURUSD = INSTRUMENTS["EURUSD"]

T0 = datetime(2024, 1, 1, 0, 0, tzinfo=UTC)


def _flat_bars(
    n: int,
    *,
    price: float = 50_000.0,
    spread: float = 10.0,
    start: str = "2024-01-01 00:00",
    freq: str = "1h",
) -> pd.DataFrame:
    rows = [(price, price + 50.0, price - 50.0, price) for _ in range(n)]
    return bars_from_ohlc(rows, start=start, freq=freq, spread=spread)


def _funding_rate(
    offset_hours: int,
    rate: str,
    *,
    symbol: str = "BTCUSDT",
    start: datetime = T0,
) -> FundingRate:
    return FundingRate(
        symbol=symbol,
        funding_time=start + timedelta(hours=offset_hours),
        rate=Decimal(rate),
    )


# --- Config defaults and validation -----------------------------------------------------


def test_config_defaults_and_bounds() -> None:
    cfg = FundingCaptureConfig()
    assert cfg.start_equity == 10_000.0
    assert cfg.allocation_pct == 80.0
    assert cfg.entry_annualized_pct == 15.0
    assert cfg.exit_annualized_pct == 0.0
    assert cfg.entry_confirm_periods == 3
    assert cfg.exit_confirm_periods == 2
    assert cfg.min_margin_buffer_pct == 20.0
    assert cfg.spot_fee_rate == Decimal("0.0010")
    assert cfg.perp_fee_rate == Decimal("0.00055")
    assert cfg.slippage_bps == Decimal("5")

    # exit_annualized_pct must be strictly less than entry_annualized_pct
    with pytest.raises(ValidationError):
        FundingCaptureConfig(entry_annualized_pct=10.0, exit_annualized_pct=10.0)
    with pytest.raises(ValidationError):
        FundingCaptureConfig(entry_annualized_pct=10.0, exit_annualized_pct=15.0)

    # Negative exit_annualized_pct is allowed when < entry_annualized_pct
    neg_exit = FundingCaptureConfig(entry_annualized_pct=10.0, exit_annualized_pct=-5.0)
    assert neg_exit.exit_annualized_pct == -5.0

    # Other bounds
    with pytest.raises(ValidationError):
        FundingCaptureConfig(allocation_pct=0.0)
    with pytest.raises(ValidationError):
        FundingCaptureConfig(allocation_pct=101.0)
    with pytest.raises(ValidationError):
        FundingCaptureConfig(min_margin_buffer_pct=0.0)
    with pytest.raises(ValidationError):
        FundingCaptureConfig(min_margin_buffer_pct=100.0)
    with pytest.raises(ValidationError):
        FundingCaptureConfig(entry_confirm_periods=0)
    with pytest.raises(ValidationError):
        FundingCaptureConfig(exit_confirm_periods=31)


# --- Input validation (fail-closed) -----------------------------------------------------


def test_validation_rejects_empty_bars() -> None:
    bars = _flat_bars(24)
    empty = bars.iloc[0:0]

    with pytest.raises(ValueError, match="empty"):
        run_funding_capture(empty, bars, (), spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP)
    with pytest.raises(ValueError, match="empty"):
        run_funding_capture(bars, empty, (), spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP)


def test_validation_rejects_fx_and_swapped_instruments() -> None:
    bars = _flat_bars(24)

    with pytest.raises(ValueError, match="crypto_spot"):
        run_funding_capture(bars, bars, (), spot_instrument=EURUSD, perp_instrument=BTC_PERP)
    with pytest.raises(ValueError, match="crypto_perp"):
        run_funding_capture(bars, bars, (), spot_instrument=BTC_SPOT, perp_instrument=EURUSD)
    # Swapped spot and perp
    with pytest.raises(ValueError, match="crypto_spot"):
        run_funding_capture(bars, bars, (), spot_instrument=BTC_PERP, perp_instrument=BTC_SPOT)
    with pytest.raises(ValueError, match="crypto_perp"):
        run_funding_capture(bars, bars, (), spot_instrument=BTC_SPOT, perp_instrument=BTC_SPOT)


def test_validation_rejects_mismatched_base_or_quote() -> None:
    bars = _flat_bars(24)

    with pytest.raises(ValueError, match=r"base|quote|match"):
        run_funding_capture(bars, bars, (), spot_instrument=BTC_SPOT, perp_instrument=ETH_PERP)


def test_validation_rejects_duplicate_funding_time_and_wrong_symbol() -> None:
    bars = _flat_bars(24)
    dup = [_funding_rate(8, "0.0002"), _funding_rate(8, "0.0003")]
    wrong = [_funding_rate(8, "0.0002", symbol="ETHUSDT")]

    with pytest.raises(ValueError, match="duplicate"):
        run_funding_capture(bars, bars, dup, spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP)
    with pytest.raises(ValueError, match="symbol"):
        run_funding_capture(bars, bars, wrong, spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP)


def test_validation_rejects_non_overlapping_bars() -> None:
    spot = _flat_bars(10, start="2024-01-01 00:00")
    perp = _flat_bars(10, start="2024-02-01 00:00")

    with pytest.raises(ValueError, match=r"overlap|aligned|common"):
        run_funding_capture(spot, perp, (), spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP)


# --- Positive funding regime and exact accounting ---------------------------------------


def test_positive_funding_regime_entry_accrual_exit_and_exact_math() -> None:
    # 72 hourly bars (3 days): 2024-01-01 00:00 .. 2024-01-03 23:00
    # Spot starts at bid=50_000 (ask=50_010), rises linearly by +1000 over 72 bars?
    # Keep deterministic prices with a small known basis shift so basis_pnl is non-zero.
    n = 72
    spot_rows: list[tuple[float, float, float, float]] = []
    perp_rows: list[tuple[float, float, float, float]] = []
    for i in range(n):
        # Spot stays at 50_000 until bar 40, then moves to 50_200
        sp = 50_000.0 if i < 40 else 50_200.0
        # Perp stays at 50_050 until bar 40, then moves to 50_210 (basis narrows by 40)
        pp = 50_050.0 if i < 40 else 50_210.0
        spot_rows.append((sp, sp + 20.0, sp - 20.0, sp))
        perp_rows.append((pp, pp + 20.0, pp - 20.0, pp))

    spot_bars = bars_from_ohlc(spot_rows, spread=10.0, freq="1h")
    perp_bars = bars_from_ohlc(perp_rows, spread=10.0, freq="1h")

    # 8-hour funding rates:
    # Rate 0.0002 -> annualized = 0.0002 * 1095 * 100 = 21.9% (>= 15%)
    # Rate -0.0001 -> annualized = -10.95% (< 0%)
    # 00:00 (bar 0): +0.0002 -> entry streak 1
    # 08:00 (bar 7 close): +0.0002 -> entry streak 2
    # 16:00 (bar 15 close): +0.0002 -> entry streak 3 -> queues entry for bar 16 open (16:00)
    # Entered at bar 16 open (16:00 UTC on Jan 1).
    # While open:
    # 24:00 (bar 23 close): +0.0002 -> accrued (#1)
    # 32:00 (bar 31 close): +0.0002 -> accrued (#2)
    # 40:00 (bar 39 close): +0.0002 -> accrued (#3)
    # 48:00 (bar 47 close): -0.0001 -> accrued (#4, negative!), exit streak 1
    # 56:00 (bar 55 close): -0.0001 -> accrued (#5, negative!), exit streak 2 -> queues exit
    # Exits at bar 56 open (56:00 = Jan 3 08:00 UTC) with exit_reason="funding_flip".
    # 64:00 (bar 63 close): -0.0001 -> flat, not accrued.
    rates = [
        _funding_rate(0, "0.0002"),
        _funding_rate(8, "0.0002"),
        _funding_rate(16, "0.0002"),
        _funding_rate(24, "0.0002"),
        _funding_rate(32, "0.0002"),
        _funding_rate(40, "0.0002"),
        _funding_rate(48, "-0.0001"),
        _funding_rate(56, "-0.0001"),
        _funding_rate(64, "-0.0001"),
    ]
    cfg = FundingCaptureConfig(
        start_equity=10_000.0,
        allocation_pct=80.0,
        entry_annualized_pct=15.0,
        exit_annualized_pct=0.0,
        entry_confirm_periods=3,
        exit_confirm_periods=2,
        spot_fee_rate=Decimal("0.0010"),
        perp_fee_rate=Decimal("0.00055"),
        slippage_bps=Decimal("5"),
    )

    result = run_funding_capture(
        spot_bars,
        perp_bars,
        rates,
        spot_instrument=BTC_SPOT,
        perp_instrument=BTC_PERP,
        config=cfg,
    )

    assert isinstance(result, FundingCaptureResult)
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert isinstance(trade, FundingCaptureTrade)
    assert trade.entry_time == T0 + timedelta(hours=16)
    assert trade.exit_time == T0 + timedelta(hours=56)
    assert trade.exit_reason == "funding_flip"
    assert trade.funding_periods == 5

    # Exact math verification
    slip = 0.0005
    spot_entry = (50_000.0 + 10.0) * (1.0 + slip)
    perp_entry = 50_050.0 * (1.0 - slip)
    spot_exit = 50_200.0 * (1.0 - slip)
    perp_exit = (50_210.0 + 10.0) * (1.0 + slip)

    # Leg notional = 10_000 * 0.80 / 2 = 4_000
    # Coarser qty_step between BTC_SPOT (0.000001) and BTC_PERP (0.0001) is 0.0001
    # 4000 / max(spot_entry, perp_entry) = 4000 / 50035.005 = 0.07994... -> floored to 0.0799
    expected_qty = Decimal("0.0799")
    assert trade.qty == expected_qty
    assert trade.spot_entry_price == pytest.approx(spot_entry)
    assert trade.perp_entry_price == pytest.approx(perp_entry)
    assert trade.spot_exit_price == pytest.approx(spot_exit)
    assert trade.perp_exit_price == pytest.approx(perp_exit)

    qty_f = float(expected_qty)
    # Funding marks: perp mid close at bars 23, 31, 39 is 50_055.0; at bars 47, 55 is 50_215.0
    expected_funding = 3 * qty_f * 50_055.0 * 0.0002 + 2 * qty_f * 50_215.0 * (-0.0001)
    expected_basis = ((spot_exit - spot_entry) - (perp_exit - perp_entry)) * qty_f
    expected_fees = (
        qty_f * spot_entry * 0.0010
        + qty_f * perp_entry * 0.00055
        + qty_f * spot_exit * 0.0010
        + qty_f * perp_exit * 0.00055
    )
    expected_net = expected_basis + expected_funding - expected_fees

    assert trade.funding_collected == pytest.approx(expected_funding)
    assert trade.basis_pnl == pytest.approx(expected_basis)
    assert trade.total_fees == pytest.approx(expected_fees)
    assert trade.net_pnl == pytest.approx(expected_net)

    # Final equity reconciles exactly with net_pnl
    assert float(result.equity.iloc[-1]) - cfg.start_equity == pytest.approx(expected_net)
    assert result.metrics.net_pnl == pytest.approx(expected_net)
    assert result.metrics.total_fees == pytest.approx(expected_fees)
    assert result.metrics.total_funding_pnl == pytest.approx(expected_funding)
    assert result.metrics.trades == 1
    # In market on bars 16..55 inclusive (40 bars out of 72)
    assert int(result.in_market.sum()) == 40
    assert result.metrics.exposure_pct == pytest.approx(40 / 72 * 100.0)


def test_entry_streak_resets_when_interrupted_by_low_funding() -> None:
    bars = _flat_bars(48)
    # 2 high, 1 low, 2 high -> never reaches entry_confirm_periods=3
    rates = [
        _funding_rate(0, "0.0002"),
        _funding_rate(8, "0.0002"),
        _funding_rate(16, "0.00005"),  # 5.475% < 15%, resets streak
        _funding_rate(24, "0.0002"),
        _funding_rate(32, "0.0002"),
    ]
    result = run_funding_capture(
        bars,
        bars,
        rates,
        spot_instrument=BTC_SPOT,
        perp_instrument=BTC_PERP,
        config=FundingCaptureConfig(entry_confirm_periods=3),
    )
    assert len(result.trades) == 0
    assert not result.in_market.any()
    assert float(result.equity.iloc[-1]) == pytest.approx(10_000.0)


def test_end_of_data_closes_open_position_at_final_bar_close() -> None:
    bars = _flat_bars(32)
    rates = [
        _funding_rate(0, "0.0003"),
        _funding_rate(8, "0.0003"),
        _funding_rate(16, "0.0003"),
        _funding_rate(24, "0.0003"),
    ]
    cfg = FundingCaptureConfig(entry_confirm_periods=2, exit_confirm_periods=2)
    result = run_funding_capture(
        bars, bars, rates, spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP, config=cfg
    )
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.exit_reason == "end_of_data"
    assert trade.entry_time == T0 + timedelta(hours=8)
    assert trade.exit_time == T0 + timedelta(hours=32)
    assert trade.funding_periods == 2  # 16:00 and 24:00


# --- Margin-buffer safety stop ----------------------------------------------------------


def test_margin_buffer_stop_unwinds_before_liquidation_on_violent_perp_rally() -> None:
    # Enter at bar 8 open (price ~50_000). At bar 12, perp rallies violently to high=91_000
    # (+82% above entry -> remaining margin ~18% < min_margin_buffer_pct=20%).
    n = 24
    spot_rows: list[tuple[float, float, float, float]] = []
    perp_rows: list[tuple[float, float, float, float]] = []
    for i in range(n):
        if i < 12:
            spot_rows.append((50_000.0, 50_100.0, 49_900.0, 50_000.0))
            perp_rows.append((50_000.0, 50_100.0, 49_900.0, 50_000.0))
        elif i == 12:
            # Spot and perp both surge violently (+82% intraday high, closes at +81%)
            spot_rows.append((50_000.0, 91_000.0, 50_000.0, 90_500.0))
            perp_rows.append((50_000.0, 91_000.0, 50_000.0, 90_500.0))
        else:
            # Continues higher past +100% (would liquidate if not stopped!)
            spot_rows.append((90_500.0, 110_000.0, 90_000.0, 108_000.0))
            perp_rows.append((90_500.0, 110_000.0, 90_000.0, 108_000.0))

    spot_bars = bars_from_ohlc(spot_rows, spread=10.0, freq="1h")
    perp_bars = bars_from_ohlc(perp_rows, spread=10.0, freq="1h")

    # Funding stays high throughout so exit is strictly due to margin_buffer_stop
    rates = [
        _funding_rate(0, "0.0003"),
        _funding_rate(8, "0.0003"),
        _funding_rate(16, "0.0003"),
    ]
    cfg = FundingCaptureConfig(
        entry_confirm_periods=2,
        exit_confirm_periods=2,
        min_margin_buffer_pct=20.0,
    )
    result = run_funding_capture(
        spot_bars, perp_bars, rates, spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP, config=cfg
    )

    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.exit_reason == "margin_buffer_stop"
    assert trade.entry_time == T0 + timedelta(hours=8)
    assert trade.exit_time == T0 + timedelta(hours=13)  # bar 12 close
    # Delta-neutral hedge preserves almost all equity despite +82% price move
    assert float(result.equity.iloc[-1]) > 9_500.0


# --- Zero lookahead ---------------------------------------------------------------------


def test_zero_lookahead_future_bars_and_funding_do_not_change_earlier_trades() -> None:
    # Build a 64-bar prefix containing one completed trade (entry at bar 16, exit at bar 48).
    n_prefix = 64
    spot_prefix = _flat_bars(n_prefix, price=50_000.0, spread=10.0)
    perp_prefix = _flat_bars(n_prefix, price=50_020.0, spread=10.0)
    rates_prefix = [
        _funding_rate(0, "0.0003"),
        _funding_rate(8, "0.0003"),
        _funding_rate(16, "0.0003"),
        _funding_rate(24, "0.0003"),
        _funding_rate(32, "-0.0002"),
        _funding_rate(40, "-0.0002"),
        _funding_rate(48, "-0.0002"),
        _funding_rate(56, "-0.0002"),
    ]
    cfg = FundingCaptureConfig(entry_confirm_periods=3, exit_confirm_periods=2)

    base = run_funding_capture(
        spot_prefix,
        perp_prefix,
        rates_prefix,
        spot_instrument=BTC_SPOT,
        perp_instrument=BTC_PERP,
        config=cfg,
    )
    assert len(base.trades) == 1
    assert base.trades[0].exit_reason == "funding_flip"

    # Append 48 wildly perturbed future bars and extreme funding rates
    rng = np.random.default_rng(123)
    future_start = (T0 + timedelta(hours=n_prefix)).strftime("%Y-%m-%d %H:%M")
    future_spot_rows = [
        (float(p), float(p + 5000), float(max(p - 5000, 100.0)), float(p))
        for p in rng.uniform(20_000.0, 150_000.0, 48)
    ]
    future_perp_rows = [
        (float(p), float(p + 5000), float(max(p - 5000, 100.0)), float(p))
        for p in rng.uniform(20_000.0, 150_000.0, 48)
    ]
    spot_ext = pd.concat(
        [spot_prefix, bars_from_ohlc(future_spot_rows, start=future_start, spread=50.0, freq="1h")]
    )
    perp_ext = pd.concat(
        [perp_prefix, bars_from_ohlc(future_perp_rows, start=future_start, spread=50.0, freq="1h")]
    )
    rates_ext = [
        *rates_prefix,
        _funding_rate(64, "0.01"),
        _funding_rate(72, "0.01"),
        _funding_rate(80, "0.01"),
        _funding_rate(88, "-0.01"),
        _funding_rate(96, "-0.01"),
    ]

    extended = run_funding_capture(
        spot_ext,
        perp_ext,
        rates_ext,
        spot_instrument=BTC_SPOT,
        perp_instrument=BTC_PERP,
        config=cfg,
    )

    assert len(extended.trades) >= 1
    assert extended.trades[0] == base.trades[0]
    np.testing.assert_allclose(
        extended.equity.iloc[: len(base.equity)].to_numpy(),
        base.equity.to_numpy(),
        rtol=0.0,
        atol=1e-12,
    )


# --- Benchmark, UTC-365 metrics, alignment, determinism ---------------------------------


def test_benchmark_comparison_and_utc365_metrics_populated() -> None:
    # 10 days (240 hourly bars) with a steady spot uptrend and positive funding
    n = 240
    spot_rows = [
        (50_000.0 + i * 20.0, 50_050.0 + i * 20.0, 49_950.0 + i * 20.0, 50_020.0 + i * 20.0)
        for i in range(n)
    ]
    perp_rows = [
        (50_010.0 + i * 20.0, 50_060.0 + i * 20.0, 49_960.0 + i * 20.0, 50_030.0 + i * 20.0)
        for i in range(n)
    ]
    spot_bars = bars_from_ohlc(spot_rows, spread=10.0, freq="1h")
    perp_bars = bars_from_ohlc(perp_rows, spread=10.0, freq="1h")
    rates = [_funding_rate(h, "0.0004") for h in range(0, n, 8)]

    cfg = FundingCaptureConfig(entry_confirm_periods=2, exit_confirm_periods=2)
    result = run_funding_capture(
        spot_bars, perp_bars, rates, spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP, config=cfg
    )

    expected_bench = run_buy_and_hold_benchmark(
        spot_bars,
        BTC_SPOT,
        start_equity=cfg.start_equity,
        fee_rate=cfg.spot_fee_rate,
        slippage_bps=cfg.slippage_bps,
    )
    assert isinstance(result.benchmark, CryptoBenchmarkResult)
    assert isinstance(result.comparison, BenchmarkComparison)
    assert result.benchmark.symbol == BTC_SPOT.symbol
    assert result.benchmark.return_pct == pytest.approx(expected_bench.return_pct)
    assert result.benchmark.sharpe == pytest.approx(expected_bench.sharpe)
    assert result.comparison.strategy_return_pct == pytest.approx(result.metrics.return_pct)
    assert result.comparison.benchmark_return_pct == pytest.approx(result.benchmark.return_pct)
    assert result.comparison.excess_return_pct == pytest.approx(
        result.metrics.return_pct - result.benchmark.return_pct
    )
    assert result.metrics.sharpe != 0.0


def test_inner_join_alignment_and_determinism_with_unsorted_funding() -> None:
    spot = _flat_bars(48, start="2024-01-01 00:00")
    # Perp starts 4 hours later and ends 4 hours later -> 44 overlapping bars
    perp = _flat_bars(48, start="2024-01-01 04:00")
    rates = [
        _funding_rate(8, "0.0003"),
        _funding_rate(16, "0.0003"),
        _funding_rate(24, "0.0003"),
        _funding_rate(32, "0.0003"),
        _funding_rate(40, "0.0003"),
    ]
    cfg = FundingCaptureConfig(entry_confirm_periods=2, exit_confirm_periods=2)

    r1 = run_funding_capture(
        spot, perp, rates, spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP, config=cfg
    )
    r2 = run_funding_capture(
        spot,
        perp,
        list(reversed(rates)),
        spot_instrument=BTC_SPOT,
        perp_instrument=BTC_PERP,
        config=cfg,
    )

    assert len(r1.in_market) == 44
    assert r1.trades == r2.trades
    assert r1.metrics == r2.metrics
    pd.testing.assert_series_equal(r1.equity, r2.equity)


# --- Adversarial edge-case tests --------------------------------------------------------


def test_non_overlapping_indices_different_tz_and_naive_raise_value_error() -> None:
    spot = _flat_bars(5, start="2024-01-01 00:00")
    perp = _flat_bars(5, start="2024-01-10 00:00")
    perp.index = pd.DatetimeIndex(perp.index).tz_convert("America/New_York")

    with pytest.raises(ValueError, match="overlapping"):
        run_funding_capture(spot, perp, (), spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP)

    naive_spot = spot.copy()
    naive_spot.index = pd.DatetimeIndex(naive_spot.index).tz_localize(None)
    with pytest.raises(ValueError, match="timezone-aware"):
        run_funding_capture(
            naive_spot, spot, (), spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP
        )


def test_single_bar_frame_with_and_without_freq_does_not_crash() -> None:
    single = _flat_bars(1)
    rates = [_funding_rate(0, "0.0005")]
    cfg = FundingCaptureConfig(entry_confirm_periods=1, exit_confirm_periods=1)

    res_with_freq = run_funding_capture(
        single, single, rates, spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP, config=cfg
    )
    assert len(res_with_freq.trades) == 0
    assert not res_with_freq.in_market.any()
    assert float(res_with_freq.equity.iloc[-1]) == pytest.approx(cfg.start_equity)

    # Strip freq from DatetimeIndex (common after slicing/filtering)
    single_no_freq = single.copy()
    single_no_freq.index = pd.DatetimeIndex(single.index.tolist(), name="time")
    assert single_no_freq.index.freq is None
    res_no_freq = run_funding_capture(
        single_no_freq,
        single_no_freq,
        rates,
        spot_instrument=BTC_SPOT,
        perp_instrument=BTC_PERP,
        config=cfg,
    )
    assert len(res_no_freq.trades) == 0
    assert float(res_no_freq.equity.iloc[-1]) == pytest.approx(cfg.start_equity)
    assert np.isfinite(res_no_freq.metrics.sharpe)
    assert np.isfinite(res_no_freq.metrics.cagr_pct)


def test_huge_negative_funding_while_open_does_not_crash() -> None:
    bars = _flat_bars(48, price=50_000.0, spread=10.0)
    # Enter after 1 positive funding at 08:00 (fills at bar 8 open).
    # Then massive negative funding (-300% in a single 8h period!) drives equity negative.
    rates = [
        _funding_rate(8, "0.0005"),
        _funding_rate(16, "-3.0"),
        _funding_rate(24, "-0.5"),
    ]
    cfg = FundingCaptureConfig(entry_confirm_periods=1, exit_confirm_periods=2)
    result = run_funding_capture(
        bars, bars, rates, spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP, config=cfg
    )
    assert len(result.trades) == 1
    assert result.trades[0].exit_reason == "funding_flip"
    assert result.trades[0].funding_collected < 0.0
    assert float(result.equity.iloc[-1]) < 0.0
    assert result.metrics.cagr_pct == -100.0
    assert np.isfinite(result.metrics.sharpe)
    assert np.isfinite(result.metrics.max_drawdown_pct)


def test_margin_buffer_stop_triggers_before_equity_goes_negative_on_basis_blowout() -> None:
    # Spot stays flat at 50_000 while perp decouples and moons (+20%, +50%, +85%, +200%, +400%).
    # Without margin_buffer_stop, a +400% perp rally against flat spot would lose 4x perp_margin
    # (~16,000 USDT on 10,000 equity) and drive equity deeply negative.
    perp_prices = [50_000.0] * 10 + [60_000.0, 75_000.0, 92_500.0, 150_000.0, 250_000.0, 250_000.0]
    spot_rows = [(50_000.0, 50_050.0, 49_950.0, 50_000.0) for _ in perp_prices]
    perp_rows = [(p, p + 50.0, p - 50.0, p) for p in perp_prices]
    spot_bars = bars_from_ohlc(spot_rows, spread=10.0, freq="1h")
    perp_bars = bars_from_ohlc(perp_rows, spread=10.0, freq="1h")

    rates = [_funding_rate(0, "0.0004"), _funding_rate(8, "0.0004")]
    cfg = FundingCaptureConfig(
        entry_confirm_periods=2,
        exit_confirm_periods=2,
        min_margin_buffer_pct=20.0,
    )
    result = run_funding_capture(
        spot_bars, perp_bars, rates, spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP, config=cfg
    )
    assert len(result.trades) == 1
    assert result.trades[0].exit_reason == "margin_buffer_stop"
    # Triggered on bar 12 (+85% move, remaining margin ~15% < 20%), BEFORE +200%/+400% bars
    assert result.trades[0].exit_time == T0 + timedelta(hours=13)
    assert (result.equity > 0.0).all()
    assert float(result.equity.iloc[-1]) > 0.0


def test_no_double_counting_of_funding_at_bar_close_open_boundaries() -> None:
    # Multiple entry/exit cycles with funding timestamps on exact bar-close/bar-open boundaries.
    bars = _flat_bars(64, price=50_000.0, spread=10.0)
    # entry_confirm=1, exit_confirm=1:
    # 08:00 (bar 7 close): +0.0003 -> triggers entry at bar 8 open (08:00). NOT accrued on trade 1.
    # 16:00 (bar 15 close): +0.0003 -> accrued ONCE on trade 1 (#1).
    # 24:00 (bar 23 close): -0.0001 -> accrued ONCE on trade 1 (#2), triggers exit at bar 24 open.
    # 32:00 (bar 31 close): +0.0003 -> flat, NOT accrued; triggers entry at bar 32 open (32:00).
    # 40:00 (bar 39 close): +0.0003 -> accrued ONCE on trade 2 (#1).
    # 48:00 (bar 47 close): -0.0001 -> accrued ONCE on trade 2 (#2), triggers exit at bar 48 open.
    rates = [
        _funding_rate(8, "0.0003"),
        _funding_rate(16, "0.0003"),
        _funding_rate(24, "-0.0001"),
        _funding_rate(32, "0.0003"),
        _funding_rate(40, "0.0003"),
        _funding_rate(48, "-0.0001"),
    ]
    cfg = FundingCaptureConfig(
        entry_confirm_periods=1,
        exit_confirm_periods=1,
        spot_fee_rate=Decimal("0"),
        perp_fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
    )
    result = run_funding_capture(
        bars, bars, rates, spot_instrument=BTC_SPOT, perp_instrument=BTC_PERP, config=cfg
    )
    assert len(result.trades) == 2

    t1, t2 = result.trades
    assert t1.entry_time == T0 + timedelta(hours=8)
    assert t1.exit_time == T0 + timedelta(hours=24)
    assert t1.funding_periods == 2
    assert t2.entry_time == T0 + timedelta(hours=32)
    assert t2.exit_time == T0 + timedelta(hours=48)
    assert t2.funding_periods == 2

    # Exact funding per trade:
    # 1x (+0.0003) + 1x (-0.0001) = net +0.0002 * qty * perp_mid_close (50_005)
    for trade in result.trades:
        expected = float(trade.qty) * 50_005.0 * (0.0003 - 0.0001)
        assert trade.funding_collected == pytest.approx(expected)
