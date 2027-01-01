"""Ports for the intelligence bounded context: storage, feeds, and alert sinks."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from desk.intelligence.domain.calendar import CalendarEvent
from desk.intelligence.domain.macro import CotObservation, RateObservation, RiskMoodObservation
from desk.intelligence.domain.news import NewsItem
from desk.intelligence.domain.shock import ShockAlert


class IntelligenceStore(Protocol):
    """Idempotent persistence and point-in-time queries for intelligence records."""

    def save_news(self, items: Sequence[NewsItem]) -> int: ...

    def news_in_window(
        self,
        start: datetime,
        end: datetime,
        *,
        currency: str | None = None,
    ) -> tuple[NewsItem, ...]: ...

    def save_calendar_events(self, events: Sequence[CalendarEvent]) -> int: ...

    def calendar_events_in_window(
        self,
        start: datetime,
        end: datetime,
        *,
        currency: str | None = None,
    ) -> tuple[CalendarEvent, ...]: ...

    def save_rates(self, observations: Sequence[RateObservation]) -> int: ...

    def rates_up_to(
        self,
        at: datetime,
        *,
        currency: str | None = None,
    ) -> tuple[RateObservation, ...]: ...

    def save_cot(self, observations: Sequence[CotObservation]) -> int: ...

    def cot_up_to(
        self,
        at: datetime,
        *,
        currency: str | None = None,
    ) -> tuple[CotObservation, ...]: ...

    def save_risk_mood(self, observations: Sequence[RiskMoodObservation]) -> int: ...

    def risk_mood_up_to(
        self,
        at: datetime,
        *,
        proxy_name: str | None = None,
    ) -> tuple[RiskMoodObservation, ...]: ...

    def save_shock_alert(self, alert: ShockAlert) -> None: ...

    def recent_shock_alerts(
        self,
        *,
        limit: int = 50,
        currency: str | None = None,
    ) -> tuple[ShockAlert, ...]: ...

    def counts(self) -> dict[str, int]: ...


class NewsFeed(Protocol):
    source_name: str

    def fetch(self, now: datetime) -> tuple[NewsItem, ...]: ...


class RateFeed(Protocol):
    source_name: str

    def fetch(self, now: datetime) -> tuple[RateObservation, ...]: ...


class CotFeed(Protocol):
    source_name: str

    def fetch(self, now: datetime) -> tuple[CotObservation, ...]: ...


class AlertSink(Protocol):
    """Pluggable alert dispatch channel (e.g. Telegram in M4c, NullAlertSink in tests)."""

    def send(self, alert: ShockAlert) -> None: ...


class TextAlertSink(Protocol):
    """A channel that delivers a short plain-text message (desk events, not shock alerts)."""

    def send_text(self, message: str) -> None: ...
