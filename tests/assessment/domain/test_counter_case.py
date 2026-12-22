from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from desk.assessment.domain.config import (
    CorrelatedExposureConfig,
    CounterCaseConfig,
    FundamentalsAgainstConfig,
    HistoricalBaseRateConfig,
    NewsDueConfig,
    OverextendedConfig,
    PoorLiquidityConfig,
    StrategyGoneColdConfig,
    TooCloseToLevelConfig,
    TrendAgainstConfig,
    WrongRegimeConfig,
)
from desk.assessment.domain.context import AssessmentContext
from desk.assessment.domain.counter_case import (
    COUNTER_CASE_CHECKS,
    check_correlated_exposure,
    check_fundamentals_against,
    check_historical_base_rate,
    check_news_due,
    check_overextended,
    check_poor_liquidity,
    check_strategy_gone_cold,
    check_too_close_to_level,
    check_trend_against,
    check_wrong_regime,
    evaluate_counter_cases,
)
from desk.intelligence.domain.macro import IntelligenceSnapshot
from desk.intelligence.domain.shock import ShockAssessment
from desk.shared.domain.primitives import Side
from desk.strategies.domain.signal import Signal
from desk.trading.domain.position import Position

T0 = datetime(2026, 6, 15, 14, 0, tzinfo=UTC)


def _signal(side: Side = Side.BUY, symbol: str = "EURUSD") -> Signal:
    ref = Decimal("1.10000")
    stop = Decimal("1.09500") if side is Side.BUY else Decimal("1.10500")
    return Signal(
        id="sig-1",
        strategy="ema_cross",
        strategy_version=1,
        symbol=symbol,
        timeframe="H1",
        side=side,
        time=T0,
        reference_price=ref,
        stop_price=stop,
    )


def _position(symbol: str, side: Side) -> Position:
    entry = Decimal("1.10000")
    stop = Decimal("1.09500") if side is Side.BUY else Decimal("1.10500")
    return Position(
        id=f"pos-{symbol}",
        client_id=f"cli-{symbol}",
        symbol=symbol,
        side=side,
        units=10_000,
        entry_price=entry,
        stop_price=stop,
        take_profit_price=None,
        opened_at=T0,
    )


def _snapshot(rate_score: float = 0.0, news_score: float = 0.0) -> IntelligenceSnapshot:
    return IntelligenceSnapshot(
        symbol="EURUSD",
        as_of=T0,
        base_shock=ShockAssessment(currency="EUR", level="none", evaluated_at=T0),
        quote_shock=ShockAssessment(currency="USD", level="none", evaluated_at=T0),
        base_blackout=False,
        quote_blackout=False,
        rate_diff_pct=0.0,
        rate_score=rate_score,
        calendar_score=0.0,
        news_score=news_score,
        positioning_score=0.0,
        risk_mood_score=0.0,
        headline_count=0,
    )


def test_all_ten_checks_named_and_disabled_by_default() -> None:
    assert len(COUNTER_CASE_CHECKS) == 10
    cfg = CounterCaseConfig()
    for name in COUNTER_CASE_CHECKS:
        check_cfg = getattr(cfg, name)
        assert check_cfg.enabled is False

    # Even in a worst-case context, disabled checks produce no bear_case or vetoes
    worst = AssessmentContext(
        now=datetime(2026, 6, 15, 22, 0, tzinfo=UTC),
        snapshot=_snapshot(rate_score=-1.0, news_score=-1.0),
        htf_trend_direction=-1,
        atr=0.0020,
        nearest_level_distance=0.0002,
        ma_distance=0.0080,
        adx=10.0,
        strategy_style="trend",
        minutes_to_next_news=15.0,
        open_positions=(_position("EURUSD", Side.BUY),),
        spread_multiple=3.5,
        recent_win_rate=0.1,
        recent_trade_count=20,
        recent_expectancy_r=-0.5,
        hour_base_rate_expectancy_r=-0.3,
        hour_sample_count=50,
    )
    bear, vetoes = evaluate_counter_cases(_signal(Side.BUY), worst, cfg)
    assert bear == ()
    assert vetoes == ()


def test_1_trend_against() -> None:
    cfg = TrendAgainstConfig(enabled=True, penalty=0.3, veto=False)
    ctx_down = AssessmentContext(now=T0, htf_trend_direction=-1)
    ctx_up = AssessmentContext(now=T0, htf_trend_direction=1)

    finding = check_trend_against(_signal(Side.BUY), ctx_down, cfg)
    assert finding is not None
    assert finding.check == "trend_against"
    assert finding.reason.source == "counter.trend_against"
    assert finding.reason.score == -0.3
    assert finding.is_veto is False

    assert check_trend_against(_signal(Side.BUY), ctx_up, cfg) is None
    assert check_trend_against(_signal(Side.SELL), ctx_up, cfg) is not None
    assert check_trend_against(_signal(Side.SELL), ctx_down, cfg) is None


def test_2_too_close_to_level() -> None:
    cfg = TooCloseToLevelConfig(enabled=True, min_atr_multiple=0.5, penalty=0.25)
    close = AssessmentContext(now=T0, atr=0.0020, nearest_level_distance=0.0005)
    far = AssessmentContext(now=T0, atr=0.0020, nearest_level_distance=0.0015)

    assert check_too_close_to_level(_signal(), close, cfg) is not None
    assert check_too_close_to_level(_signal(), far, cfg) is None


def test_3_overextended() -> None:
    cfg = OverextendedConfig(enabled=True, max_atr_multiple=2.5, penalty=0.25)
    above_ma = AssessmentContext(now=T0, atr=0.0010, ma_distance=0.0030)
    below_ma = AssessmentContext(now=T0, atr=0.0010, ma_distance=-0.0030)
    near_ma = AssessmentContext(now=T0, atr=0.0010, ma_distance=0.0010)

    # BUY is overextended when price is stretched far above MA (ma_distance > 0)
    assert check_overextended(_signal(Side.BUY), above_ma, cfg) is not None
    assert check_overextended(_signal(Side.BUY), below_ma, cfg) is None
    assert check_overextended(_signal(Side.BUY), near_ma, cfg) is None

    # SELL is overextended when price is stretched far below MA (ma_distance < 0)
    assert check_overextended(_signal(Side.SELL), below_ma, cfg) is not None
    assert check_overextended(_signal(Side.SELL), above_ma, cfg) is None
    assert check_overextended(_signal(Side.SELL), near_ma, cfg) is None


def test_4_wrong_regime() -> None:
    cfg = WrongRegimeConfig(enabled=True, trend_min_adx=20.0, mean_reversion_max_adx=30.0)
    choppy_trend = AssessmentContext(now=T0, strategy_style="trend", adx=14.0)
    strong_trend = AssessmentContext(now=T0, strategy_style="trend", adx=28.0)
    trending_mr = AssessmentContext(now=T0, strategy_style="mean_reversion", adx=35.0)
    ranging_mr = AssessmentContext(now=T0, strategy_style="mean_reversion", adx=18.0)

    assert check_wrong_regime(_signal(), choppy_trend, cfg) is not None
    assert check_wrong_regime(_signal(), strong_trend, cfg) is None
    assert check_wrong_regime(_signal(), trending_mr, cfg) is not None
    assert check_wrong_regime(_signal(), ranging_mr, cfg) is None


def test_5_news_due() -> None:
    cfg = NewsDueConfig(enabled=True, caution_minutes=60.0, veto=True)
    soon = AssessmentContext(now=T0, minutes_to_next_news=45.0)
    later = AssessmentContext(now=T0, minutes_to_next_news=90.0)

    finding = check_news_due(_signal(), soon, cfg)
    assert finding is not None
    assert finding.is_veto is True
    assert check_news_due(_signal(), later, cfg) is None


def test_6_fundamentals_against() -> None:
    cfg = FundamentalsAgainstConfig(enabled=True, opposing_threshold=0.4)
    bearish_macro = AssessmentContext(now=T0, snapshot=_snapshot(rate_score=-0.7, news_score=-0.5))
    bullish_macro = AssessmentContext(now=T0, snapshot=_snapshot(rate_score=0.7, news_score=0.5))

    assert check_fundamentals_against(_signal(Side.BUY), bearish_macro, cfg) is not None
    assert check_fundamentals_against(_signal(Side.BUY), bullish_macro, cfg) is None
    assert check_fundamentals_against(_signal(Side.SELL), bullish_macro, cfg) is not None
    assert check_fundamentals_against(_signal(Side.SELL), bearish_macro, cfg) is None


def test_7_correlated_exposure() -> None:
    cfg = CorrelatedExposureConfig(enabled=True, max_same_direction_currency_positions=1)
    # Long GBPUSD already carries short USD exposure; Long EURUSD also wants short USD
    same_usd = AssessmentContext(now=T0, open_positions=(_position("GBPUSD", Side.BUY),))
    opposite_usd = AssessmentContext(now=T0, open_positions=(_position("GBPUSD", Side.SELL),))

    assert check_correlated_exposure(_signal(Side.BUY, "EURUSD"), same_usd, cfg) is not None
    assert check_correlated_exposure(_signal(Side.BUY, "EURUSD"), opposite_usd, cfg) is None
    assert check_correlated_exposure(_signal(Side.SELL, "EURUSD"), opposite_usd, cfg) is not None


def test_8_poor_liquidity() -> None:
    cfg = PoorLiquidityConfig(enabled=True, max_spread_multiple=2.0, thin_hours_utc=(21, 22, 23))
    wide_spread = AssessmentContext(now=T0, spread_multiple=2.4)
    thin_hour = AssessmentContext(now=datetime(2026, 6, 15, 22, 0, tzinfo=UTC), spread_multiple=1.1)
    liquid = AssessmentContext(now=T0, spread_multiple=1.1)

    assert check_poor_liquidity(_signal(), wide_spread, cfg) is not None
    assert check_poor_liquidity(_signal(), thin_hour, cfg) is not None
    assert check_poor_liquidity(_signal(), liquid, cfg) is None

    with pytest.raises(ValidationError, match="thin_hours_utc"):
        PoorLiquidityConfig(thin_hours_utc=(24,))
    with pytest.raises(ValidationError, match="thin_hours_utc"):
        PoorLiquidityConfig(thin_hours_utc=(-1,))


def test_9_strategy_gone_cold() -> None:
    cfg = StrategyGoneColdConfig(enabled=True, min_trades=10, min_win_rate=0.35)
    cold = AssessmentContext(now=T0, recent_trade_count=15, recent_win_rate=0.25)
    too_few = AssessmentContext(now=T0, recent_trade_count=5, recent_win_rate=0.10)
    warm = AssessmentContext(now=T0, recent_trade_count=15, recent_win_rate=0.55)

    assert check_strategy_gone_cold(_signal(), cold, cfg) is not None
    assert check_strategy_gone_cold(_signal(), too_few, cfg) is None
    assert check_strategy_gone_cold(_signal(), warm, cfg) is None


def test_10_historical_base_rate() -> None:
    cfg = HistoricalBaseRateConfig(enabled=True, min_samples=20, min_expectancy_r=0.0)
    weak = AssessmentContext(now=T0, hour_sample_count=30, hour_base_rate_expectancy_r=-0.15)
    small = AssessmentContext(now=T0, hour_sample_count=10, hour_base_rate_expectancy_r=-0.5)
    strong = AssessmentContext(now=T0, hour_sample_count=30, hour_base_rate_expectancy_r=0.25)

    assert check_historical_base_rate(_signal(), weak, cfg) is not None
    assert check_historical_base_rate(_signal(), small, cfg) is None
    assert check_historical_base_rate(_signal(), strong, cfg) is None


def test_evaluate_counter_cases_splits_soft_penalties_and_hard_vetoes() -> None:
    cfg = CounterCaseConfig(
        trend_against=TrendAgainstConfig(enabled=True, veto=False, penalty=0.3),
        news_due=NewsDueConfig(enabled=True, veto=True, penalty=0.5, caution_minutes=60.0),
    )
    ctx = AssessmentContext(now=T0, htf_trend_direction=-1, minutes_to_next_news=20.0)
    bear, vetoes = evaluate_counter_cases(_signal(Side.BUY), ctx, cfg)
    assert [r.source for r in bear] == ["counter.trend_against"]
    assert [r.source for r in vetoes] == ["counter.news_due"]
