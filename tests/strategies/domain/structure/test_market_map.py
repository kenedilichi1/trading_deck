"""End-to-end MarketMap tests: golden output, strict no-look-ahead perturbation, edge cases."""

from datetime import timedelta
from decimal import Decimal

from desk.market_data.domain.bar import Bar, Timeframe
from desk.market_data.domain.bars import empty_bars
from desk.market_data.domain.funding import FundingRate
from desk.strategies.domain.structure import (
    BreakKind,
    Direction,
    MarketMapParams,
    MarketRegime,
    OpenInterestSnapshot,
    Trend,
    build_market_map,
)
from tests.strategies.domain.structure.frames import (
    START,
    UPTREND_MIDS,
    mid_bars,
    zigzag_up_mids,
)


def test_golden_market_map_on_uptrend_with_final_choch() -> None:
    df = mid_bars(UPTREND_MIDS)
    params = MarketMapParams(fractal_bars=2, swing_atr_multiple=0.0)
    mm = build_market_map(df, params=params)

    assert mm.as_of_index == len(UPTREND_MIDS) - 1
    assert mm.close == Decimal("13")
    assert mm.trend is Trend.UP
    assert mm.last_break is not None
    assert mm.last_break.kind is BreakKind.CHOCH
    assert mm.last_break.direction is Direction.DOWN
    assert mm.last_break.index == 19


def test_no_lookahead_prefix_equals_as_of_index_and_survives_future_perturbation() -> None:
    mids = zigzag_up_mids(60, start=100.0)
    vols = [100.0 + (i % 7) * 20.0 for i in range(len(mids))]
    df = mid_bars(mids, volumes=vols)

    funding = [
        FundingRate(
            symbol="BTCUSDT",
            funding_time=START + timedelta(hours=i * 8),
            rate=Decimal("0.0006") if i % 2 == 0 else Decimal("0.0001"),
        )
        for i in range(10)
    ]
    oi = [
        OpenInterestSnapshot(
            time=START + timedelta(hours=i),
            open_interest=Decimal(str(1000 + i * 15)),
        )
        for i in range(len(mids))
    ]
    params = MarketMapParams(fractal_bars=2, swing_atr_multiple=0.5, atr_period=10)

    for k in (0, 5, 15, 30, 45, 59):
        via_prefix = build_market_map(
            df.iloc[: k + 1],
            params=params,
            funding=funding,
            open_interest=oi,
            timeframe=Timeframe.H1,
        )
        via_as_of = build_market_map(
            df,
            as_of_index=k,
            params=params,
            funding=funding,
            open_interest=oi,
            timeframe=Timeframe.H1,
        )
        assert via_prefix == via_as_of

        # Perturb every bar strictly after k violently: result at k must be identical.
        if k + 1 < len(df):
            perturbed = df.copy()
            perturbed.iloc[k + 1 :, :8] = 9999.0
            perturbed.loc[perturbed.index[k + 1 :], "volume"] = 999_999.0
            via_perturbed = build_market_map(
                perturbed,
                as_of_index=k,
                params=params,
                funding=funding,
                open_interest=oi,
                timeframe=Timeframe.H1,
            )
            assert via_perturbed == via_as_of


def test_accepts_sequence_of_domain_bars() -> None:
    bars = [
        Bar(
            symbol="BTCUSDT",
            timeframe=Timeframe.H1,
            open_time=START + timedelta(hours=i),
            open=Decimal(str(m)),
            high=Decimal(str(m + 0.5)),
            low=Decimal(str(m - 0.5)),
            close=Decimal(str(m)),
            volume=100,
        )
        for i, m in enumerate(UPTREND_MIDS)
    ]
    params = MarketMapParams(fractal_bars=2, swing_atr_multiple=0.0)
    mm_bars = build_market_map(bars, params=params)
    mm_df = build_market_map(mid_bars(UPTREND_MIDS), params=params)
    assert mm_bars == mm_df


def test_empty_bars_returns_neutral_map() -> None:
    mm = build_market_map(empty_bars())
    assert mm.as_of_index == -1
    assert mm.as_of_time is None
    assert mm.close is None
    assert mm.trend is Trend.RANGE
    assert mm.swings == ()
    assert mm.breaks == ()
    assert mm.zones == ()
    assert mm.nearest_support is None
    assert mm.nearest_resistance is None
    assert mm.momentum.regime is MarketRegime.RANGE


def test_too_few_bars_flat_prices_and_zero_volume_do_not_crash() -> None:
    df = mid_bars([50.0, 50.0, 50.0], half_range=0.0, volumes=[0.0, 0.0, 0.0])
    mm = build_market_map(df)
    assert mm.trend is Trend.RANGE
    assert mm.swings == ()
    assert mm.volume.relative_volume is None
    assert mm.positioning.latest_funding_rate is None
    assert mm.momentum.regime is MarketRegime.RANGE
