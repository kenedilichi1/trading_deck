from decimal import Decimal

import pytest
from pydantic import ValidationError

from desk.assessment.domain.assessment import Assessment, Reason
from desk.journal.domain.decision import Decision
from desk.risk.domain.verdict import RiskVerdict
from tests.factories import T0, decision, signal

VETO = Reason(source="counter.news_due", score=-1, text="NFP in 10 minutes")


def test_risk_verdict_units_match_approval() -> None:
    with pytest.raises(ValidationError):
        RiskVerdict(approved=True, units=0)
    with pytest.raises(ValidationError):
        RiskVerdict(approved=False, units=1000)


def test_outcomes() -> None:
    assert decision(approved=True).outcome == "taken"
    assert decision(approved=False).outcome == "blocked_by_risk"
    skipped = Decision(
        id="d",
        time=T0,
        signal=signal(),
        assessment=Assessment(size_multiplier=Decimal(0), vetoes=(VETO,)),
        risk=RiskVerdict(approved=False, units=0, reasons=("desk skipped",)),
    )
    assert skipped.outcome == "skipped_by_desk"


def test_risk_cannot_approve_what_the_desk_skipped() -> None:
    with pytest.raises(ValidationError):
        Decision(
            id="d",
            time=T0,
            signal=signal(),
            assessment=Assessment(size_multiplier=Decimal(0), vetoes=(VETO,)),
            risk=RiskVerdict(approved=True, units=1000),
            order_client_id="o1",
        )


def test_order_id_present_exactly_when_approved() -> None:
    approved = decision(approved=True)
    with pytest.raises(ValidationError):
        Decision.model_validate(approved.model_dump() | {"order_client_id": None})
    rejected = decision(approved=False)
    with pytest.raises(ValidationError):
        Decision.model_validate(rejected.model_dump() | {"order_client_id": "o1"})
