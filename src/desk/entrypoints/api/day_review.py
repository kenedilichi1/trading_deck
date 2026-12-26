"""GET /api/day-review: evaluate every strategy independently for one UTC day."""

from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Query

from desk.market_data.application.ports import BarStore
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.research.application.day_review import latest_stored_day, review_day
from desk.research.domain.day_review import DayConsensus, DayStrategyReview, day_consensus
from desk.shared.domain.record import Record
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.infrastructure.spec_file import discover_specs


class DayReviewResponse(Record):
    symbol: str
    review_date: str | None
    available_pairs: tuple[str, ...]
    consensus: DayConsensus
    strategies: tuple[DayStrategyReview, ...]
    warnings: tuple[str, ...]


def day_review_router(
    store_factory: Callable[[], BarStore],
    registry_factory: Callable[[], Mapping[str, BlockDefinition]],
    strategies_root: Path,
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/day-review")
    def get_day_review(
        symbol: Annotated[str, Query()] = "EURUSD",
        review_date: Annotated[date | None, Query(alias="date")] = None,
    ) -> DayReviewResponse:
        sym = symbol.strip().upper()
        pairs = tuple(sorted(INSTRUMENTS))
        if sym not in INSTRUMENTS:
            return DayReviewResponse(
                symbol=sym,
                review_date=review_date.isoformat() if review_date else None,
                available_pairs=pairs,
                consensus=DayConsensus.empty(f"Unknown pair {sym}."),
                strategies=(),
                warnings=(f"Unknown pair {sym}. Pick a known pair from the dropdown.",),
            )

        store = store_factory()
        chosen_day = review_date or latest_stored_day(sym, store)
        if chosen_day is None:
            return DayReviewResponse(
                symbol=sym,
                review_date=None,
                available_pairs=pairs,
                consensus=DayConsensus.empty("No stored bars yet."),
                strategies=(),
                warnings=(f"No {sym} bars stored yet. Open Market data to fetch or rebuild bars.",),
            )

        reviews = review_day(
            symbol=sym,
            day=chosen_day,
            specs=discover_specs(strategies_root),
            store=store,
            registry=registry_factory(),
        )
        return DayReviewResponse(
            symbol=sym,
            review_date=chosen_day.isoformat(),
            available_pairs=pairs,
            consensus=day_consensus(reviews, chosen_day),
            strategies=reviews,
            warnings=(),
        )

    return router
