from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from desk.market_data.domain.funding import FundingRate


def test_funding_rate_annualized_pct() -> None:
    t = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    fr = FundingRate(symbol="BTCUSDT", funding_time=t, rate=Decimal("0.0001"))
    # 0.0001 * 3 * 365 * 100 = 10.95%
    assert fr.annualized_pct == Decimal("10.9500")


def test_negative_and_zero_funding_rates_are_allowed() -> None:
    t = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    neg = FundingRate(symbol="ETHUSDT", funding_time=t, rate=Decimal("-0.0002"))
    assert neg.annualized_pct == Decimal("-21.9000")

    zero = FundingRate(symbol="ETHUSDT", funding_time=t, rate=Decimal("0"))
    assert zero.annualized_pct == Decimal("0")


def test_funding_rate_normalizes_timezone_and_rejects_naive() -> None:
    plus2 = timezone(timedelta(hours=2))
    fr = FundingRate(
        symbol="BTCUSDT",
        funding_time=datetime(2026, 1, 1, 10, 0, tzinfo=plus2),
        rate=Decimal("0.0001"),
    )
    assert fr.funding_time == datetime(2026, 1, 1, 8, 0, tzinfo=UTC)

    with pytest.raises(ValidationError):
        FundingRate(
            symbol="BTCUSDT",
            funding_time=datetime(2026, 1, 1, 8, 0),  # noqa: DTZ001
            rate=Decimal("0.0001"),
        )


@pytest.mark.parametrize(
    "rate", [Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity"), Decimal("-Infinity")]
)
def test_funding_rate_rejects_non_finite_rate(rate: Decimal) -> None:
    with pytest.raises(ValidationError):
        FundingRate(
            symbol="BTCUSDT",
            funding_time=datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
            rate=rate,
        )


def test_funding_rate_rejects_naive_iso_string_and_round_trips_json() -> None:
    with pytest.raises(ValidationError):
        FundingRate.model_validate(
            {"symbol": "BTCUSDT", "funding_time": "2026-01-01T08:00:00", "rate": "0.0001"}
        )

    fr = FundingRate.model_validate(
        {"symbol": "BTCUSDT", "funding_time": "2026-01-01T10:00:00+02:00", "rate": "-0.00012345"}
    )
    assert fr.funding_time == datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    assert FundingRate.model_validate_json(fr.model_dump_json()) == fr
