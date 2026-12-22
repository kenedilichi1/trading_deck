from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from desk.assessment.application.ports import Assessor, PassThroughAssessor, RuleBasedAssessor
from desk.assessment.domain.config import (
    AssessmentConfig,
    CounterCaseConfig,
    NewsDueConfig,
    TrendAgainstConfig,
)
from desk.assessment.domain.context import AssessmentContext
from desk.assessment.domain.desk_head import assess
from desk.shared.domain.primitives import Side
from desk.strategies.domain.signal import Signal

T0 = datetime(2026, 6, 15, 14, 0, tzinfo=UTC)


def _signal(side: Side = Side.BUY) -> Signal:
    ref = Decimal("1.10000")
    stop = Decimal("1.09500") if side is Side.BUY else Decimal("1.10500")
    return Signal(
        id="sig-1",
        strategy="ema_cross",
        strategy_version=1,
        symbol="EURUSD",
        timeframe="H1",
        side=side,
        time=T0,
        reference_price=ref,
        stop_price=stop,
    )


def test_default_config_passes_through_full_size_never_above_one() -> None:
    cfg = AssessmentConfig()
    ctx = AssessmentContext(now=T0, htf_trend_direction=1)
    result = assess(_signal(), ctx, cfg)
    assert result.size_multiplier == Decimal("1")
    assert result.vetoes == ()
    assert result.bear_case == ()


def test_veto_always_forces_zero_multiplier() -> None:
    cfg = AssessmentConfig(
        counter_case=CounterCaseConfig(
            news_due=NewsDueConfig(enabled=True, veto=True, caution_minutes=60.0)
        )
    )
    ctx = AssessmentContext(now=T0, htf_trend_direction=1, minutes_to_next_news=15.0)
    result = assess(_signal(), ctx, cfg)
    assert result.size_multiplier == Decimal("0")
    assert len(result.vetoes) == 1


def test_soft_penalties_scale_full_half_and_skip() -> None:
    cfg = AssessmentConfig(
        full_threshold=0.0,
        half_threshold=-0.5,
        counter_case=CounterCaseConfig(
            trend_against=TrendAgainstConfig(enabled=True, veto=False, penalty=0.35),
        ),
    )
    # Net = 0.0 - 0.35 = -0.35 -> in [half_threshold, full_threshold) -> 0.5
    half = assess(_signal(), AssessmentContext(now=T0, htf_trend_direction=-1), cfg)
    assert half.size_multiplier == Decimal("0.5")
    assert len(half.bear_case) == 1

    # Stronger penalty: net = 0.0 - 0.7 = -0.7 < -0.5 -> skip (0)
    cfg_skip = AssessmentConfig(
        full_threshold=0.0,
        half_threshold=-0.5,
        counter_case=CounterCaseConfig(
            trend_against=TrendAgainstConfig(enabled=True, veto=False, penalty=0.7),
        ),
    )
    skip = assess(_signal(), AssessmentContext(now=T0, htf_trend_direction=-1), cfg_skip)
    assert skip.size_multiplier == Decimal("0")


def test_config_rejects_inverted_thresholds() -> None:
    with pytest.raises(ValidationError):
        AssessmentConfig(full_threshold=-0.5, half_threshold=0.1)


def test_assessor_ports() -> None:
    p: Assessor = PassThroughAssessor()
    assert p.assess(_signal(), AssessmentContext(now=T0)).size_multiplier == Decimal("1")

    r: Assessor = RuleBasedAssessor(AssessmentConfig())
    assert r.assess(_signal(), AssessmentContext(now=T0)).size_multiplier == Decimal("1")
