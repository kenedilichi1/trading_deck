import pytest

from desk.risk.application.ports import MarketEvents
from desk.risk.infrastructure.no_market_events import NoMarketEvents
from tests.risk.risk_fixtures import utc


@pytest.mark.parametrize("currency", ["EUR", "USD", "JPY"])
def test_reports_no_blackout_and_no_shock(currency: str) -> None:
    events: MarketEvents = NoMarketEvents()
    now = utc("2026-12-02 13:30")
    assert events.blackout(currency, now) is False
    assert events.shock(currency, now) == "none"
