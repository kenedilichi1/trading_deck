"""Pure point-in-time shock detector for currencies."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal, Self

from pydantic import Field, model_validator

from desk.intelligence.domain.news import NewsItem, deduplicate_items
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

ShockLevel = Literal["none", "elevated", "severe"]


class ShockConfig(Record):
    """Thresholds for deterministic shock detection."""

    news_window_minutes: int = Field(default=60, ge=1)
    burst_window_minutes: int = Field(default=15, ge=1)
    elevated_burst_count: int = Field(default=3, ge=1)
    severe_burst_count: int = Field(default=5, ge=1)
    elevated_atr_multiple: float = Field(default=2.5, gt=0, allow_inf_nan=False)
    severe_atr_multiple: float = Field(default=3.5, gt=0, allow_inf_nan=False)
    elevated_spread_multiple: float = Field(default=3.0, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _severe_thresholds_at_least_elevated(self) -> Self:
        if self.severe_burst_count < self.elevated_burst_count:
            raise ValueError("severe_burst_count must be >= elevated_burst_count")
        if self.severe_atr_multiple < self.elevated_atr_multiple:
            raise ValueError("severe_atr_multiple must be >= elevated_atr_multiple")
        return self


class ShockAssessment(Record):
    """Point-in-time shock verdict for one currency, with human-readable reasons."""

    currency: str
    level: ShockLevel
    reasons: tuple[str, ...] = ()
    evaluated_at: UtcDatetime


class ShockAlert(Record):
    """Alertable shock event emitted when shock reaches elevated or severe."""

    alert_id: str
    currency: str
    level: Literal["elevated", "severe"]
    reasons: tuple[str, ...]
    triggered_at: UtcDatetime
    dispatched_at: UtcDatetime | None = None


def detect_shock(
    currency: str,
    now: datetime,
    recent_news: Sequence[NewsItem],
    *,
    atr_move_multiple: float | None = None,
    spread_multiple: float | None = None,
    config: ShockConfig | None = None,
) -> ShockAssessment:
    """Assess point-in-time shock level for currency at now (ignores published_at > now)."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    now_utc = now.astimezone(UTC)
    target_ccy = currency.strip().upper()
    cfg = config if config is not None else ShockConfig()

    news_cutoff = now_utc - timedelta(minutes=cfg.news_window_minutes)
    burst_cutoff = now_utc - timedelta(minutes=cfg.burst_window_minutes)

    deduped_news = deduplicate_items(
        recent_news,
        window_hours=max(cfg.news_window_minutes, cfg.burst_window_minutes) / 60.0,
    )
    ordered_news = sorted(deduped_news, key=lambda item: (item.published_at, item.item_id))

    window_items: list[NewsItem] = []
    burst_items: list[NewsItem] = []

    for item in ordered_news:
        if item.published_at > now_utc:
            continue
        if target_ccy not in {c.upper() for c in item.currencies}:
            continue
        if item.published_at >= news_cutoff:
            window_items.append(item)
        if item.published_at >= burst_cutoff:
            burst_items.append(item)

    severe_reasons: list[str] = []
    elevated_reasons: list[str] = []

    for item in window_items:
        if "unscheduled" in item.event_tags:
            severe_reasons.append(f"Unscheduled event for {target_ccy}: {item.title}")
        elif item.severity == "severe":
            severe_reasons.append(f"Severe headline for {target_ccy}: {item.title}")
        elif item.severity == "elevated":
            elevated_reasons.append(f"Elevated headline for {target_ccy}: {item.title}")

    burst_count = len(burst_items)
    has_negative_or_severe = any(
        item.severity in ("elevated", "severe") or item.tone_score < 0.0 for item in burst_items
    )
    if burst_count >= cfg.severe_burst_count and has_negative_or_severe:
        severe_reasons.append(
            f"Severe headline burst: {burst_count} {target_ccy} headlines in "
            f"{cfg.burst_window_minutes}m"
        )
    elif burst_count >= cfg.elevated_burst_count:
        elevated_reasons.append(
            f"Elevated headline burst: {burst_count} {target_ccy} headlines in "
            f"{cfg.burst_window_minutes}m"
        )

    if atr_move_multiple is not None:
        move = abs(atr_move_multiple)
        if move >= cfg.severe_atr_multiple:
            severe_reasons.append(
                f"Abnormal move: {move:.2f}x ATR (>= {cfg.severe_atr_multiple:.2f}x)"
            )
        elif move >= cfg.elevated_atr_multiple:
            elevated_reasons.append(
                f"Elevated move: {move:.2f}x ATR (>= {cfg.elevated_atr_multiple:.2f}x)"
            )

    if spread_multiple is not None and spread_multiple >= cfg.elevated_spread_multiple:
        elevated_reasons.append(
            f"Wide spread: {spread_multiple:.2f}x median (>= {cfg.elevated_spread_multiple:.2f}x)"
        )

    level: ShockLevel
    if severe_reasons:
        level = "severe"
    elif elevated_reasons:
        level = "elevated"
    else:
        level = "none"

    return ShockAssessment(
        currency=target_ccy,
        level=level,
        reasons=tuple(severe_reasons + elevated_reasons),
        evaluated_at=now_utc,
    )
