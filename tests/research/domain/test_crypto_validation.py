"""Tests for pure-domain crypto walk-forward validation, Monte Carlo bands, and stress testing."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from desk.market_data.domain.funding import FundingRate
from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS, INSTRUMENTS
from desk.research.domain.crypto_backtest import (
    CryptoBacktestConfig,
    CryptoCostModel,
)
from desk.research.domain.crypto_validation import (
    DEFAULT_CRYPTO_STRESS_SCENARIOS,
    CryptoMonteCarloBand,
    CryptoStressScenario,
    CryptoStressScenarioResult,
    CryptoValidationReport,
    CryptoWalkForwardFold,
    CryptoWalkForwardResult,
    bootstrap_crypto_monte_carlo,
    run_crypto_stress_test,
    run_crypto_validation,
    run_crypto_walk_forward,
)
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.session import StrategySession
from desk.strategies.domain.spec import Strategy, StrategySpec, build_strategy, validate_spec
from desk.strategies.infrastructure.spec_file import load_spec_file
from tests.bar_fixtures import bars_from_ohlc

BTCUSDT = CRYPTO_INSTRUMENTS["BTCUSDT"]
EURUSD = INSTRUMENTS["EURUSD"]
CRYPTO_DIR = REPO_ROOT / "strategies" / "crypto"


def _fast_ma_strategy(
    *,
    fast: int = 2,
    slow: int = 4,
    direction: str = "both",
    timeframe: str = "H1",
    stop_pips: float = 100_000.0,
    time_stop_bars: int | None = None,
) -> Strategy:
    """Fast real-block strategy using BLOCKS so warmup_bars stays small (15 bars)."""
    exits: list[dict[str, object]] = [{"block": "opposite_signal", "params": {}}]
    if time_stop_bars is not None:
        exits.append({"block": "time_stop", "params": {"bars": time_stop_bars}})
    spec = StrategySpec.model_validate(
        {
            "name": "fast_crypto_ma",
            "version": 1,
            "source": "test",
            "pairs": ["BTCUSDT"],
            "timeframe": timeframe,
            "direction": direction,
            "entry": {
                "block": "ma_cross",
                "params": {"fast": fast, "slow": slow, "ma_type": "sma"},
            },
            "filters": [],
            "stop": {"block": "fixed_pips", "params": {"pips": stop_pips}},
            "exits": exits,
            "tunable": {"entry.params.slow": [slow, slow + 10]},
        }
    )
    return build_strategy(spec, BLOCKS, instruments=CRYPTO_INSTRUMENTS)


def _sine_wave_btc_bars(
    n: int,
    *,
    period: float = 20.0,
    amplitude: float = 4_000.0,
    base: float = 40_000.0,
    freq: str = "1h",
    spread: float = 5.0,
    start: str = "2024-01-01 00:00",
) -> pd.DataFrame:
    """Smooth sinusoidal waves where fast SMA crossovers capture clean swings repeatedly."""
    t = np.arange(n, dtype=np.float64)
    closes = base + amplitude * np.sin(2.0 * np.pi * t / period)
    opens = np.concatenate([[closes[0]], closes[:-1]])
    rows = [
        (float(o), float(max(o, c) + 40.0), float(min(o, c) - 40.0), float(c))
        for o, c in zip(opens, closes, strict=True)
    ]
    return bars_from_ohlc(rows, start=start, freq=freq, spread=spread)


def _whipsaw_btc_bars(
    n: int,
    *,
    freq: str = "1h",
    spread: float = 20.0,
    start: str = "2024-01-01 00:00",
) -> pd.DataFrame:
    """High-frequency 6-bar chop that whipsaws a fast SMA crossover into consistent losses."""
    t = np.arange(n, dtype=np.float64)
    # 6-bar triangle/sawtooth oscillation: crosses occur right at local peaks/troughs.
    wave = np.where((t % 6) < 3, 1.0, -1.0) * 600.0
    closes = 40_000.0 + wave
    opens = np.concatenate([[40_000.0], closes[:-1]])
    rows = [
        (float(o), float(max(o, c) + 50.0), float(min(o, c) - 50.0), float(c))
        for o, c in zip(opens, closes, strict=True)
    ]
    return bars_from_ohlc(rows, start=start, freq=freq, spread=spread)


def _eight_hour_funding(
    start: datetime, end: datetime, rate: str = "0.0002", symbol: str = "BTCUSDT"
) -> list[FundingRate]:
    out: list[FundingRate] = []
    t = start + timedelta(hours=8)
    while t <= end:
        out.append(FundingRate(symbol=symbol, funding_time=t, rate=Decimal(rate)))
        t += timedelta(hours=8)
    return out


# --- Models & defaults ----------------------------------------------------------------------


def test_default_stress_scenarios_match_spec() -> None:
    assert len(DEFAULT_CRYPTO_STRESS_SCENARIOS) == 3
    by_name = {s.name: s for s in DEFAULT_CRYPTO_STRESS_SCENARIOS}
    assert list(by_name) == ["baseline", "elevated_costs", "volatility_shock"]

    assert by_name["baseline"].fee_multiplier == Decimal("1.0")
    assert by_name["baseline"].slippage_multiplier == Decimal("1.0")
    assert by_name["baseline"].adverse_funding_multiplier == Decimal("1.0")

    assert by_name["elevated_costs"].fee_multiplier == Decimal("1.5")
    assert by_name["elevated_costs"].slippage_multiplier == Decimal("2.0")
    assert by_name["elevated_costs"].adverse_funding_multiplier == Decimal("1.5")

    assert by_name["volatility_shock"].fee_multiplier == Decimal("2.0")
    assert by_name["volatility_shock"].slippage_multiplier == Decimal("4.0")
    assert by_name["volatility_shock"].adverse_funding_multiplier == Decimal("2.0")


def test_models_validate_bounds_finiteness_and_immutability() -> None:
    with pytest.raises(ValidationError):
        CryptoStressScenario(
            name="bad_fee",
            label="Bad fee",
            fee_multiplier=Decimal("0"),
            slippage_multiplier=Decimal("1"),
            adverse_funding_multiplier=Decimal("1"),
        )
    with pytest.raises(ValidationError):
        CryptoStressScenario(
            name="bad_slip",
            label="Bad slip",
            fee_multiplier=Decimal("1"),
            slippage_multiplier=Decimal("-1"),
            adverse_funding_multiplier=Decimal("1"),
        )
    with pytest.raises(ValidationError):
        CryptoStressScenario(
            name="bad_funding",
            label="Bad funding",
            fee_multiplier=Decimal("1"),
            slippage_multiplier=Decimal("1"),
            adverse_funding_multiplier=Decimal("0.5"),
        )
    with pytest.raises(ValidationError):
        CryptoStressScenario(
            name="nan_fee",
            label="NaN fee",
            fee_multiplier=Decimal("NaN"),
            slippage_multiplier=Decimal("1"),
            adverse_funding_multiplier=Decimal("1"),
        )
    with pytest.raises(ValidationError):
        CryptoMonteCarloBand(
            iterations=10,
            trades=2,
            mean_expectancy_r=float("nan"),
            p05_expectancy_r=0.0,
            median_expectancy_r=0.0,
            p95_expectancy_r=0.0,
            median_max_drawdown_pct=0.0,
            p95_max_drawdown_pct=0.0,
            worst_max_drawdown_pct=0.0,
        )
    with pytest.raises(ValidationError):
        CryptoWalkForwardFold(
            fold_index=1,
            oos_start=datetime(2024, 1, 1, 0, 0),  # noqa: DTZ001 - intentionally naive
            oos_end=datetime(2024, 1, 2, 0, 0, tzinfo=UTC),
            oos_bars=10,
            trades=0,
            net_pnl=0.0,
            return_pct=0.0,
            sharpe=0.0,
            max_drawdown_pct=0.0,
            win_rate_pct=0.0,
            expectancy_r=0.0,
            total_fees=0.0,
            total_funding_pnl=0.0,
            benchmark_return_pct=0.0,
            beats_benchmark=False,
        )


# --- Monte Carlo bootstrap ------------------------------------------------------------------


def test_bootstrap_monte_carlo_deterministic_and_ordered() -> None:
    pnls = [120.0, -50.0, 90.0, -80.0, 150.0, -40.0, 70.0, -60.0, 110.0, -30.0]
    rs = [2.4, -1.0, 1.8, -1.6, 3.0, -0.8, 1.4, -1.2, 2.2, -0.6]

    a = bootstrap_crypto_monte_carlo(pnls, rs, 10_000.0, iterations=500, seed=42)
    b = bootstrap_crypto_monte_carlo(pnls, rs, 10_000.0, iterations=500, seed=42)
    c = bootstrap_crypto_monte_carlo(pnls, rs, 10_000.0, iterations=500, seed=99)

    assert isinstance(a, CryptoMonteCarloBand)
    assert a == b
    assert a != c
    assert a.iterations == 500
    assert a.trades == len(pnls)
    assert a.p05_expectancy_r <= a.median_expectancy_r <= a.p95_expectancy_r
    assert 0.0 <= a.median_max_drawdown_pct <= a.p95_max_drawdown_pct <= a.worst_max_drawdown_pct
    assert a.mean_expectancy_r == pytest.approx(float(np.mean(rs)), abs=0.15)


@pytest.mark.parametrize(
    ("pnls", "rs", "equity", "iterations"),
    [
        ([], [], 10_000.0, 500),
        ([100.0, -50.0], [1.0, -0.5], 0.0, 500),
        ([100.0, -50.0], [1.0, -0.5], -100.0, 500),
        ([100.0, -50.0], [1.0, -0.5], 10_000.0, 0),
        ([100.0, -50.0], [1.0, -0.5], 10_000.0, -5),
    ],
)
def test_bootstrap_monte_carlo_empty_or_non_positive_returns_zeros(
    pnls: list[float], rs: list[float], equity: float, iterations: int
) -> None:
    band = bootstrap_crypto_monte_carlo(pnls, rs, equity, iterations=iterations, seed=42)
    assert band.iterations == 0
    assert band.trades == len(pnls)
    assert band.mean_expectancy_r == 0.0
    assert band.p05_expectancy_r == 0.0
    assert band.median_expectancy_r == 0.0
    assert band.p95_expectancy_r == 0.0
    assert band.median_max_drawdown_pct == 0.0
    assert band.p95_max_drawdown_pct == 0.0
    assert band.worst_max_drawdown_pct == 0.0


def test_bootstrap_monte_carlo_rejects_mismatched_lengths_and_non_finite() -> None:
    with pytest.raises(ValueError, match="length"):
        bootstrap_crypto_monte_carlo([10.0, -5.0], [1.0], 10_000.0)

    with pytest.raises(ValueError, match="finite"):
        bootstrap_crypto_monte_carlo([10.0, float("nan")], [1.0, -0.5], 10_000.0)

    with pytest.raises(ValueError, match="finite"):
        bootstrap_crypto_monte_carlo([10.0, -5.0], [1.0, float("inf")], 10_000.0)

    with pytest.raises(ValueError, match="finite"):
        bootstrap_crypto_monte_carlo([10.0], [1.0], float("nan"))


# --- Walk-forward validation ----------------------------------------------------------------


def test_walk_forward_input_validation() -> None:
    strat = _fast_ma_strategy()
    warmup = StrategySession(strat, BTCUSDT, strat.spec.timeframe).warmup_bars
    bars = _sine_wave_btc_bars(warmup + 60)
    cfg = CryptoBacktestConfig()

    with pytest.raises(ValueError, match="n_folds"):
        run_crypto_walk_forward(strat, bars, BTCUSDT, cfg, n_folds=1)

    with pytest.raises(ValueError, match="n_folds"):
        run_crypto_walk_forward(strat, bars, BTCUSDT, cfg, n_folds=0)

    with pytest.raises(ValueError, match=r"empty|no bars"):
        run_crypto_walk_forward(strat, bars.iloc[0:0], BTCUSDT, cfg, n_folds=3)

    with pytest.raises(ValueError, match="fx"):
        run_crypto_walk_forward(strat, bars, EURUSD, cfg, n_folds=3)

    # Exactly 1 bar short of warmup + n_folds * 10
    too_short = _sine_wave_btc_bars(warmup + 3 * 10 - 1)
    with pytest.raises(ValueError, match=r"insufficient|need at least"):
        run_crypto_walk_forward(strat, too_short, BTCUSDT, cfg, n_folds=3)


def test_walk_forward_zero_lookahead_future_mutation_leaves_earlier_folds_identical() -> None:
    strat = _fast_ma_strategy(fast=2, slow=4)
    warmup = StrategySession(strat, BTCUSDT, strat.spec.timeframe).warmup_bars
    n_folds = 3
    fold_len = 40
    total_bars = warmup + n_folds * fold_len
    bars = _sine_wave_btc_bars(total_bars, period=16.0, amplitude=3_500.0)
    funding = _eight_hour_funding(
        bars.index[0].to_pydatetime(),
        bars.index[-1].to_pydatetime(),
        rate="0.0003",
    )
    cfg = CryptoBacktestConfig()

    baseline = run_crypto_walk_forward(
        strat, bars, BTCUSDT, cfg, funding_rates=funding, n_folds=n_folds, mc_iterations=100
    )
    assert isinstance(baseline, CryptoWalkForwardResult)
    assert len(baseline.folds) == 3
    assert baseline.folds[0].trades >= 1
    assert baseline.folds[1].trades >= 1

    # Wildly mutate all bars and funding rates strictly AFTER fold 1's end (index = warmup + 40).
    fold1_end_idx = warmup + fold_len
    fold1_cutoff_ts = bars.index[fold1_end_idx].to_pydatetime()
    mutated_after_f1 = bars.copy()
    for col in (
        "bid_open",
        "bid_high",
        "bid_low",
        "bid_close",
        "ask_open",
        "ask_high",
        "ask_low",
        "ask_close",
    ):
        arr = mutated_after_f1[col].to_numpy(dtype=np.float64, copy=True)
        arr[fold1_end_idx:] *= 5.0
        mutated_after_f1[col] = arr
    mutated_funding_f1 = [
        FundingRate(
            symbol=fr.symbol,
            funding_time=fr.funding_time,
            rate=Decimal("0.25") if fr.funding_time >= fold1_cutoff_ts else fr.rate,
        )
        for fr in funding
    ]

    res_mut1 = run_crypto_walk_forward(
        strat,
        mutated_after_f1,
        BTCUSDT,
        cfg,
        funding_rates=mutated_funding_f1,
        n_folds=n_folds,
        mc_iterations=100,
    )
    assert res_mut1.folds[0] == baseline.folds[0]

    # Mutating strictly AFTER fold 2's end leaves both fold 1 and fold 2 100% identical.
    fold2_end_idx = warmup + 2 * fold_len
    mutated_after_f2 = bars.copy()
    for col in (
        "bid_open",
        "bid_high",
        "bid_low",
        "bid_close",
        "ask_open",
        "ask_high",
        "ask_low",
        "ask_close",
    ):
        arr = mutated_after_f2[col].to_numpy(dtype=np.float64, copy=True)
        arr[fold2_end_idx:] *= 0.25
        mutated_after_f2[col] = arr

    res_mut2 = run_crypto_walk_forward(
        strat,
        mutated_after_f2,
        BTCUSDT,
        cfg,
        funding_rates=funding,
        n_folds=n_folds,
        mc_iterations=100,
    )
    assert res_mut2.folds[0] == baseline.folds[0]
    assert res_mut2.folds[1] == baseline.folds[1]


def test_walk_forward_excludes_warmup_trades_and_partitions_cleanly() -> None:
    strat = _fast_ma_strategy(fast=2, slow=4)
    warmup = StrategySession(strat, BTCUSDT, strat.spec.timeframe).warmup_bars
    # Strong wave during warmup [0..warmup-1], then completely flat across all OOS folds.
    t = np.arange(warmup, dtype=np.float64)
    warmup_closes = 40_000.0 + 3_000.0 * np.sin(2.0 * np.pi * t / 8.0)
    oos_len = 60
    closes = np.concatenate([warmup_closes, np.full(oos_len, warmup_closes[-1])])
    opens = np.concatenate([[closes[0]], closes[:-1]])
    rows = [
        (float(o), float(max(o, c) + 20.0), float(min(o, c) - 20.0), float(c))
        for o, c in zip(opens, closes, strict=True)
    ]
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq="1h", spread=5.0)
    cfg = CryptoBacktestConfig()

    res = run_crypto_walk_forward(strat, bars, BTCUSDT, cfg, n_folds=3, mc_iterations=50)

    assert [f.fold_index for f in res.folds] == [1, 2, 3]
    assert sum(f.oos_bars for f in res.folds) == oos_len
    for k in range(len(res.folds) - 1):
        assert res.folds[k].oos_end < res.folds[k + 1].oos_start
    # Flat OOS after warmup wave must have zero OOS trades and zero PnL (no warmup leakage).
    assert res.total_oos_trades == 0
    assert res.oos_net_pnl == 0.0
    assert all(f.trades == 0 and f.net_pnl == 0.0 for f in res.folds)
    assert res.monte_carlo.iterations == 0
    assert res.monte_carlo.trades == 0


def test_walk_forward_aggregates_match_folds() -> None:
    strat = _fast_ma_strategy(fast=2, slow=4)
    warmup = StrategySession(strat, BTCUSDT, strat.spec.timeframe).warmup_bars
    bars = _sine_wave_btc_bars(warmup + 180, period=18.0, amplitude=3_500.0)
    cfg = CryptoBacktestConfig()

    res = run_crypto_walk_forward(
        strat, bars, BTCUSDT, cfg, n_folds=3, mc_iterations=200, mc_seed=7
    )

    assert res.total_oos_trades == sum(f.trades for f in res.folds)
    assert res.total_oos_trades >= 10
    assert res.oos_net_pnl == pytest.approx(sum(f.net_pnl for f in res.folds))
    assert res.oos_return_pct == pytest.approx(res.oos_net_pnl / cfg.start_equity * 100.0)
    assert res.positive_folds == sum(1 for f in res.folds if f.net_pnl > 0.0)
    assert res.monte_carlo.trades == res.total_oos_trades
    assert res.monte_carlo.iterations == 200


# --- Red-team stress testing ----------------------------------------------------------------


def test_stress_test_cost_escalation_monotonicity() -> None:
    strat = _fast_ma_strategy(fast=2, slow=4)
    bars = _sine_wave_btc_bars(160, period=20.0, amplitude=3_500.0)
    cfg = CryptoBacktestConfig(costs=CryptoCostModel.gateio_perp())

    results = run_crypto_stress_test(strat, bars, BTCUSDT, cfg)

    assert len(results) == 3
    assert all(isinstance(r, CryptoStressScenarioResult) for r in results)
    assert [r.name for r in results] == ["baseline", "elevated_costs", "volatility_shock"]

    base, elev, shock = results
    assert base.trades >= 5
    assert base.taker_fee_bps < elev.taker_fee_bps < shock.taker_fee_bps
    assert base.slippage_bps < elev.slippage_bps < shock.slippage_bps
    assert base.total_fees < elev.total_fees < shock.total_fees
    assert base.net_pnl >= elev.net_pnl >= shock.net_pnl
    assert base.return_pct >= elev.return_pct >= shock.return_pct


def test_stress_test_adverse_funding_scales_paid_only_never_received() -> None:
    # Long-only strategy holds a single long position across multiple 8h funding timestamps.
    strat = _fast_ma_strategy(fast=2, slow=4, direction="long", stop_pips=10_000.0)
    # Rising ramp so fast SMA crosses above slow SMA once early and holds to end_of_data.
    closes = [40_000.0, 39_900.0, 39_800.0, 39_700.0, 39_600.0] + [
        40_200.0 + 30.0 * k for k in range(30)
    ]
    opens = [closes[0], *closes[:-1]]
    rows = [
        (float(o), float(max(o, c) + 20.0), float(min(o, c) - 20.0), float(c))
        for o, c in zip(opens, closes, strict=True)
    ]
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq="1h", spread=5.0)
    cfg = CryptoBacktestConfig(costs=CryptoCostModel.gateio_perp())

    scenarios = (
        CryptoStressScenario(
            name="base",
            label="1x funding",
            fee_multiplier=Decimal("1.0"),
            slippage_multiplier=Decimal("1.0"),
            adverse_funding_multiplier=Decimal("1.0"),
        ),
        CryptoStressScenario(
            name="adverse_2x",
            label="2x adverse funding",
            fee_multiplier=Decimal("1.0"),
            slippage_multiplier=Decimal("1.0"),
            adverse_funding_multiplier=Decimal("2.0"),
        ),
    )

    # 1) Positive funding rate -> long PAYS funding (funding_pnl < 0) -> 2x scales loss.
    paid_funding = _eight_hour_funding(
        bars.index[0].to_pydatetime(), bars.index[-1].to_pydatetime(), rate="0.0010"
    )
    paid_res = run_crypto_stress_test(
        strat, bars, BTCUSDT, cfg, funding_rates=paid_funding, scenarios=scenarios
    )
    base_paid, adv_paid = paid_res
    assert base_paid.trades == 1
    assert base_paid.total_funding_pnl < 0.0
    assert adv_paid.total_funding_pnl == pytest.approx(2.0 * base_paid.total_funding_pnl)
    assert adv_paid.net_pnl == pytest.approx(base_paid.net_pnl + base_paid.total_funding_pnl)
    assert adv_paid.return_pct == pytest.approx(adv_paid.net_pnl / cfg.start_equity * 100.0)
    assert adv_paid.expectancy_r < base_paid.expectancy_r

    # 2) Negative funding rate -> long RECEIVES funding (funding_pnl > 0) -> NOT inflated!
    recv_funding = _eight_hour_funding(
        bars.index[0].to_pydatetime(), bars.index[-1].to_pydatetime(), rate="-0.0010"
    )
    recv_res = run_crypto_stress_test(
        strat, bars, BTCUSDT, cfg, funding_rates=recv_funding, scenarios=scenarios
    )
    base_recv, adv_recv = recv_res
    assert base_recv.trades == 1
    assert base_recv.total_funding_pnl > 0.0
    assert adv_recv.total_funding_pnl == pytest.approx(base_recv.total_funding_pnl)
    assert adv_recv.net_pnl == pytest.approx(base_recv.net_pnl)
    assert adv_recv.return_pct == pytest.approx(base_recv.return_pct)


def test_stress_test_mixed_paid_and_received_funding_scales_paid_only() -> None:
    # Wave produces both long trades (pay positive funding) and short trades (receive positive
    # funding) over the same positive-funding series.
    strat = _fast_ma_strategy(fast=2, slow=4, direction="both", stop_pips=100_000.0)
    bars = _sine_wave_btc_bars(160, period=36.0, amplitude=3_500.0)
    funding = _eight_hour_funding(
        bars.index[0].to_pydatetime(), bars.index[-1].to_pydatetime(), rate="0.0010"
    )
    cfg = CryptoBacktestConfig(costs=CryptoCostModel.gateio_perp())
    scenarios = (
        CryptoStressScenario(
            name="base",
            label="1x funding",
            fee_multiplier=Decimal("1.0"),
            slippage_multiplier=Decimal("1.0"),
            adverse_funding_multiplier=Decimal("1.0"),
        ),
        CryptoStressScenario(
            name="adverse_2x",
            label="2x adverse funding",
            fee_multiplier=Decimal("1.0"),
            slippage_multiplier=Decimal("1.0"),
            adverse_funding_multiplier=Decimal("2.0"),
        ),
    )

    base, adv = run_crypto_stress_test(
        strat, bars, BTCUSDT, cfg, funding_rates=funding, scenarios=scenarios
    )
    assert base.trades >= 4
    # Because paid trades hurt more while received trades are not inflated, total funding strictly
    # decreases and net_pnl decreases by the exact same amount.
    assert adv.total_funding_pnl < base.total_funding_pnl
    delta_funding = adv.total_funding_pnl - base.total_funding_pnl
    assert adv.net_pnl - base.net_pnl == pytest.approx(delta_funding)


def test_stress_test_rejects_empty_bars_and_fx_instrument() -> None:
    strat = _fast_ma_strategy(fast=2, slow=4)
    bars = _sine_wave_btc_bars(40)
    cfg = CryptoBacktestConfig()

    with pytest.raises(ValueError, match="no bars"):
        run_crypto_stress_test(strat, bars.iloc[0:0], BTCUSDT, cfg)

    with pytest.raises(ValueError, match="fx"):
        run_crypto_stress_test(strat, bars, EURUSD, cfg)


def test_stress_test_caps_extreme_multipliers_and_marks_zero_trades_failed() -> None:
    strat = _fast_ma_strategy(fast=2, slow=4)
    # Flat bars -> 0 trades
    flat = bars_from_ohlc([(40_000.0, 40_010.0, 39_990.0, 40_000.0)] * 40, freq="1h", spread=5.0)
    cfg = CryptoBacktestConfig(costs=CryptoCostModel.gateio_perp())
    extreme = (
        CryptoStressScenario(
            name="extreme",
            label="Extreme",
            fee_multiplier=Decimal("1000"),
            slippage_multiplier=Decimal("1000"),
            adverse_funding_multiplier=Decimal("5"),
        ),
    )

    res = run_crypto_stress_test(strat, flat, BTCUSDT, cfg, scenarios=extreme)
    assert len(res) == 1
    assert res[0].taker_fee_bps == pytest.approx(500.0)
    assert res[0].slippage_bps == pytest.approx(500.0)
    assert res[0].trades == 0
    assert res[0].survives is False


# --- Promotion gate & end-to-end validation -------------------------------------------------


def test_validation_promotion_gate_passes_and_is_deterministic() -> None:
    strat = _fast_ma_strategy(fast=2, slow=4)
    warmup = StrategySession(strat, BTCUSDT, strat.spec.timeframe).warmup_bars
    bars = _sine_wave_btc_bars(warmup + 240, period=24.0, amplitude=4_000.0)
    cfg = CryptoBacktestConfig(costs=CryptoCostModel.gateio_perp())

    r1 = run_crypto_validation(strat, bars, BTCUSDT, cfg, n_folds=3, mc_iterations=200, mc_seed=42)
    r2 = run_crypto_validation(strat, bars, BTCUSDT, cfg, n_folds=3, mc_iterations=200, mc_seed=42)

    assert isinstance(r1, CryptoValidationReport)
    assert r1 == r2
    assert r1.promotion_gate_passed is True
    assert r1.gate_reasons == ("all walk-forward and stress gates passed",)
    assert r1.walk_forward.total_oos_trades >= 10
    assert r1.walk_forward.oos_net_pnl > 0.0
    assert r1.walk_forward.oos_expectancy_r > 0.0
    assert r1.walk_forward.positive_folds >= 2
    assert r1.walk_forward.monte_carlo.p95_max_drawdown_pct <= 15.0
    by_name = {s.name: s for s in r1.stress_scenarios}
    assert by_name["baseline"].survives is True
    assert by_name["elevated_costs"].survives is True


def test_validation_promotion_gate_fail_too_few_trades() -> None:
    strat = _fast_ma_strategy(fast=2, slow=4)
    warmup = StrategySession(strat, BTCUSDT, strat.spec.timeframe).warmup_bars
    # Very slow period -> only a couple of trades across the whole OOS span.
    bars = _sine_wave_btc_bars(warmup + 60, period=120.0, amplitude=4_000.0)
    cfg = CryptoBacktestConfig()

    report = run_crypto_validation(strat, bars, BTCUSDT, cfg, n_folds=3, mc_iterations=100)
    assert report.walk_forward.total_oos_trades < 10
    assert report.promotion_gate_passed is False
    assert any("trade" in r.lower() for r in report.gate_reasons)


def test_validation_promotion_gate_fail_negative_expectancy_and_folds() -> None:
    strat = _fast_ma_strategy(fast=2, slow=4)
    warmup = StrategySession(strat, BTCUSDT, strat.spec.timeframe).warmup_bars
    bars = _whipsaw_btc_bars(warmup + 180)
    cfg = CryptoBacktestConfig()

    report = run_crypto_validation(strat, bars, BTCUSDT, cfg, n_folds=3, mc_iterations=100)
    assert report.walk_forward.total_oos_trades >= 10
    assert report.walk_forward.oos_net_pnl <= 0.0
    assert report.walk_forward.oos_expectancy_r <= 0.0
    assert report.promotion_gate_passed is False
    joined = " | ".join(report.gate_reasons).lower()
    assert "pnl" in joined
    assert "expectancy" in joined
    assert "fold" in joined
    assert "baseline" in joined


def test_validation_promotion_gate_fail_high_mc_drawdown() -> None:
    strat = _fast_ma_strategy(fast=2, slow=4)
    warmup = StrategySession(strat, BTCUSDT, strat.spec.timeframe).warmup_bars
    # Combine clean waves (winning trades) with a whipsaw segment (losing trades) so MC p95
    # drawdown is strictly positive while OOS net PnL stays positive.
    n_wave = warmup + 180
    t_wave = np.arange(n_wave, dtype=np.float64)
    wave_closes = 40_000.0 + 3_500.0 * np.sin(2.0 * np.pi * t_wave / 24.0)
    t_chop = np.arange(60, dtype=np.float64)
    chop_closes = 40_000.0 + np.where((t_chop % 6) < 3, 1.0, -1.0) * 600.0
    closes = np.concatenate([wave_closes, chop_closes])
    opens = np.concatenate([[closes[0]], closes[:-1]])
    rows = [
        (float(o), float(max(o, c) + 60.0), float(min(o, c) - 60.0), float(c))
        for o, c in zip(opens, closes, strict=True)
    ]
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq="1h", spread=5.0)
    cfg = CryptoBacktestConfig()

    report = run_crypto_validation(
        strat,
        bars,
        BTCUSDT,
        cfg,
        n_folds=3,
        mc_iterations=200,
        mc_seed=42,
        max_allowed_drawdown_pct=0.01,
    )
    assert report.walk_forward.oos_net_pnl > 0.0
    assert report.walk_forward.monte_carlo.p95_max_drawdown_pct > 0.01
    assert report.promotion_gate_passed is False
    assert any("drawdown" in r.lower() for r in report.gate_reasons)


def test_validation_rejects_invalid_max_allowed_drawdown_pct() -> None:
    strat = _fast_ma_strategy(fast=2, slow=4)
    warmup = StrategySession(strat, BTCUSDT, strat.spec.timeframe).warmup_bars
    bars = _sine_wave_btc_bars(warmup + 60)
    cfg = CryptoBacktestConfig()

    for bad_dd in (0.0, -5.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="max_allowed_drawdown_pct"):
            run_crypto_validation(strat, bars, BTCUSDT, cfg, max_allowed_drawdown_pct=bad_dd)


def test_validation_promotion_gate_fail_stress_elevated_costs() -> None:
    strat = _fast_ma_strategy(fast=2, slow=4)
    warmup = StrategySession(strat, BTCUSDT, strat.spec.timeframe).warmup_bars
    bars = _sine_wave_btc_bars(warmup + 240, period=24.0, amplitude=4_000.0)
    cfg = CryptoBacktestConfig(costs=CryptoCostModel.gateio_perp())

    # Punitive elevated_costs scenario so baseline survives while elevated_costs fails.
    scenarios = (
        DEFAULT_CRYPTO_STRESS_SCENARIOS[0],
        CryptoStressScenario(
            name="elevated_costs",
            label="Punitive elevated costs",
            fee_multiplier=Decimal("80.0"),
            slippage_multiplier=Decimal("80.0"),
            adverse_funding_multiplier=Decimal("2.0"),
        ),
    )

    report = run_crypto_validation(
        strat, bars, BTCUSDT, cfg, n_folds=3, scenarios=scenarios, mc_iterations=100
    )
    by_name = {s.name: s for s in report.stress_scenarios}
    assert by_name["baseline"].survives is True
    assert by_name["elevated_costs"].survives is False
    assert report.promotion_gate_passed is False
    assert any("elevated_costs" in r for r in report.gate_reasons)


def test_validation_integration_with_crypto_trend_4h() -> None:
    raw = load_spec_file(CRYPTO_DIR / "crypto_trend_4h.yaml")
    spec_report = validate_spec(raw, BLOCKS, instruments=CRYPTO_INSTRUMENTS)
    assert spec_report.ok and spec_report.spec is not None
    strategy = build_strategy(spec_report.spec, BLOCKS, instruments=CRYPTO_INSTRUMENTS)

    # crypto_trend_4h warmup_bars is 753; 1500 4H bars gives ~249 OOS bars per fold.
    rng = np.random.default_rng(7)
    n = 1500
    log_ret = 0.0005 + rng.normal(0.0, 0.012, n)
    closes = 40_000.0 * np.exp(np.cumsum(log_ret))
    opens = np.concatenate([[40_000.0], closes[:-1]])
    wick_up = np.abs(rng.normal(0.0, 0.004, n)) * closes
    wick_dn = np.abs(rng.normal(0.0, 0.004, n)) * closes
    rows = [
        (float(o), float(max(o, c) + u), float(min(o, c) - d), float(c))
        for o, c, u, d in zip(opens, closes, wick_up, wick_dn, strict=True)
    ]
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq="4h", spread=5.0)
    funding = _eight_hour_funding(
        bars.index[0].to_pydatetime(),
        bars.index[-1].to_pydatetime(),
        rate="0.0001",
    )
    cfg = CryptoBacktestConfig()

    report1 = run_crypto_validation(
        strategy,
        bars,
        BTCUSDT,
        cfg,
        funding_rates=funding,
        n_folds=3,
        mc_iterations=100,
        mc_seed=42,
    )
    report2 = run_crypto_validation(
        strategy,
        bars,
        BTCUSDT,
        cfg,
        funding_rates=funding,
        n_folds=3,
        mc_iterations=100,
        mc_seed=42,
    )

    assert isinstance(report1, CryptoValidationReport)
    assert report1 == report2
    assert len(report1.walk_forward.folds) == 3
    assert len(report1.stress_scenarios) == 3
    assert len(report1.gate_reasons) >= 1
    assert report1.walk_forward.total_oos_trades >= 1


def test_validation_promotion_gate_fails_closed_when_required_stress_scenario_missing() -> None:
    strat = _fast_ma_strategy(fast=2, slow=4)
    warmup = StrategySession(strat, BTCUSDT, strat.spec.timeframe).warmup_bars
    bars = _sine_wave_btc_bars(warmup + 240, period=24.0, amplitude=4_000.0)
    cfg = CryptoBacktestConfig(costs=CryptoCostModel.gateio_perp())

    # Omitting required 'elevated_costs' must fail closed, never silently pass.
    report = run_crypto_validation(
        strat,
        bars,
        BTCUSDT,
        cfg,
        n_folds=3,
        scenarios=(DEFAULT_CRYPTO_STRESS_SCENARIOS[0],),
        mc_iterations=100,
    )
    assert report.promotion_gate_passed is False
    assert any("elevated_costs" in r and "not evaluated" in r for r in report.gate_reasons)
