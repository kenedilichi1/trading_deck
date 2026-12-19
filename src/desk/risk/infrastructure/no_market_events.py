"""The M2 MarketEvents adapter: no news feed yet, so never a blackout or a shock. M4 replaces
it with the intelligence context's real data."""

from datetime import datetime

from desk.risk.domain.manager import ShockLevel


class NoMarketEvents:
    def blackout(self, currency: str, now: datetime) -> bool:
        return False

    def shock(self, currency: str, now: datetime) -> ShockLevel:
        return "none"
