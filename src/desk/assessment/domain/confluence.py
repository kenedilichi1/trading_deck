"""Pure bull-case confluence scorer: weighted directional agreement in [0.0, 1.0]."""

from desk.assessment.domain.assessment import Reason
from desk.assessment.domain.config import ConfluenceWeights
from desk.assessment.domain.context import AssessmentContext
from desk.intelligence.domain.macro import IntelligenceSnapshot
from desk.strategies.domain.signal import Signal


def _aligned_reason(
    *,
    source: str,
    weight: float,
    total_weight: float,
    raw_score: float,
    sign: float,
    text: str,
) -> Reason | None:
    if weight <= 0.0:
        return None
    aligned = sign * raw_score
    if aligned <= 0.0:
        return None
    contrib = (weight / total_weight) * min(1.0, aligned)
    return Reason(source=source, score=round(contrib, 6), text=text)


def _snapshot_reasons(
    signal: Signal,
    snap: IntelligenceSnapshot,
    weights: ConfluenceWeights,
    total_weight: float,
    sign: float,
) -> list[Reason]:
    side_label = signal.side.value
    diff_str = f"{snap.rate_diff_pct:+.2f}%" if snap.rate_diff_pct is not None else "n/a"
    candidates = (
        _aligned_reason(
            source="confluence.rate_diff",
            weight=weights.rate_diff,
            total_weight=total_weight,
            raw_score=snap.rate_score,
            sign=sign,
            text=(
                f"Rate differential ({diff_str}, score {snap.rate_score:+.2f}) "
                f"supports {side_label} {signal.symbol}"
            ),
        ),
        _aligned_reason(
            source="confluence.news_bias",
            weight=weights.news_bias,
            total_weight=total_weight,
            raw_score=snap.news_score,
            sign=sign,
            text=(
                f"News tone bias ({snap.news_score:+.2f}, {snap.headline_count} headlines) "
                f"supports {side_label} {signal.symbol}"
            ),
        ),
        _aligned_reason(
            source="confluence.calendar",
            weight=weights.calendar,
            total_weight=total_weight,
            raw_score=snap.calendar_score,
            sign=sign,
            text=(
                f"Calendar surprise ({snap.calendar_score:+.2f}) "
                f"supports {side_label} {signal.symbol}"
            ),
        ),
        _aligned_reason(
            source="confluence.positioning",
            weight=weights.positioning,
            total_weight=total_weight,
            raw_score=snap.positioning_score,
            sign=sign,
            text=(
                f"CFTC positioning ({snap.positioning_score:+.2f}) "
                f"supports {side_label} {signal.symbol}"
            ),
        ),
    )
    return [r for r in candidates if r is not None]


def _htf_trend_reason(
    signal: Signal,
    htf_trend_direction: int | None,
    weight: float,
    total_weight: float,
    sign: float,
) -> Reason | None:
    if htf_trend_direction is None:
        return None
    trend_word = "up" if htf_trend_direction > 0 else "down"
    return _aligned_reason(
        source="confluence.htf_trend",
        weight=weight,
        total_weight=total_weight,
        raw_score=float(htf_trend_direction),
        sign=sign,
        text=(
            f"Higher-timeframe trend ({trend_word}) aligns with {signal.side.value} {signal.symbol}"
        ),
    )


def _aligned_reason(
    *,
    source: str,
    weight: float,
    total_weight: float,
    raw_score: float,
    sign: float,
    text: str,
) -> Reason | None:
    if weight <= 0.0:
        return None
    aligned = sign * raw_score
    if aligned <= 0.0:
        return None
    contrib = (weight / total_weight) * min(1.0, aligned)
    return Reason(source=source, score=round(contrib, 6), text=text)


def _snapshot_reasons(
    signal: Signal,
    snap: IntelligenceSnapshot,
    weights: ConfluenceWeights,
    total_weight: float,
    sign: float,
) -> list[Reason]:
    side_label = signal.side.value
    diff_str = f"{snap.rate_diff_pct:+.2f}%" if snap.rate_diff_pct is not None else "n/a"
    candidates = (
        _aligned_reason(
            source="confluence.rate_diff",
            weight=weights.rate_diff,
            total_weight=total_weight,
            raw_score=snap.rate_score,
            sign=sign,
            text=(
                f"Rate differential ({diff_str}, score {snap.rate_score:+.2f}) "
                f"supports {side_label} {signal.symbol}"
            ),
        ),
        _aligned_reason(
            source="confluence.news_bias",
            weight=weights.news_bias,
            total_weight=total_weight,
            raw_score=snap.news_score,
            sign=sign,
            text=(
                f"News tone bias ({snap.news_score:+.2f}, {snap.headline_count} headlines) "
                f"supports {side_label} {signal.symbol}"
            ),
        ),
        _aligned_reason(
            source="confluence.calendar",
            weight=weights.calendar,
            total_weight=total_weight,
            raw_score=snap.calendar_score,
            sign=sign,
            text=(
                f"Calendar surprise ({snap.calendar_score:+.2f}) "
                f"supports {side_label} {signal.symbol}"
            ),
        ),
        _aligned_reason(
            source="confluence.positioning",
            weight=weights.positioning,
            total_weight=total_weight,
            raw_score=snap.positioning_score,
            sign=sign,
            text=(
                f"CFTC positioning ({snap.positioning_score:+.2f}) "
                f"supports {side_label} {signal.symbol}"
            ),
        ),
    )
    return [r for r in candidates if r is not None]


def _htf_trend_reason(
    signal: Signal,
    htf_trend_direction: int | None,
    weight: float,
    total_weight: float,
    sign: float,
) -> Reason | None:
    if htf_trend_direction is None:
        return None
    trend_word = "up" if htf_trend_direction > 0 else "down"
    return _aligned_reason(
        source="confluence.htf_trend",
        weight=weight,
        total_weight=total_weight,
        raw_score=float(htf_trend_direction),
        sign=sign,
        text=(
            f"Higher-timeframe trend ({trend_word}) aligns with "
            f"{signal.side.value} {signal.symbol}"
        ),
    )


def score_confluence(
    signal: Signal,
    ctx: AssessmentContext,
    weights: ConfluenceWeights,
) -> tuple[float, tuple[Reason, ...]]:
    """Compute weighted agreement score in [0.0, 1.0] and human-readable bull-case reasons."""
    total_weight = (
        weights.rate_diff
        + weights.news_bias
        + weights.calendar
        + weights.positioning
        + weights.htf_trend
    )
    if total_weight <= 0.0:
        return 0.0, ()

    sign = float(signal.side.sign)
    reasons: list[Reason] = []
    if ctx.snapshot is not None:
        reasons.extend(_snapshot_reasons(signal, ctx.snapshot, weights, total_weight, sign))

    trend_reason = _htf_trend_reason(
        signal, ctx.htf_trend_direction, weights.htf_trend, total_weight, sign
    )
    if trend_reason is not None:
        reasons.append(trend_reason)

    bull_score = min(1.0, max(0.0, round(sum(r.score for r in reasons), 6)))
    return bull_score, tuple(reasons)
