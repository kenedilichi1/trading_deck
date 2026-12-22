"""Ports and application services for signal assessment."""

from decimal import Decimal
from typing import Protocol

from desk.assessment.domain.assessment import Assessment
from desk.assessment.domain.config import AssessmentConfig
from desk.assessment.domain.context import AssessmentContext
from desk.assessment.domain.desk_head import assess as run_desk_head
from desk.strategies.domain.signal import Signal


class Assessor(Protocol):
    """Evaluates a strategy signal and returns an Assessment (size_multiplier in [0, 1])."""

    def assess(self, signal: Signal, ctx: AssessmentContext) -> Assessment: ...


class PassThroughAssessor:
    """No-op assessor that passes every signal through at full size (multiplier = 1)."""

    def assess(self, signal: Signal, ctx: AssessmentContext) -> Assessment:
        del signal, ctx
        return Assessment(size_multiplier=Decimal("1"))


class RuleBasedAssessor:
    """Deterministic desk-head assessor driven by an AssessmentConfig."""

    def __init__(self, config: AssessmentConfig) -> None:
        self._config = config

    def assess(self, signal: Signal, ctx: AssessmentContext) -> Assessment:
        return run_desk_head(signal, ctx, self._config)
