"""Reads the MarketEvents port into the plain values the pure risk manager takes."""

from datetime import datetime

from desk.market_data.domain.instrument import get_instrument
from desk.risk.application.ports import MarketEvents
from desk.risk.domain.manager import CurrencyEvents


def read_market_events(
    events: MarketEvents, symbol: str, now: datetime
) -> dict[str, CurrencyEvents]:
    """The news state of both of the pair's currencies at `now`, for evaluate(events=...)."""
    instrument = get_instrument(symbol)
    return {
        currency: CurrencyEvents(
            blackout=events.blackout(currency, now), shock=events.shock(currency, now)
        )
        for currency in (instrument.base, instrument.quote)
    }
