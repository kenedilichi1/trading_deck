"""Tests for random-entry benchmark and filter ablation study (pure domain, deterministic)."""

import numpy as np
import pandas as pd
import pytest

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS, INSTRUMENTS
from desk.research.domain.crypto_ablation import (
    AblationItem,
    AblationReport,
    RandomEntryBenchmarkResult,
    run_ablation_study,
    run_random_entry_benchmark,
)
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.spec import StrategySpec, validate_spec
from desk.strategies.infrastructure.spec_file import load_spec_file
from tests.bar_fixtures import bars_from_ohlc

CRYPTO_DIR = REPO_ROOT / "strategies" / "crypto"
BTCUSDT_SPOT = CRYPTO_INSTRUMENTS["BTCUSDT_SPOT"]


def _load_crypto_spec(name: str) -> StrategySpec:
    raw = load_spec_file(CRYPTO_DIR / f"{name}.yaml")
    report = validate_spec(raw, BLOCKS, instruments=CRYPTO_INSTRUMENTS)
    assert report.ok and report.spec is not None
    return report.spec


def _synthetic_spot_bars(
    n: int,
    *,
    freq: str = "1h",
    start_price: float = 50_000.0,
    drift: float = 0.0005,
    vol: float = 0.015,
    seed: int = 21,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rets = rng.normal(drift, vol, n)
    closes = start_price * np.exp(np.cumsum(rets))
    opens = np.concatenate([[start_price], closes[:-1]])
    wick_up = np.abs(rng.normal(0.0, vol * 0.6, n)) * closes
    wick_dn = np.abs(rng.normal(0.0, vol * 0.6, n)) * closes
    rows = [
        (float(o), float(max(o, c) + u), float(min(o, c) - d), float(c))
        for o, c, u, d in zip(opens, closes, wick_up, wick_dn, strict=True)
    ]
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq=freq, spread=5.0).copy()
    bars["volume"] = np.random.default_rng(seed + 7).lognormal(mean=5.0, sigma=0.8, size=n)
    return bars


# --- Random-entry benchmark ---------------------------------------------------------


def test_random_entry_benchmark_deterministic_and_returns_expected_fields() -> None:
    spec = _load_crypto_spec("spot_momentum_breakout_1h")
    bars = _synthetic_spot_bars(300, freq="1h", seed=21)

    r1 = run_random_entry_benchmark(bars, spec, instrument=BTCUSDT_SPOT, n_trials=10, seed=42)
    r2 = run_random_entry_benchmark(bars, spec, instrument=BTCUSDT_SPOT, n_trials=10, seed=42)
    assert isinstance(r1, RandomEntryBenchmarkResult)
    assert r1 == r2
    assert r1.trials == 10
    assert r1.random_p90_return_pct >= r1.random_median_return_pct
    assert isinstance(r1.beats_random_median, bool)
    assert isinstance(r1.beats_random_p90, bool)


def test_random_entry_benchmark_zero_trades_is_clean() -> None:
    spec = _load_crypto_spec("spot_momentum_breakout_1h")
    # Flat price and constant volume -> volume_breakout never fires (0 trades).
    rows = [(50_000.0, 50_010.0, 49_990.0, 50_000.0)] * 80
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq="1h", spread=5.0, volume=100.0)

    res = run_random_entry_benchmark(bars, spec, instrument=BTCUSDT_SPOT, n_trials=5, seed=42)
    assert res.strategy_return_pct == 0.0
    assert res.strategy_expectancy_r == 0.0
    assert res.random_median_return_pct == 0.0
    assert res.random_p90_return_pct == 0.0
    assert res.random_median_expectancy_r == 0.0
    assert res.beats_random_median is False
    assert res.beats_random_p90 is False
    assert res.trials == 5


def test_random_entry_benchmark_rejects_invalid_inputs() -> None:
    spec = _load_crypto_spec("spot_momentum_breakout_1h")
    bars = _synthetic_spot_bars(80, freq="1h", seed=3)

    with pytest.raises(ValueError, match="n_trials"):
        run_random_entry_benchmark(bars, spec, instrument=BTCUSDT_SPOT, n_trials=0)

    with pytest.raises(ValueError, match="fx"):
        run_random_entry_benchmark(bars, spec, instrument=INSTRUMENTS["EURUSD"], n_trials=5)


# --- Ablation study -----------------------------------------------------------------


def test_ablation_study_drops_each_filter_one_at_a_time() -> None:
    spec = _load_crypto_spec("spot_momentum_breakout_1h")
    bars = _synthetic_spot_bars(300, freq="1h", seed=21)

    report = run_ablation_study(bars, spec, instrument=BTCUSDT_SPOT)
    assert isinstance(report, AblationReport)
    assert report.strategy_name == spec.name
    assert report.symbol == BTCUSDT_SPOT.symbol
    assert len(report.items) == len(spec.filters)

    for idx, (item, flt) in enumerate(zip(report.items, spec.filters, strict=True)):
        assert isinstance(item, AblationItem)
        assert item.block_name == flt.block
        assert item.full_return_pct == pytest.approx(report.full_return_pct)
        assert item.delta_return_pct == pytest.approx(
            item.full_return_pct - item.without_return_pct
        )
        assert item.full_max_drawdown_pct == pytest.approx(report.full_max_drawdown_pct)
        assert item.full_trades == report.full_trades
        assert isinstance(item.helped, bool)
        assert len(item.reason) > 0
        assert idx >= 0


def test_ablation_study_subset_of_filter_indices_and_bounds_check() -> None:
    spec = _load_crypto_spec("spot_momentum_breakout_1h")
    bars = _synthetic_spot_bars(200, freq="1h", seed=21)

    report = run_ablation_study(bars, spec, instrument=BTCUSDT_SPOT, filter_indices=[0])
    assert len(report.items) == 1
    assert report.items[0].block_name == spec.filters[0].block

    with pytest.raises(ValueError, match="filter_index"):
        run_ablation_study(bars, spec, instrument=BTCUSDT_SPOT, filter_indices=[99])


def test_ablation_study_identifies_crowding_filter_blocking_crash_trade() -> None:
    spec = _load_crypto_spec("spot_momentum_breakout_1h")
    # Build bars during EU/US hours (10:00 UTC): 25 flat bars, then bar 25 breaks out
    # with high volume AND high funding (crowded longs), followed immediately by a crash!
    rows: list[tuple[float, float, float, float]] = [
        (50_000.0, 50_100.0, 49_900.0, 50_000.0) for _ in range(25)
    ]
    # Bar 25 (breakout bar): closes above 20-bar high (50_100) at 50_500
    rows.append((50_000.0, 50_600.0, 49_950.0, 50_500.0))
    # Bar 26..35: sharp crash after entry -> losing trade if crowding_filter is removed!
    for k in range(10):
        px = 50_500.0 - (k + 1) * 800.0
        rows.append((px + 400.0, px + 500.0, px - 500.0, px))

    # Shift start so bar 25 is 12:00 UTC (inside 07:00-20:00 EU/US session).
    bars = bars_from_ohlc(
        rows, start="2024-01-01 11:00", freq="1h", spread=5.0, volume=100.0
    ).copy()
    vol = bars["volume"].to_numpy(dtype=np.float64, copy=True)
    vol[25] = 300.0
    bars["volume"] = vol
    funding = np.zeros(len(bars), dtype=np.float64)
    funding[25] = 0.0020  # crowded_longs -> crowding_filter blocks this losing breakout!
    bars["funding_rate"] = funding

    report = run_ablation_study(bars, spec, instrument=BTCUSDT_SPOT, filter_indices=[1])
    assert len(report.items) == 1
    item = report.items[0]
    assert item.block_name == "crowding_filter"
    assert item.full_trades == 0
    assert item.without_trades >= 1
    assert item.delta_return_pct > 0.0
    assert item.helped is True


def test_ablation_study_hands_each_variants_full_result_to_the_caller() -> None:
    spec = _load_crypto_spec("spot_momentum_breakout_1h")
    bars = _synthetic_spot_bars(300, freq="1h", seed=21)
    seen: list[tuple[str, float, int]] = []
    report = run_ablation_study(
        bars,
        spec,
        instrument=BTCUSDT_SPOT,
        on_variant=lambda name, result: seen.append(
            (name, result.metrics.return_pct, len(result.equity))
        ),
    )
    assert [name for name, _, _ in seen] == [item.block_name for item in report.items]
    assert [ret for _, ret, _ in seen] == pytest.approx(
        [item.without_return_pct for item in report.items]
    )
    assert all(points > 1 for _, _, points in seen)
