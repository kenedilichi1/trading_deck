"""Rule-based desk head: combines bull case, bear case, and vetoes into an Assessment.

Invariant: the desk head can only reduce (`size_multiplier` in [0, 1]).
"""

from decimal import Decimal

from desk.assessment.domain.assessment import Assessment
from desk.assessment.domain.config import AssessmentConfig
from desk.assessment.domain.confluence import score_confluence
from desk.assessment.domain.context import AssessmentContext
from desk.assessment.domain.counter_case import evaluate_counter_cases
from desk.strategies.domain.signal import Signal


def assess(
    signal: Signal,
    ctx: AssessmentContext,
    config: AssessmentConfig,
) -> Assessment:
    """Produce a deterministic Assessment with size_multiplier in {0, 0.5, 1}."""
    bull_score, bull_case = score_confluence(signal, ctx, config.confluence)
    bear_case, vetoes = evaluate_counter_cases(signal, ctx, config.counter_case)

    if vetoes:
        size_multiplier = Decimal("0")
    else:
        bear_penalty = sum(abs(reason.score) for reason in bear_case)
        net_score = bull_score - bear_penalty
        if net_score >= config.full_threshold:
            size_multiplier = Decimal("1")
        elif net_score >= config.half_threshold:
            size_multiplier = Decimal("0.5")
        else:
            size_multiplier = Decimal("0")

    return Assessment(
        size_multiplier=size_multiplier,
        bull_case=bull_case,
        bear_case=bear_case,
        vetoes=vetoes,
    )
