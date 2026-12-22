from datetime import UTC, datetime, timedelta

import pytest

from desk.intelligence.application.market_events import IntelligenceMarketEvents
from desk.intelligence.domain.calendar import CalendarEvent, make_event_id
from desk.intelligence.domain.news import classify_news
from desk.intelligence.domain.shock import ShockConfig
from desk.intelligence.infrastructure.sqlite_store import SqliteIntelligenceStore
from desk.risk.application.market_events import read_market_events
from desk.risk.application.ports import MarketEvents
from desk.risk.domain.manager import CurrencyEvents
from desk.shared.infrastructure.database import connect, migrate

T0 = datetime(2026, 6, 15, 14, 0, tzinfo=UTC)


def test_intelligence_market_events_satisfies_risk_port_and_drives_read_market_events() -> None:
    conn = connect(":memory:")
    migrate(conn)
    store = SqliteIntelligenceStore(conn)

    # USD has a high-impact event 10 minutes from now (blackout)
    store.save_calendar_events(
        [
            CalendarEvent(
                event_id=make_event_id("bls", "USD", T0 + timedelta(minutes=10), "US CPI"),
                source="bls",
                currency="USD",
                title="US CPI",
                impact="high",
                scheduled_at=T0 + timedelta(minutes=10),
            )
        ]
    )
    # EUR has a severe headline 5 minutes ago (severe shock)
    store.save_news(
        [
            classify_news(
                source="ecb_rss",
                external_key="ecb-emer",
                published_at=T0 - timedelta(minutes=5),
                fetched_at=T0,
                title="ECB calls unscheduled emergency meeting amid bank failure",
            )
        ]
    )

    adapter = IntelligenceMarketEvents(
        store,
        min_impact="high",
        minutes_before=30,
        minutes_after=15,
    )
    # Structural compatibility with risk.application.ports.MarketEvents
    port: MarketEvents = adapter

    events = read_market_events(port, "EURUSD", T0)
    assert events == {
        "EUR": CurrencyEvents(blackout=False, shock="severe"),
        "USD": CurrencyEvents(blackout=True, shock="none"),
    }

    # Future news does not leak into earlier timestamp
    before = read_market_events(port, "EURUSD", T0 - timedelta(hours=2))
    assert before == {
        "EUR": CurrencyEvents(blackout=False, shock="none"),
        "USD": CurrencyEvents(blackout=False, shock="none"),
    }


def test_market_events_rejects_negative_windows_and_respects_larger_burst_window() -> None:
    conn = connect(":memory:")
    migrate(conn)
    store = SqliteIntelligenceStore(conn)

    with pytest.raises(ValueError, match="non-negative"):
        IntelligenceMarketEvents(store, min_impact="high", minutes_before=-1, minutes_after=15)

    with pytest.raises(ValueError, match="non-negative"):
        IntelligenceMarketEvents(store, min_impact="high", minutes_before=30, minutes_after=-1)

    # 3 distinct normal USD headlines 20..25 minutes ago: outside news_window=10m, inside burst=30m
    store.save_news(
        [
            classify_news(
                source="fed_rss",
                external_key=f"n-{i}",
                published_at=T0 - timedelta(minutes=20 + i),
                fetched_at=T0,
                title=f"Federal Reserve publishes regional report number {i}",
            )
            for i in range(3)
        ]
    )
    adapter = IntelligenceMarketEvents(
        store,
        min_impact="high",
        minutes_before=30,
        minutes_after=15,
        shock_config=ShockConfig(
            news_window_minutes=10,
            burst_window_minutes=30,
            elevated_burst_count=3,
            severe_burst_count=5,
        ),
    )
    assert adapter.shock("USD", T0) == "elevated"
