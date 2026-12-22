from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from desk.intelligence.domain.news import NewsItem, NewsSeverity, make_item_id
from desk.intelligence.domain.shock import (
    ShockAlert,
    ShockConfig,
    detect_shock,
)

T0 = datetime(2026, 6, 15, 14, 0, tzinfo=UTC)


def _item(
    key: str,
    *,
    published_at: datetime = T0,
    currencies: tuple[str, ...] = ("USD",),
    event_tags: tuple[str, ...] = (),
    tone_score: float = 0.0,
    severity: NewsSeverity = "normal",
    title: str = "Market update",
) -> NewsItem:
    return NewsItem(
        item_id=make_item_id("wire", key),
        source="wire",
        published_at=published_at,
        fetched_at=published_at,
        title=title,
        summary="",
        url="",
        currencies=currencies,
        event_tags=event_tags,
        tone_score=tone_score,
        severity=severity,
    )


def test_shock_config_validates_ordering() -> None:
    cfg = ShockConfig()
    assert cfg.news_window_minutes == 60
    assert cfg.burst_window_minutes == 15

    with pytest.raises(ValidationError):
        ShockConfig(elevated_burst_count=5, severe_burst_count=3)

    with pytest.raises(ValidationError):
        ShockConfig(elevated_atr_multiple=4.0, severe_atr_multiple=3.0)


def test_shock_alert_record() -> None:
    alert = ShockAlert(
        alert_id="alert-1",
        currency="USD",
        level="severe",
        reasons=("Unscheduled Fed emergency cut",),
        triggered_at=T0,
    )
    assert alert.dispatched_at is None


def test_detect_shock_quiet_and_no_lookahead() -> None:
    future_severe = _item(
        "future",
        published_at=T0 + timedelta(seconds=1),
        severity="severe",
        title="Emergency rate cut",
    )
    old_severe = _item(
        "old",
        published_at=T0 - timedelta(minutes=61),
        severity="severe",
        title="Old emergency",
    )
    other_ccy = _item(
        "eur",
        published_at=T0 - timedelta(minutes=5),
        currencies=("EUR",),
        severity="severe",
        title="ECB emergency",
    )

    result = detect_shock("USD", T0, [future_severe, old_severe, other_ccy])
    assert result.currency == "USD"
    assert result.level == "none"
    assert result.reasons == ()
    assert result.evaluated_at == T0


def test_detect_shock_severe_triggers() -> None:
    # 1. Severe headline
    severe_item = _item(
        "s1",
        published_at=T0 - timedelta(minutes=10),
        severity="severe",
        title="Major bank failure reported",
    )
    res_news = detect_shock("USD", T0, [severe_item])
    assert res_news.level == "severe"
    assert any("Severe headline" in r for r in res_news.reasons)

    # 2. Unscheduled event tag
    unsched = _item(
        "u1",
        published_at=T0 - timedelta(minutes=5),
        event_tags=("unscheduled",),
        severity="elevated",
        title="Inter-meeting policy announcement",
    )
    res_unsched = detect_shock("USD", T0, [unsched])
    assert res_unsched.level == "severe"
    assert any("Unscheduled" in r for r in res_unsched.reasons)

    # 3. Severe headline burst (>= 5 in 15 min with negative/severe items)
    burst = [
        _item(
            f"b{i}",
            published_at=T0 - timedelta(minutes=i),
            tone_score=-0.5,
            title=f"USD selloff headline {i}",
        )
        for i in range(5)
    ]
    res_burst = detect_shock("USD", T0, burst)
    assert res_burst.level == "severe"
    assert any("burst" in r.lower() for r in res_burst.reasons)

    # 4. Severe ATR move
    res_atr = detect_shock("USD", T0, [], atr_move_multiple=3.6)
    assert res_atr.level == "severe"
    assert any("ATR" in r for r in res_atr.reasons)


def test_detect_shock_elevated_triggers() -> None:
    # 1. Elevated headline
    elev = _item(
        "e1",
        published_at=T0 - timedelta(minutes=15),
        severity="elevated",
        title="FOMC raises rates",
    )
    assert detect_shock("USD", T0, [elev]).level == "elevated"

    # 2. Elevated burst (3 in 15 min)
    burst3 = [
        _item(f"b{i}", published_at=T0 - timedelta(minutes=i), title=f"Headline {i}")
        for i in range(3)
    ]
    assert detect_shock("USD", T0, burst3).level == "elevated"

    # 3. Elevated ATR move
    assert detect_shock("USD", T0, [], atr_move_multiple=2.6).level == "elevated"

    # 4. Wide spread
    res_spread = detect_shock("USD", T0, [], spread_multiple=3.2)
    assert res_spread.level == "elevated"
    assert any("spread" in r.lower() for r in res_spread.reasons)


def test_detect_shock_is_deterministic_across_input_order() -> None:
    a = _item("a", published_at=T0 - timedelta(minutes=5), severity="elevated", title="A")
    b = _item("b", published_at=T0 - timedelta(minutes=2), severity="severe", title="B")
    res1 = detect_shock("USD", T0, [a, b])
    res2 = detect_shock("USD", T0, [b, a])
    assert res1 == res2


def test_detect_shock_deduplicates_burst_and_single_reason_for_unscheduled() -> None:
    # Unscheduled + severe headline must emit only one reason, not two
    unsched_severe = _item(
        "u-sev",
        published_at=T0 - timedelta(minutes=5),
        event_tags=("unscheduled",),
        severity="severe",
        title="Fed calls unscheduled emergency cut",
    )
    res_unsched = detect_shock("USD", T0, [unsched_severe])
    assert res_unsched.level == "severe"
    assert len(res_unsched.reasons) == 1

    # 5 near-duplicate headlines from different sources within 15m collapse to 1 -> no burst shock
    dups = [
        _item(
            f"dup-{i}",
            published_at=T0 - timedelta(minutes=i),
            tone_score=-0.4,
            severity="normal",
            title="Federal Reserve releases regional beige book summary",
        )
        for i in range(5)
    ]
    res_dups = detect_shock("USD", T0, dups)
    assert res_dups.level == "none"
    assert res_dups.reasons == ()
