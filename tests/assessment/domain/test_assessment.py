from decimal import Decimal

import pytest
from pydantic import ValidationError

from desk.assessment.domain.assessment import Assessment, Reason

VETO = Reason(source="counter.news_due", score=-1, text="NFP in 10 minutes")


@pytest.mark.parametrize("multiplier", ["1.5", "-0.1", "NaN"])
def test_desk_cannot_enlarge_a_trade(multiplier: str) -> None:
    with pytest.raises(ValidationError):
        Assessment(size_multiplier=Decimal(multiplier))


def test_size_multiplier_is_exact() -> None:
    assessment = Assessment.model_validate({"size_multiplier": "0.5"})
    assert assessment.size_multiplier == Decimal("0.5")
    assert isinstance(assessment.size_multiplier, Decimal)


def test_veto_forces_skip() -> None:
    with pytest.raises(ValidationError):
        Assessment(size_multiplier=Decimal("0.5"), vetoes=(VETO,))
    assert Assessment(size_multiplier=Decimal(0), vetoes=(VETO,)).vetoes == (VETO,)


@pytest.mark.parametrize("score", [float("nan"), float("inf")])
def test_reason_score_must_be_finite(score: float) -> None:
    with pytest.raises(ValidationError):
        Reason(source="confluence.trend", score=score, text="warm-up")
