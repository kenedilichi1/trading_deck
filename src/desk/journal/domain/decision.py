from typing import Literal, Self

from pydantic import model_validator

from desk.assessment.domain.assessment import Assessment
from desk.risk.domain.verdict import RiskVerdict
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime
from desk.strategies.domain.signal import Signal

Outcome = Literal["taken", "skipped_by_desk", "blocked_by_risk"]


class Decision(Record):
    """One signal's full record: signal, assessment, risk verdict, and the order if placed."""

    id: str
    time: UtcDatetime
    signal: Signal
    assessment: Assessment
    risk: RiskVerdict
    order_client_id: str | None = None

    @model_validator(mode="after")
    def _order_only_when_approved(self) -> Self:
        if (self.order_client_id is not None) != self.risk.approved:
            raise ValueError("an order is placed exactly when risk approves")
        if self.assessment.size_multiplier == 0 and self.risk.approved:
            raise ValueError("risk cannot approve a signal the desk skipped")
        return self

    @property
    def outcome(self) -> Outcome:
        if self.risk.approved:
            return "taken"
        if self.assessment.size_multiplier == 0:
            return "skipped_by_desk"
        return "blocked_by_risk"
