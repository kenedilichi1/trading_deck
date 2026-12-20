from datetime import datetime

from desk.risk.application.market_events import read_market_events
from desk.risk.application.ports import MarketEvents
from desk.risk.domain.manager import CurrencyEvents, ShockLevel
from tests.risk.risk_fixtures import utc

NOW = utc("2026-12-02 10:00")


class ScriptedEvents:
    def __init__(self, blackouts: set[str], shocks: dict[str, ShockLevel]) -> None:
        self.blackouts, self.shocks = blackouts, shocks
        self.asked: list[tuple[str, datetime]] = []

    def blackout(self, currency: str, now: datetime) -> bool:
        self.asked.append((currency, now))
        return currency in self.blackouts

    def shock(self, currency: str, now: datetime) -> ShockLevel:
        return self.shocks.get(currency, "none")


def test_reads_both_currencies_of_the_pair_at_now() -> None:
    source = ScriptedEvents({"USD"}, {"JPY": "elevated"})
    port: MarketEvents = source
    assert read_market_events(port, "USDJPY", NOW) == {
        "USD": CurrencyEvents(blackout=True, shock="none"),
        "JPY": CurrencyEvents(blackout=False, shock="elevated"),
    }
    assert source.asked == [("USD", NOW), ("JPY", NOW)]
