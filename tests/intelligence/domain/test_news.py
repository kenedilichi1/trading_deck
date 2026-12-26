from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from desk.intelligence.domain.news import (
    NewsItem,
    classify_news,
    deduplicate_items,
    make_item_id,
    reclassify_news,
)

T0 = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)


def test_make_item_id_is_deterministic_and_unique() -> None:
    id_a = make_item_id("fed_rss", "https://federalreserve.gov/press/123")
    id_b = make_item_id("FED_RSS", "https://federalreserve.gov/press/123")
    id_c = make_item_id("ecb_rss", "https://federalreserve.gov/press/123")
    assert id_a == id_b
    assert id_a != id_c
    assert len(id_a) == 64


def test_news_item_validates_bounds_and_utc() -> None:
    non_utc = datetime(2026, 6, 10, 14, 0, tzinfo=timezone(timedelta(hours=2)))
    item = NewsItem(
        item_id="abc",
        source="fed_rss",
        published_at=non_utc,
        fetched_at=T0,
        title="Fed holds rates",
        summary="",
        url="https://example.com/1",
        currencies=("USD",),
        event_tags=("rate_decision",),
        tone_score=0.25,
        severity="elevated",
    )
    assert item.published_at == T0
    assert item.published_at.tzinfo == UTC

    with pytest.raises(ValidationError):
        NewsItem(
            item_id="abc",
            source="fed_rss",
            published_at=datetime(2026, 6, 10, 12, 0),  # noqa: DTZ001
            fetched_at=T0,
            title="Naive time",
            summary="",
            url="",
            currencies=(),
            event_tags=(),
            tone_score=0.0,
            severity="normal",
        )

    with pytest.raises(ValidationError):
        NewsItem(
            item_id="abc",
            source="fed_rss",
            published_at=T0,
            fetched_at=T0,
            title="Bad tone",
            summary="",
            url="",
            currencies=(),
            event_tags=(),
            tone_score=1.5,
            severity="normal",
        )

    with pytest.raises(ValidationError):
        NewsItem(
            item_id="abc",
            source="fed_rss",
            published_at=T0,
            fetched_at=T0,
            title="NaN tone",
            summary="",
            url="",
            currencies=(),
            event_tags=(),
            tone_score=float("nan"),
            severity="normal",
        )


def test_classify_news_tags_currencies_without_false_positives() -> None:
    item = classify_news(
        source="fed_rss",
        external_key="fed-1",
        published_at=T0,
        fetched_at=T0,
        title="Federal Reserve signals rate hike as ECB President Lagarde speaks",
        summary="EUR/USD and Bank of Japan officials watch closely.",
        url="https://example.com/fed-1",
    )
    assert "USD" in item.currencies
    assert "EUR" in item.currencies
    assert "JPY" in item.currencies
    assert "GBP" not in item.currencies

    # "federated" should not match "fed", "boeing" should not match "boe"
    neutral = classify_news(
        source="wire",
        external_key="w-1",
        published_at=T0,
        fetched_at=T0,
        title="Federated Boeing supplier updates quarterly schedule",
    )
    assert neutral.currencies == ()


def test_classify_news_covers_all_major_currencies() -> None:
    cases = [
        ("Bank of England Bailey speaks on sterling", "GBP"),
        ("RBA Bullock holds Australian dollar policy steady", "AUD"),
        ("Bank of Canada Macklem discusses CAD outlook", "CAD"),
        ("SNB comments on Swiss franc strength", "CHF"),
        ("RBNZ updates New Zealand dollar policy path", "NZD"),
    ]
    for title, expected_ccy in cases:
        item = classify_news(
            source="wire",
            external_key=title,
            published_at=T0,
            fetched_at=T0,
            title=title,
        )
        assert expected_ccy in item.currencies


def test_classify_news_event_tags_tone_and_severity() -> None:
    hawkish = classify_news(
        source="fed_rss",
        external_key="h-1",
        published_at=T0,
        fetched_at=T0,
        title="FOMC raises rates by 25 bps in hawkish rate decision as inflation persists",
    )
    assert "rate_decision" in hawkish.event_tags
    assert "inflation" in hawkish.event_tags
    assert 0.0 < hawkish.tone_score <= 1.0
    assert hawkish.severity == "elevated"

    dovish = classify_news(
        source="ecb_rss",
        external_key="d-1",
        published_at=T0,
        fetched_at=T0,
        title="ECB delivers dovish rate cut amid slowdown and weak GDP",
    )
    assert "rate_decision" in dovish.event_tags
    assert "gdp" in dovish.event_tags
    assert -1.0 <= dovish.tone_score < 0.0

    severe = classify_news(
        source="fed_rss",
        external_key="s-1",
        published_at=T0,
        fetched_at=T0,
        title="Federal Reserve announces unscheduled emergency cut amid bank failure",
    )
    assert "unscheduled" in severe.event_tags
    assert severe.severity == "severe"

    normal = classify_news(
        source="ecb_rss",
        external_key="n-1",
        published_at=T0,
        fetched_at=T0,
        title="ECB publishes monthly statistical bulletin",
    )
    assert normal.severity == "normal"
    assert normal.tone_score == 0.0


def test_deduplicate_items_removes_exact_and_near_duplicates_within_window() -> None:
    earlier = classify_news(
        source="fed_rss",
        external_key="k1",
        published_at=T0,
        fetched_at=T0,
        title="Federal Reserve holds interest rates steady",
    )
    exact_dup = classify_news(
        source="fed_rss",
        external_key="k1",
        published_at=T0 + timedelta(minutes=10),
        fetched_at=T0 + timedelta(minutes=10),
        title="Federal Reserve holds interest rates steady",
    )
    near_dup = classify_news(
        source="wire",
        external_key="k2",
        published_at=T0 + timedelta(minutes=45),
        fetched_at=T0 + timedelta(minutes=45),
        title="Federal Reserve holds interest rates steady!",
    )
    outside_window = classify_news(
        source="wire",
        external_key="k3",
        published_at=T0 + timedelta(hours=3),
        fetched_at=T0 + timedelta(hours=3),
        title="Federal Reserve holds interest rates steady",
    )
    other_currency = NewsItem(
        item_id=make_item_id("ecb_rss", "k4"),
        source="ecb_rss",
        published_at=T0 + timedelta(minutes=20),
        fetched_at=T0 + timedelta(minutes=20),
        title="Federal Reserve holds interest rates steady",
        summary="",
        url="",
        currencies=("EUR",),
        event_tags=(),
        tone_score=0.0,
        severity="normal",
    )

    # Pass in unsorted order to verify earliest published_at is kept
    result = deduplicate_items(
        [near_dup, exact_dup, outside_window, other_currency, earlier],
        window_hours=2.0,
    )
    ids = [item.item_id for item in result]
    assert earlier.item_id in ids
    assert near_dup.item_id not in ids
    assert outside_window.item_id in ids
    assert other_currency.item_id in ids
    assert len(result) == 3
    # Earliest timestamp preserved for the exact duplicate
    kept_earlier = next(item for item in result if item.item_id == earlier.item_id)
    assert kept_earlier.published_at == T0


# --- official central-bank releases, as the feeds title them --------------------------------


def _classify(source: str, title: str, summary: str = "") -> NewsItem:
    return classify_news(source, title, T0, T0, title, summary)


def test_the_ecb_rate_decision_release_is_a_euro_rate_decision() -> None:
    item = _classify("ecb_rss", "Monetary policy decisions")
    assert item.currencies == ("EUR",)
    assert "rate_decision" in item.event_tags
    assert item.severity == "elevated"


def test_the_fomc_statement_is_a_dollar_rate_decision() -> None:
    item = _classify("fed_rss", "Federal Reserve issues FOMC statement")
    assert item.currencies == ("USD",)
    assert "rate_decision" in item.event_tags
    assert item.severity == "elevated"


def test_the_fomc_implementation_note_is_part_of_the_decision() -> None:
    item = _classify(
        "fed_rss",
        "Federal Reserve Board and Federal Open Market Committee release Implementation Note",
    )
    assert "rate_decision" in item.event_tags
    assert item.severity == "elevated"


def test_the_press_conference_statement_presents_the_decision() -> None:
    item = _classify("ecb_rss", "Christine Lagarde, Boris Vujčić: Monetary policy statement")
    assert "rate_decision" in item.event_tags
    assert item.severity == "elevated"


def test_minutes_and_housekeeping_are_not_rate_decisions() -> None:
    minutes = _classify("fed_rss", "Minutes of the Federal Open Market Committee, October 27-28")
    banknotes = _classify("ecb_rss", "ECB selects design for new euro banknotes")
    assert "rate_decision" not in minutes.event_tags
    assert minutes.severity == "normal"
    assert banknotes.event_tags == ()
    assert banknotes.severity == "normal"


def test_an_official_feed_attributes_its_items_to_its_currency_even_when_the_text_does_not() -> (
    None
):
    assert _classify("ecb_rss", "ECB selects design for new euro banknotes").currencies == ("EUR",)
    assert _classify("fed_rss", "Board announces a meeting schedule").currencies == ("USD",)
    assert _classify("fed_speech", "Waller: Economic Outlook").currencies == ("USD",)


def test_the_issuer_currency_is_added_to_what_the_text_mentions() -> None:
    item = _classify("ecb_rss", "ECB and the Bank of England sign a swap line")
    assert item.currencies == ("EUR", "GBP")


def test_an_unknown_source_is_not_attributed_to_any_currency() -> None:
    assert _classify("wire_rss", "Markets await the week ahead").currencies == ()


def test_reclassifying_an_item_applies_todays_rules_and_keeps_its_identity() -> None:
    stale = NewsItem(
        item_id="keep-me",
        source="fed_rss",
        published_at=T0,
        fetched_at=T0,
        title="Federal Reserve issues FOMC statement",
        summary="",
        url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm",
        currencies=(),
        event_tags=(),
        tone_score=0.0,
        severity="normal",
    )
    fresh = reclassify_news(stale)
    assert fresh.item_id == "keep-me"
    assert fresh.url == stale.url
    assert fresh.currencies == ("USD",)
    assert fresh.event_tags == ("rate_decision",)
    assert fresh.severity == "elevated"
    assert reclassify_news(fresh) == fresh  # a second pass changes nothing
