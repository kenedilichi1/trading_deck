"""Tests for the crypto backtest engine (maker/taker fees, % slippage, 8h funding, UTC-365)."""

from collections.abc import Sequence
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
    CryptoBacktestResult,
    CryptoCostModel,
    CryptoMetrics,
    CryptoTrade,
    run_crypto_backtest,
)
from desk.research.domain.crypto_benchmark import (
    compare_against_benchmark,
    crypto_calmar,
    crypto_sharpe,
    run_buy_and_hold_benchmark,
)
from desk.risk.domain.crypto_sizing import size_crypto_position
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.domain.blocks.base import (
    EntryTrigger,
    ExitInstruction,
    ExitRule,
    Filter,
    StopRule,
    TradeState,
)
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.spec import Strategy, StrategySpec, build_strategy, validate_spec
from desk.strategies.infrastructure.spec_file import load_spec_file
from tests.bar_fixtures import bars_from_ohlc
from tests.fake_blocks import (
    DistanceStop,
    ScriptedEntry,
    ScriptedExit,
    no_change,
)

BTCUSDT = CRYPTO_INSTRUMENTS["BTCUSDT"]
BTCUSDT_SPOT = CRYPTO_INSTRUMENTS["BTCUSDT_SPOT"]
EURUSD = INSTRUMENTS["EURUSD"]
CRYPTO_DIR = REPO_ROOT / "strategies" / "crypto"


DEFAULT_STOP = DistanceStop(1_000.0)


def _make_strategy(
    entry: EntryTrigger,
    stop: StopRule = DEFAULT_STOP,
    exits: Sequence[ExitRule] = (ScriptedExit(no_change),),
    filters: Sequence[Filter] = (),
    timeframe: str = "H1",
    direction: str = "both",
    pair: str = "BTCUSDT",
) -> Strategy:
    spec = StrategySpec.model_validate(
        {
            "name": "scripted_crypto",
            "version": 1,
            "source": "test",
            "pairs": [pair],
            "timeframe": timeframe,
            "direction": direction,
            "entry": {"block": "entry"},
            "filters": [{"block": f"filter_{k}"} for k in range(len(filters))],
            "stop": {"block": "stop"},
            "exits": [{"block": f"exit_{k}"} for k in range(len(exits))],
            "tunable": {"entry.params.x": [1, 2]},
        }
    )
    return Strategy(spec=spec, entry=entry, filters=tuple(filters), stop=stop, exits=tuple(exits))


# --- Config and cost model --------------------------------------------------------------


def test_cost_model_presets() -> None:
    perp = CryptoCostModel.gateio_perp()
    assert perp.maker_fee_rate == Decimal("0.0002")
    assert perp.taker_fee_rate == Decimal("0.00055")
    assert perp.slippage_bps == Decimal("5")

    spot = CryptoCostModel.gateio_spot()
    assert spot.maker_fee_rate == Decimal("0.0020")
    assert spot.taker_fee_rate == Decimal("0.0020")
    assert spot.slippage_bps == Decimal("5")


def test_config_defaults_and_bounds() -> None:
    cfg = CryptoBacktestConfig()
    assert cfg.start_equity == 10_000.0
    assert cfg.risk_pct == 0.5
    assert cfg.account_currency == "USDT"
    assert cfg.costs == CryptoCostModel.gateio_perp()
    assert cfg.max_leverage == 1.0
    assert cfg.min_stop_pct == 0.1
    assert cfg.entry_is_maker is False

    with pytest.raises(ValidationError):
        CryptoBacktestConfig(risk_pct=1.5)
    with pytest.raises(ValidationError):
        CryptoBacktestConfig(max_leverage=3.0)


# --- Input validation -------------------------------------------------------------------


def test_rejects_empty_bars_and_fx_instrument() -> None:
    strat = _make_strategy(ScriptedEntry())
    bars = bars_from_ohlc([(50_000.0, 50_500.0, 49_500.0, 50_000.0)], spread=10.0)

    with pytest.raises(ValueError, match=r"empty|no bars"):
        run_crypto_backtest(strat, bars.iloc[0:0], BTCUSDT, CryptoBacktestConfig())

    with pytest.raises(ValueError, match="fx"):
        run_crypto_backtest(strat, bars, EURUSD, CryptoBacktestConfig())


def test_rejects_invalid_entry_multiplier() -> None:
    strat = _make_strategy(ScriptedEntry(long_at=frozenset({0})))
    bars = bars_from_ohlc(
        [
            (50_000.0, 50_500.0, 49_500.0, 50_000.0),
            (50_000.0, 50_500.0, 49_500.0, 50_000.0),
        ],
        spread=10.0,
    )
    with pytest.raises(ValueError, match="entry_multiplier"):
        run_crypto_backtest(
            strat,
            bars,
            BTCUSDT,
            CryptoBacktestConfig(),
            entry_multiplier=lambda _: Decimal("1.5"),
        )


def test_rejects_mismatched_funding_symbol_and_duplicate_timestamp() -> None:
    strat = _make_strategy(ScriptedEntry())
    bars = bars_from_ohlc(
        [(50_000.0, 50_500.0, 49_500.0, 50_000.0)] * 3,
        start="2024-01-01 00:00",
        freq="1h",
        spread=10.0,
    )
    t = datetime(2024, 1, 1, 8, 0, tzinfo=UTC)

    with pytest.raises(ValueError, match="symbol"):
        run_crypto_backtest(
            strat,
            bars,
            BTCUSDT,
            CryptoBacktestConfig(),
            funding_rates=[FundingRate(symbol="ETHUSDT", funding_time=t, rate=Decimal("0.0001"))],
        )

    with pytest.raises(ValueError, match="duplicate"):
        run_crypto_backtest(
            strat,
            bars,
            BTCUSDT,
            CryptoBacktestConfig(),
            funding_rates=[
                FundingRate(symbol="BTCUSDT", funding_time=t, rate=Decimal("0.0001")),
                FundingRate(symbol="BTCUSDT", funding_time=t, rate=Decimal("0.0002")),
            ],
        )


# --- Maker/taker fees and percentage slippage -------------------------------------------


def test_taker_entry_and_stop_out_exact_fees_and_slippage() -> None:
    # Signal BUY at bar 0 close -> enters at bar 1 open (ask_open = 50_010) with 5 bps slippage.
    # Stop is 1000 below fill. Bar 2 hits stop intrabar (bid_low = 48_000 <= stop).
    rows = [
        (50_000.0, 50_200.0, 49_800.0, 50_000.0),
        (50_000.0, 50_200.0, 49_800.0, 50_100.0),
        (50_100.0, 50_200.0, 48_000.0, 48_500.0),
    ]
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq="1h", spread=10.0)
    cfg = CryptoBacktestConfig(
        start_equity=10_000.0,
        risk_pct=0.5,
        costs=CryptoCostModel.gateio_perp(),
        entry_is_maker=False,
    )
    strat = _make_strategy(ScriptedEntry(long_at=frozenset({0})), stop=DistanceStop(1_000.0))

    res = run_crypto_backtest(strat, bars, BTCUSDT, cfg)

    assert isinstance(res, CryptoBacktestResult)
    assert len(res.trades) == 1
    trade = res.trades[0]
    assert isinstance(trade, CryptoTrade)
    assert trade.exit_reason == "stop"

    slip = 0.0005
    expected_entry = 50_010.0 * (1.0 + slip)
    expected_stop = expected_entry - 1_000.0
    expected_exit = expected_stop * (1.0 - slip)

    sizing = size_crypto_position(
        BTCUSDT,
        side=Side.BUY,
        entry=Decimal(repr(round(expected_entry, 10))),
        stop=Decimal(repr(round(expected_stop, 10))),
        equity=Money(amount=Decimal("10000"), currency="USDT"),
        risk_pct=Decimal("0.5"),
        multiplier=Decimal(1),
        max_leverage=Decimal("1.0"),
        slippage_bps=Decimal("5"),
        entry_fee_rate=Decimal("0.00055"),
        exit_fee_rate=Decimal("0.00055"),
        min_stop_pct=Decimal(0),
    )
    qty = float(sizing.qty)
    expected_entry_fee = qty * expected_entry * 0.00055
    expected_exit_fee = qty * expected_exit * 0.00055
    expected_fees = expected_entry_fee + expected_exit_fee
    expected_gross = (expected_exit - expected_entry) * qty
    expected_pnl = expected_gross - expected_fees

    assert trade.qty == sizing.qty
    assert trade.entry_price == pytest.approx(expected_entry)
    assert trade.exit_price == pytest.approx(expected_exit)
    assert trade.fees == pytest.approx(expected_fees)
    assert trade.funding_pnl == 0.0
    assert trade.pnl == pytest.approx(expected_pnl)
    assert res.metrics.total_fees == pytest.approx(expected_fees)
    assert res.metrics.net_pnl == pytest.approx(expected_pnl)
    assert res.equity.iloc[-1] == pytest.approx(10_000.0 + expected_pnl)


def test_maker_entry_and_target_fill_use_maker_fee_without_slippage() -> None:
    # Signal BUY at bar 0 -> maker entry at bar 1 ask_open (50_010, no slippage).
    # Exit rule sets target = 51_010 at bar 1 close. Bar 2 hits target (bid_high = 51_500).
    def set_target(bar: int, trade: TradeState) -> ExitInstruction:
        return ExitInstruction(target=trade.entry_price + 1_000.0)

    rows = [
        (50_000.0, 50_200.0, 49_800.0, 50_000.0),
        (50_000.0, 50_200.0, 49_800.0, 50_100.0),
        (50_100.0, 51_500.0, 50_050.0, 51_200.0),
    ]
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq="1h", spread=10.0)
    cfg = CryptoBacktestConfig(
        costs=CryptoCostModel.gateio_perp(),
        entry_is_maker=True,
    )
    strat = _make_strategy(
        ScriptedEntry(long_at=frozenset({0})),
        stop=DistanceStop(1_000.0),
        exits=(ScriptedExit(set_target),),
    )

    res = run_crypto_backtest(strat, bars, BTCUSDT, cfg)

    assert len(res.trades) == 1
    trade = res.trades[0]
    assert trade.exit_reason == "target"
    assert trade.entry_price == pytest.approx(50_010.0)
    assert trade.exit_price == pytest.approx(51_010.0)

    qty = float(trade.qty)
    expected_fees = qty * 50_010.0 * 0.0002 + qty * 51_010.0 * 0.0002
    assert trade.fees == pytest.approx(expected_fees)
    assert trade.pnl == pytest.approx(qty * 1_000.0 - expected_fees)


def test_entry_multiplier_reduces_size_and_zero_skips() -> None:
    rows = [
        (50_000.0, 50_200.0, 49_800.0, 50_000.0),
        (50_000.0, 50_200.0, 49_800.0, 50_100.0),
        (50_100.0, 50_200.0, 49_900.0, 50_100.0),
    ]
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq="1h", spread=10.0)
    strat = _make_strategy(ScriptedEntry(long_at=frozenset({0})), stop=DistanceStop(1_000.0))
    cfg = CryptoBacktestConfig()

    full = run_crypto_backtest(strat, bars, BTCUSDT, cfg)
    half = run_crypto_backtest(strat, bars, BTCUSDT, cfg, entry_multiplier=lambda _: Decimal("0.5"))
    zero = run_crypto_backtest(strat, bars, BTCUSDT, cfg, entry_multiplier=lambda _: Decimal("0"))

    assert len(full.trades) == 1 and len(half.trades) == 1
    assert half.trades[0].qty <= full.trades[0].qty / 2
    assert half.trades[0].qty > 0
    assert len(zero.trades) == 0
    assert len(zero.skipped) == 1
    assert zero.skipped[0].reason == "assessment_skip"


# --- 8-hour funding accrual -------------------------------------------------------------


def _flat_hourly_bars(hours: int, *, start: str = "2024-01-01 00:00") -> pd.DataFrame:
    rows = [(50_000.0, 50_100.0, 49_900.0, 50_000.0)] * hours
    return bars_from_ohlc(rows, start=start, freq="1h", spread=10.0)


@pytest.mark.parametrize(
    ("side", "rate_str", "expected_sign"),
    [
        (Side.BUY, "0.0005", -1),  # long pays positive funding
        (Side.SELL, "0.0005", 1),  # short receives positive funding
        (Side.BUY, "-0.0005", 1),  # long receives negative funding
        (Side.SELL, "-0.0005", -1),  # short pays negative funding
    ],
)
def test_funding_accrual_direction_and_exact_amount(
    side: Side, rate_str: str, expected_sign: int
) -> None:
    # 12 hourly bars: 00:00..11:00 (last bar closes 12:00).
    # Signal at bar 0 -> enters at bar 1 open (01:00).
    # Funding at 08:00 (bar 7 close, 07:00..08:00). Held until bar 11 end_of_data.
    bars = _flat_hourly_bars(12)
    entry = (
        ScriptedEntry(long_at=frozenset({0}))
        if side is Side.BUY
        else ScriptedEntry(short_at=frozenset({0}))
    )
    strat = _make_strategy(entry, stop=DistanceStop(5_000.0))
    cfg = CryptoBacktestConfig(costs=CryptoCostModel.gateio_perp())
    t_fund = datetime(2024, 1, 1, 8, 0, tzinfo=UTC)
    rates = [FundingRate(symbol="BTCUSDT", funding_time=t_fund, rate=Decimal(rate_str))]

    res = run_crypto_backtest(strat, bars, BTCUSDT, cfg, funding_rates=rates)
    assert len(res.trades) == 1
    trade = res.trades[0]
    assert trade.side is side

    # Mark price at bar 7 close: (bid_close + ask_close) / 2 = (50_000 + 50_010) / 2 = 50_005
    expected_funding = expected_sign * float(trade.qty) * 50_005.0 * abs(float(rate_str))
    assert trade.funding_pnl == pytest.approx(expected_funding)
    assert res.metrics.total_funding_pnl == pytest.approx(expected_funding)

    # Confirm no double-counting and exact balance/pnl consistency:
    gross = side.sign * (trade.exit_price - trade.entry_price) * float(trade.qty)
    assert trade.pnl == pytest.approx(gross - trade.fees + trade.funding_pnl)
    assert res.equity.iloc[-1] == pytest.approx(10_000.0 + trade.pnl)


def test_funding_ignored_for_crypto_spot() -> None:
    bars = _flat_hourly_bars(12)
    strat = _make_strategy(
        ScriptedEntry(long_at=frozenset({0})), stop=DistanceStop(5_000.0), pair="BTCUSDT_SPOT"
    )
    cfg = CryptoBacktestConfig(costs=CryptoCostModel.gateio_spot())
    t_fund = datetime(2024, 1, 1, 8, 0, tzinfo=UTC)
    rates = [FundingRate(symbol="BTCUSDT_SPOT", funding_time=t_fund, rate=Decimal("0.001"))]

    res = run_crypto_backtest(strat, bars, BTCUSDT_SPOT, cfg, funding_rates=rates)
    assert len(res.trades) == 1
    assert res.trades[0].funding_pnl == 0.0
    assert res.metrics.total_funding_pnl == 0.0


def test_position_opened_at_funding_time_does_not_pay_past_funding() -> None:
    # Signal at bar 7 (07:00..08:00) -> enters at bar 8 open (08:00).
    # Funding at 08:00 must NOT apply; funding at 16:00 (bar 15 close) MUST apply once.
    bars = _flat_hourly_bars(18)
    strat = _make_strategy(ScriptedEntry(long_at=frozenset({7})), stop=DistanceStop(5_000.0))
    cfg = CryptoBacktestConfig()
    rates = [
        # Deliberately unsorted to verify sorting
        FundingRate(
            symbol="BTCUSDT",
            funding_time=datetime(2024, 1, 1, 16, 0, tzinfo=UTC),
            rate=Decimal("0.0004"),
        ),
        FundingRate(
            symbol="BTCUSDT",
            funding_time=datetime(2024, 1, 1, 8, 0, tzinfo=UTC),
            rate=Decimal("0.0010"),
        ),
    ]

    res = run_crypto_backtest(strat, bars, BTCUSDT, cfg, funding_rates=rates)
    assert len(res.trades) == 1
    trade = res.trades[0]
    expected_only_16h = -float(trade.qty) * 50_005.0 * 0.0004
    assert trade.funding_pnl == pytest.approx(expected_only_16h)


# --- End-to-end integration with Strategy A & Strategy C + benchmark comparison ---------


def _synthetic_btc_bars(
    n: int, *, freq: str, drift: float, vol: float, seed: int, osc_amp: float = 0.0
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.float64)
    log_ret = drift + rng.normal(0.0, vol, n)
    prices = 40_000.0 * np.exp(np.cumsum(log_ret))
    if osc_amp > 0.0:
        prices = 40_000.0 * (1.0 + osc_amp * np.sin(2.0 * np.pi * t / 30.0)) + rng.normal(
            0.0, 40_000.0 * vol, n
        )
    opens = np.concatenate([[40_000.0], prices[:-1]])
    wick_up = np.abs(rng.normal(0.0, 0.004, n)) * prices
    wick_dn = np.abs(rng.normal(0.0, 0.004, n)) * prices
    rows = [
        (float(o), float(max(o, c) + u), float(min(o, c) - d), float(c))
        for o, c, u, d in zip(opens, prices, wick_up, wick_dn, strict=True)
    ]
    return bars_from_ohlc(rows, start="2024-01-01 00:00", freq=freq, spread=5.0)


def _eight_hour_funding(start: datetime, end: datetime, rate: str = "0.0001") -> list[FundingRate]:
    out: list[FundingRate] = []
    t = start + timedelta(hours=8)
    while t <= end:
        out.append(FundingRate(symbol="BTCUSDT", funding_time=t, rate=Decimal(rate)))
        t += timedelta(hours=8)
    return out


def test_strategy_a_crypto_trend_4h_end_to_end_with_benchmark() -> None:
    raw = load_spec_file(CRYPTO_DIR / "crypto_trend_4h.yaml")
    report = validate_spec(raw, BLOCKS, instruments=CRYPTO_INSTRUMENTS)
    assert report.ok and report.spec is not None
    strategy = build_strategy(report.spec, BLOCKS, instruments=CRYPTO_INSTRUMENTS)

    # 800 4H bars (~133 days) with trend regime shifts so MA cross fires multiple times
    bars = _synthetic_btc_bars(800, freq="4h", drift=0.0006, vol=0.012, seed=7)
    funding = _eight_hour_funding(
        bars.index[0].to_pydatetime(), bars.index[-1].to_pydatetime() + timedelta(hours=4)
    )
    cfg = CryptoBacktestConfig()

    res1 = run_crypto_backtest(strategy, bars, BTCUSDT, cfg, funding_rates=funding)
    res2 = run_crypto_backtest(strategy, bars, BTCUSDT, cfg, funding_rates=funding)

    assert isinstance(res1.metrics, CryptoMetrics)
    assert res1.metrics.trades >= 1
    assert res1.metrics.sharpe == pytest.approx(crypto_sharpe(res1.equity))
    assert res1.metrics.calmar == pytest.approx(
        crypto_calmar(res1.metrics.cagr_pct, res1.metrics.max_drawdown_pct)
    )
    assert res1.metrics.total_fees > 0
    # Deterministic
    assert res1.metrics == res2.metrics
    pd.testing.assert_series_equal(res1.equity, res2.equity)

    bench = run_buy_and_hold_benchmark(bars, BTCUSDT, start_equity=cfg.start_equity)
    cmp = compare_against_benchmark(
        strategy_return_pct=res1.metrics.return_pct,
        strategy_sharpe=res1.metrics.sharpe,
        strategy_max_drawdown_pct=res1.metrics.max_drawdown_pct,
        benchmark=bench,
    )
    assert cmp.excess_return_pct == pytest.approx(res1.metrics.return_pct - bench.return_pct)


def test_strategy_c_crypto_range_1h_end_to_end_with_benchmark() -> None:
    raw = load_spec_file(CRYPTO_DIR / "crypto_range_1h.yaml")
    report = validate_spec(raw, BLOCKS, instruments=CRYPTO_INSTRUMENTS)
    assert report.ok and report.spec is not None
    strategy = build_strategy(report.spec, BLOCKS, instruments=CRYPTO_INSTRUMENTS)

    # 1200 1H bars (~50 days) mean-reverting around 40k so ADX stays low and bands revert
    rng = np.random.default_rng(11)
    closes = 40_000.0 + rng.normal(0.0, 350.0, 1200)
    opens = np.concatenate([[40_000.0], closes[:-1]])
    wick_up = np.abs(rng.normal(0.0, 120.0, 1200))
    wick_dn = np.abs(rng.normal(0.0, 120.0, 1200))
    rows = [
        (float(o), float(max(o, c) + u), float(min(o, c) - d), float(c))
        for o, c, u, d in zip(opens, closes, wick_up, wick_dn, strict=True)
    ]
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq="1h", spread=5.0)
    funding = _eight_hour_funding(
        bars.index[0].to_pydatetime(), bars.index[-1].to_pydatetime() + timedelta(hours=1)
    )
    cfg = CryptoBacktestConfig()

    res = run_crypto_backtest(strategy, bars, BTCUSDT, cfg, funding_rates=funding)
    assert res.metrics.trades >= 1
    assert res.metrics.total_fees > 0

    bench = run_buy_and_hold_benchmark(bars, BTCUSDT, start_equity=cfg.start_equity)
    cmp = compare_against_benchmark(
        strategy_return_pct=res.metrics.return_pct,
        strategy_sharpe=res.metrics.sharpe,
        strategy_max_drawdown_pct=res.metrics.max_drawdown_pct,
        benchmark=bench,
    )
    assert cmp.drawdown_reduction_pct == pytest.approx(
        bench.max_drawdown_pct - res.metrics.max_drawdown_pct
    )


# --- QA adversarial edge cases --------------------------------------------------------------


def test_intrabar_stop_out_does_not_pay_funding_at_bar_close() -> None:
    # 10 hourly bars: 00:00..09:00.
    # Signal at bar 0 -> enters at bar 1 open (01:00) at ask_open=50_010 + slip, stop ~49_035.
    # Bar 7 (07:00..08:00) stops out intrabar (bid_low=48_000 <= stop).
    # Funding at 08:00 (bar 7 close) MUST NOT be charged to the stopped-out trade.
    rows = [(50_000.0, 50_100.0, 49_900.0, 50_000.0)] * 10
    rows[7] = (50_000.0, 50_100.0, 48_000.0, 48_500.0)
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq="1h", spread=10.0)
    strat = _make_strategy(ScriptedEntry(long_at=frozenset({0})), stop=DistanceStop(1_000.0))
    rates = [
        FundingRate(
            symbol="BTCUSDT",
            funding_time=datetime(2024, 1, 1, 8, 0, tzinfo=UTC),
            rate=Decimal("0.01"),
        )
    ]

    res = run_crypto_backtest(strat, bars, BTCUSDT, CryptoBacktestConfig(), funding_rates=rates)
    assert len(res.trades) == 1
    assert res.trades[0].exit_reason == "stop"
    assert res.trades[0].funding_pnl == 0.0
    assert res.metrics.total_funding_pnl == 0.0


def test_funding_on_last_bar_close_accrues_before_end_of_data_exit() -> None:
    # 8 hourly bars: 00:00..07:00 (last bar closes at 08:00).
    # Signal at bar 0 -> enters at bar 1 (01:00).
    # Funding at exact last-bar close (08:00) accrues before end_of_data liquidation.
    bars = _flat_hourly_bars(8)
    strat = _make_strategy(ScriptedEntry(long_at=frozenset({0})), stop=DistanceStop(5_000.0))
    rates = [
        FundingRate(
            symbol="BTCUSDT",
            funding_time=datetime(2024, 1, 1, 8, 0, tzinfo=UTC),
            rate=Decimal("0.001"),
        )
    ]

    res = run_crypto_backtest(strat, bars, BTCUSDT, CryptoBacktestConfig(), funding_rates=rates)
    assert len(res.trades) == 1
    trade = res.trades[0]
    assert trade.exit_reason == "end_of_data"
    expected_funding = -float(trade.qty) * 50_005.0 * 0.001
    assert trade.funding_pnl == pytest.approx(expected_funding)
    gross = (trade.exit_price - trade.entry_price) * float(trade.qty)
    assert trade.pnl == pytest.approx(gross - trade.fees + trade.funding_pnl)
    assert res.equity.iloc[-1] == pytest.approx(10_000.0 + trade.pnl)


def test_funding_at_bar_open_not_double_counted_across_adjacent_bars() -> None:
    # 12 hourly bars: 00:00..11:00. Enters at bar 1 (01:00).
    # Funding at 08:00 sits on the exact boundary between bar 7 close and bar 8 open.
    # It must be applied strictly ONCE.
    bars = _flat_hourly_bars(12)
    strat = _make_strategy(ScriptedEntry(long_at=frozenset({0})), stop=DistanceStop(5_000.0))
    rates = [
        FundingRate(
            symbol="BTCUSDT",
            funding_time=datetime(2024, 1, 1, 8, 0, tzinfo=UTC),
            rate=Decimal("0.002"),
        )
    ]

    res = run_crypto_backtest(strat, bars, BTCUSDT, CryptoBacktestConfig(), funding_rates=rates)
    assert len(res.trades) == 1
    trade = res.trades[0]
    expected_once = -float(trade.qty) * 50_005.0 * 0.002
    assert trade.funding_pnl == pytest.approx(expected_once)


def test_extreme_funding_rates_preserve_accounting_and_wipeout_skips_next_signal() -> None:
    # Extreme positive funding wipes out balance on a long, then a second signal fires.
    # Position notional is ~500 USDT on 10,000 equity; rate=25.0 charges 12,500 USDT -> balance < 0.
    rows = [(50_000.0, 50_100.0, 49_900.0, 50_000.0)] * 14
    rows[8] = (50_000.0, 50_100.0, 44_000.0, 44_500.0)  # stops out trade 1 at bar 8
    bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq="1h", spread=10.0)
    # Signal 1 at bar 0 (enters bar 1), stopped out bar 8; Signal 2 at bar 10 (tries bar 11).
    strat = _make_strategy(ScriptedEntry(long_at=frozenset({0, 10})), stop=DistanceStop(5_000.0))
    rates = [
        FundingRate(
            symbol="BTCUSDT",
            funding_time=datetime(2024, 1, 1, 8, 0, tzinfo=UTC),
            rate=Decimal("25.0"),
        )
    ]

    res = run_crypto_backtest(strat, bars, BTCUSDT, CryptoBacktestConfig(), funding_rates=rates)
    assert len(res.trades) == 1
    assert res.trades[0].funding_pnl < -10_000.0
    assert res.equity.iloc[-1] < 0.0
    assert res.metrics.cagr_pct == -100.0
    assert any(s.reason == "size_below_minimum" for s in res.skipped)

    # Extreme negative funding gives large positive cashflow to long
    bars_flat = _flat_hourly_bars(10)
    strat_single = _make_strategy(ScriptedEntry(long_at=frozenset({0})), stop=DistanceStop(5_000.0))
    neg_rates = [
        FundingRate(
            symbol="BTCUSDT",
            funding_time=datetime(2024, 1, 1, 8, 0, tzinfo=UTC),
            rate=Decimal("-0.50"),
        )
    ]
    res_neg = run_crypto_backtest(
        strat_single, bars_flat, BTCUSDT, CryptoBacktestConfig(), funding_rates=neg_rates
    )
    assert len(res_neg.trades) == 1
    assert res_neg.trades[0].funding_pnl > 0.0
    assert res_neg.equity.iloc[-1] == pytest.approx(10_000.0 + res_neg.trades[0].pnl)


def test_zero_trade_backtest_metrics_and_equity() -> None:
    bars = _flat_hourly_bars(24)
    strat = _make_strategy(ScriptedEntry())
    res = run_crypto_backtest(strat, bars, BTCUSDT, CryptoBacktestConfig())

    assert res.trades == ()
    assert res.skipped == ()
    assert not bool(res.in_market.any())
    assert res.metrics.trades == 0
    assert res.metrics.net_pnl == 0.0
    assert res.metrics.return_pct == 0.0
    assert res.metrics.max_drawdown_pct == 0.0
    assert res.metrics.sharpe == 0.0
    assert res.metrics.calmar is None
    assert res.metrics.profit_factor is None
    assert res.metrics.win_rate_pct == 0.0
    assert res.metrics.average_r == 0.0
    assert res.metrics.exposure_pct == 0.0
    assert res.metrics.total_fees == 0.0
    assert res.metrics.total_funding_pnl == 0.0
    assert (res.equity == 10_000.0).all()


@pytest.mark.parametrize(
    "bad_mult", [Decimal("-0.01"), Decimal("1.01"), Decimal("Infinity"), Decimal("NaN")]
)
def test_entry_multiplier_rejects_out_of_range_and_non_finite(bad_mult: Decimal) -> None:
    strat = _make_strategy(ScriptedEntry(long_at=frozenset({0})))
    bars = _flat_hourly_bars(3)
    with pytest.raises(ValueError, match="entry_multiplier"):
        run_crypto_backtest(
            strat,
            bars,
            BTCUSDT,
            CryptoBacktestConfig(),
            entry_multiplier=lambda _: bad_mult,
        )


@pytest.mark.parametrize(
    ("spec_name", "freq", "prefix", "extra"),
    [
        ("crypto_trend_4h", "4h", 600, 200),
        ("crypto_range_1h", "1h", 800, 200),
    ],
)
def test_no_lookahead_appending_future_bars_does_not_alter_earlier_trades(
    spec_name: str, freq: str, prefix: int, extra: int
) -> None:
    raw = load_spec_file(CRYPTO_DIR / f"{spec_name}.yaml")
    report = validate_spec(raw, BLOCKS, instruments=CRYPTO_INSTRUMENTS)
    assert report.ok and report.spec is not None
    strategy = build_strategy(report.spec, BLOCKS, instruments=CRYPTO_INSTRUMENTS)

    if spec_name == "crypto_trend_4h":
        full_bars = _synthetic_btc_bars(prefix + extra, freq=freq, drift=0.0006, vol=0.012, seed=7)
    else:
        rng = np.random.default_rng(11)
        closes = 40_000.0 + rng.normal(0.0, 350.0, prefix + extra)
        opens = np.concatenate([[40_000.0], closes[:-1]])
        wick_up = np.abs(rng.normal(0.0, 120.0, prefix + extra))
        wick_dn = np.abs(rng.normal(0.0, 120.0, prefix + extra))
        rows = [
            (float(o), float(max(o, c) + u), float(min(o, c) - d), float(c))
            for o, c, u, d in zip(opens, closes, wick_up, wick_dn, strict=True)
        ]
        full_bars = bars_from_ohlc(rows, start="2024-01-01 00:00", freq=freq, spread=5.0)

    # Perturb the future suffix wildly (10x jump) so any lookahead leakage alters earlier trades.
    perturbed = full_bars.copy()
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
        arr = perturbed[col].to_numpy(dtype=np.float64, copy=True)
        arr[prefix:] *= 10.0
        perturbed[col] = arr

    prefix_bars = full_bars.iloc[:prefix]
    cfg = CryptoBacktestConfig()
    res_prefix = run_crypto_backtest(strategy, prefix_bars, BTCUSDT, cfg)
    res_full = run_crypto_backtest(strategy, perturbed, BTCUSDT, cfg)

    cutoff = prefix_bars.index[-1].to_pydatetime()
    closed_in_prefix = [t for t in res_prefix.trades if t.exit_time < cutoff]
    closed_in_full = [t for t in res_full.trades if t.exit_time < cutoff]
    assert len(closed_in_prefix) >= 1
    assert closed_in_full == closed_in_prefix


@pytest.mark.parametrize(
    ("spec_name", "freq"),
    [
        ("spot_trend_continuation_4h", "4h"),
        ("spot_pullback_zone_1h", "1h"),
        ("spot_range_reversion_1h", "1h"),
        ("spot_momentum_breakout_1h", "1h"),
    ],
)
@pytest.mark.parametrize("symbol", ["BTCUSDT_SPOT", "ETHUSDT_SPOT", "SOLUSDT_SPOT"])
def test_spot_strategies_s1_to_s4_run_end_to_end_with_spot_fees(
    spec_name: str, freq: str, symbol: str
) -> None:
    raw = load_spec_file(CRYPTO_DIR / f"{spec_name}.yaml")
    report = validate_spec(raw, BLOCKS, instruments=CRYPTO_INSTRUMENTS)
    assert report.ok and report.spec is not None
    strategy = build_strategy(report.spec, BLOCKS, instruments=CRYPTO_INSTRUMENTS)
    inst = CRYPTO_INSTRUMENTS[symbol]

    base_price = {"BTCUSDT_SPOT": 50_000.0, "ETHUSDT_SPOT": 2_500.0, "SOLUSDT_SPOT": 120.0}[symbol]
    bars = _synthetic_btc_bars(320, freq=freq, drift=0.0005, vol=0.015, seed=21).copy()
    scale = base_price / 40_000.0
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
        bars[col] = bars[col] * scale
    bars["volume"] = np.random.default_rng(33).lognormal(mean=5.0, sigma=0.8, size=len(bars))

    # Passing config=None auto-selects Gate.io spot 0.20% fees for *_SPOT instruments.
    res = run_crypto_backtest(strategy, bars, inst)
    assert len(res.equity) == len(bars) + 1
    assert res.metrics.total_funding_pnl == 0.0
    assert all(t.side is Side.BUY for t in res.trades)
