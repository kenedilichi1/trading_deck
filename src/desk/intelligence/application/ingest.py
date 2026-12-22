"""Intelligence ingestion and point-in-time snapshot use cases."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from desk.intelligence.application.ports import (
    CotFeed,
    IntelligenceStore,
    NewsFeed,
    RateFeed,
)
from desk.intelligence.domain.calendar import ImpactLevel
from desk.intelligence.domain.macro import (
    CotObservation,
    IntelligenceSnapshot,
    RateObservation,
    build_snapshot,
)
from desk.intelligence.domain.news import NewsItem, deduplicate_items
from desk.intelligence.domain.shock import ShockConfig
from desk.shared.domain.record import Record


class IngestSummary(Record):
    """Counts saved and non-fatal per-source errors from a refresh run."""

    news_saved: int = 0
    rates_saved: int = 0
    cot_saved: int = 0
    errors: tuple[str, ...] = ()


def refresh_intelligence(
    store: IntelligenceStore,
    *,
    news_feeds: Sequence[NewsFeed] = (),
    rate_feeds: Sequence[RateFeed] = (),
    cot_feeds: Sequence[CotFeed] = (),
    now: datetime,
    dedup_window_hours: float = 2.0,
) -> IngestSummary:
    """Fetch feeds defensively, deduplicate news, and persist idempotently.

    A failing feed never crashes the desk; its error is captured in `summary.errors`.
    """
    errors: list[str] = []

    raw_news: list[NewsItem] = []
    for nfeed in news_feeds:
        try:
            raw_news.extend(nfeed.fetch(now))
        except Exception as exc:
            errors.append(f"{nfeed.source_name}: {exc}")

    news_saved = 0
    if raw_news:
        margin = timedelta(hours=dedup_window_hours)
        min_pub = min(item.published_at for item in raw_news) - margin
        max_pub = max(item.published_at for item in raw_news) + margin
        existing = store.news_in_window(min_pub, max_pub)
        existing_ids = {item.item_id for item in existing}
        deduped = deduplicate_items((*existing, *raw_news), window_hours=dedup_window_hours)
        to_save = [item for item in deduped if item.item_id not in existing_ids]
        news_saved = store.save_news(to_save) if to_save else 0

    raw_rates: list[RateObservation] = []
    for rfeed in rate_feeds:
        try:
            raw_rates.extend(rfeed.fetch(now))
        except Exception as exc:
            errors.append(f"{rfeed.source_name}: {exc}")

    rates_saved = store.save_rates(raw_rates) if raw_rates else 0

    raw_cot: list[CotObservation] = []
    for cfeed in cot_feeds:
        try:
            raw_cot.extend(cfeed.fetch(now))
        except Exception as exc:
            errors.append(f"{cfeed.source_name}: {exc}")

    cot_saved = store.save_cot(raw_cot) if raw_cot else 0

    return IngestSummary(
        news_saved=news_saved,
        rates_saved=rates_saved,
        cot_saved=cot_saved,
        errors=tuple(errors),
    )


def snapshot_for_pair(
    store: IntelligenceStore,
    symbol: str,
    now: datetime,
    *,
    min_impact: ImpactLevel = "high",
    minutes_before: int = 30,
    minutes_after: int = 15,
    shock_config: ShockConfig | None = None,
    news_lookback_hours: float = 72.0,
    calendar_lookback_hours: float = 24.0,
    atr_move_multiple: float | None = None,
    spread_multiple: float | None = None,
) -> IntelligenceSnapshot:
    """Load strictly point-in-time state from `store` and build an `IntelligenceSnapshot`."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    now_utc = now.astimezone(UTC)

    news_start = now_utc - timedelta(hours=news_lookback_hours)
    news = store.news_in_window(news_start, now_utc)

    cal_start = min(
        now_utc - timedelta(hours=calendar_lookback_hours),
        now_utc - timedelta(minutes=minutes_after),
    )
    cal_end = now_utc + timedelta(minutes=minutes_before)
    calendar = store.calendar_events_in_window(cal_start, cal_end)

    rates = store.rates_up_to(now_utc)
    cot = store.cot_up_to(now_utc)
    risk_mood = store.risk_mood_up_to(now_utc)

    return build_snapshot(
        symbol,
        now_utc,
        news=news,
        calendar=calendar,
        rates=rates,
        cot=cot,
        risk_mood=risk_mood,
        blackout_min_impact=min_impact,
        blackout_minutes_before=minutes_before,
        blackout_minutes_after=minutes_after,
        shock_config=shock_config,
        atr_move_multiple=atr_move_multiple,
        spread_multiple=spread_multiple,
        calendar_lookback_hours=calendar_lookback_hours,
    )
