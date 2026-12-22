"""Adapter structurally satisfying risk's MarketEvents port without importing desk.risk."""

from datetime import UTC, datetime, timedelta

from desk.intelligence.application.ports import IntelligenceStore
from desk.intelligence.domain.calendar import ImpactLevel, is_in_blackout
from desk.intelligence.domain.shock import ShockConfig, ShockLevel, detect_shock


class IntelligenceMarketEvents:
    """Answers `blackout(currency, now)` and `shock(currency, now)` from `IntelligenceStore`."""

    def __init__(
        self,
        store: IntelligenceStore,
        *,
        min_impact: ImpactLevel,
        minutes_before: int,
        minutes_after: int,
        shock_config: ShockConfig | None = None,
    ) -> None:
        if minutes_before < 0 or minutes_after < 0:
            raise ValueError("minutes_before and minutes_after must be non-negative")
        self._store = store
        self._min_impact: ImpactLevel = min_impact
        self._minutes_before = minutes_before
        self._minutes_after = minutes_after
        self._shock_config = shock_config if shock_config is not None else ShockConfig()

    def blackout(self, currency: str, now: datetime) -> bool:
        """True if `now` falls inside a scheduled release blackout window for `currency`."""
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        now_utc = now.astimezone(UTC)
        start = now_utc - timedelta(minutes=self._minutes_after)
        end = now_utc + timedelta(minutes=self._minutes_before)
        events = self._store.calendar_events_in_window(start, end, currency=currency)
        return is_in_blackout(
            events,
            currency,
            now_utc,
            min_impact=self._min_impact,
            minutes_before=self._minutes_before,
            minutes_after=self._minutes_after,
        )

    def shock(self, currency: str, now: datetime) -> ShockLevel:
        """Point-in-time shock level for `currency` at `now`."""
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        now_utc = now.astimezone(UTC)
        lookback_minutes = max(
            self._shock_config.news_window_minutes,
            self._shock_config.burst_window_minutes,
        )
        start = now_utc - timedelta(minutes=lookback_minutes)
        recent_news = self._store.news_in_window(start, now_utc, currency=currency)
        return detect_shock(
            currency,
            now_utc,
            recent_news,
            config=self._shock_config,
        ).level
