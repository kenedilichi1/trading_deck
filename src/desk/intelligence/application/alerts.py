"""Shock alert recording and resilient dispatch use case."""

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Literal

from desk.intelligence.application.ports import AlertSink, IntelligenceStore
from desk.intelligence.domain.shock import ShockAlert, ShockAssessment
from desk.shared.domain.record import Record


class AlertDeliveryResult(Record):
    """Outcome of recording and dispatching a shock alert."""

    attempted: int
    dispatched: int
    errors: tuple[str, ...] = ()


def make_alert_id(
    currency: str,
    level: Literal["elevated", "severe"],
    triggered_at: datetime,
    reasons: Sequence[str],
) -> str:
    """Deterministic SHA-256 hex digest identifying a shock alert."""
    if triggered_at.tzinfo is None or triggered_at.utcoffset() is None:
        raise ValueError("triggered_at must be timezone-aware")
    canonical = (
        f"{currency.strip().upper()}:"
        f"{level}:"
        f"{triggered_at.astimezone(UTC).isoformat()}:"
        f"{'|'.join(reasons)}"
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record_and_dispatch_shock(
    store: IntelligenceStore,
    sink: AlertSink,
    assessment: ShockAssessment,
    now: datetime,
) -> AlertDeliveryResult:
    """Persist an elevated/severe shock alert and dispatch it defensively via `sink`.

    Delivery failures are captured in `AlertDeliveryResult.errors` and never crash the loop.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if assessment.level == "none":
        return AlertDeliveryResult(attempted=0, dispatched=0, errors=())

    now_utc = now.astimezone(UTC)
    alert = ShockAlert(
        alert_id=make_alert_id(
            assessment.currency,
            assessment.level,
            assessment.evaluated_at,
            assessment.reasons,
        ),
        currency=assessment.currency,
        level=assessment.level,
        reasons=assessment.reasons,
        triggered_at=assessment.evaluated_at,
        dispatched_at=None,
    )
    store.save_shock_alert(alert)

    try:
        sink.send(alert)
    except Exception as exc:
        return AlertDeliveryResult(attempted=1, dispatched=0, errors=(str(exc),))

    dispatched_alert = alert.model_copy(update={"dispatched_at": now_utc})
    store.save_shock_alert(dispatched_alert)
    return AlertDeliveryResult(attempted=1, dispatched=1, errors=())
