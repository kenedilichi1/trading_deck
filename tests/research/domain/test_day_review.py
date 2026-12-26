"""Day review's pure pieces: the consensus wording and the day a frame ends on."""

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from desk.research.domain.day_review import (
    DayStrategyReview,
    day_consensus,
    latest_day,
    review_strategy_day,
)
from desk.strategies.domain.blocks.base import BlockDefinition, BlockParams, Entries, MarketContext
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.spec import StrategySpec
from desk.strategies.infrastructure.spec_file import load_spec_file
from tests.bar_fixtures import random_walk_bars

BASELINES = Path(__file__).resolve().parents[3] / "strategies" / "baselines"

DAY = date(2026, 1, 9)


def _review(name: str, *, buy: int = 0, sell: int = 0) -> DayStrategyReview:
    return DayStrategyReview(
        name=name,
        group="baseline",
        timeframe="H1",
        source="test",
        status="ok",
        permitted_buy=buy,
        permitted_sell=sell,
    )


def test_strategies_on_both_sides_are_a_conflict() -> None:
    result = day_consensus([_review("a", buy=1), _review("b", sell=2), _review("c", buy=1)], DAY)
    assert (result.aligned_buy, result.aligned_sell, result.conflict) == (2, 1, True)
    assert result.note == (
        "Conflict: 2 strategy(ies) signal BUY vs 1 strategy(ies) signal SELL "
        "(possible opposing hedge)."
    )


def test_buys_only_are_aligned_buy() -> None:
    result = day_consensus([_review("a", buy=3), _review("b", buy=1), _review("c")], DAY)
    assert (result.aligned_buy, result.aligned_sell, result.conflict) == (2, 0, False)
    assert result.note == "2 strategy(ies) aligned BUY on 2026-01-09."


def test_sells_only_are_aligned_sell() -> None:
    result = day_consensus([_review("a", sell=1)], DAY)
    assert (result.aligned_buy, result.aligned_sell, result.conflict) == (0, 1, False)
    assert result.note == "1 strategy(ies) aligned SELL on 2026-01-09."


def test_no_permitted_signals_says_so() -> None:
    assert day_consensus([_review("a"), _review("b")], DAY).note == (
        "No permitted signals across strategies on 2026-01-09."
    )
    assert day_consensus([], DAY).note == "No permitted signals across strategies on 2026-01-09."


def test_latest_day_is_the_utc_day_of_the_newest_bar() -> None:
    bars = random_walk_bars(10, freq="1h", start="2026-01-05 20:00")
    assert latest_day(bars) == bars.index[-1].date()


def test_latest_day_reads_naive_timestamps_as_utc() -> None:
    bars = pd.DataFrame(
        {"x": [1, 2]}, index=pd.to_datetime(["2026-01-05 22:00", "2026-01-06 01:00"])
    )
    assert latest_day(bars) == date(2026, 1, 6)


def test_latest_day_of_no_bars_is_none() -> None:
    assert latest_day(pd.DataFrame()) is None


class _NoParams(BlockParams):
    pass


class _SpyEntry:
    """An entry trigger that never fires and remembers the newest bar it was shown."""

    def __init__(self, seen: list[pd.Timestamp]) -> None:
        self._seen = seen

    def entries(self, ctx: MarketContext) -> Entries:
        self._seen.append(pd.Timestamp(ctx.bars.index.max()))
        none = np.zeros(len(ctx.bars), dtype=np.bool_)
        return Entries(long=none, short=none)


def test_blocks_are_never_shown_a_bar_after_the_reviewed_day() -> None:
    seen: list[pd.Timestamp] = []
    registry = {
        **BLOCKS,
        "spy_entry": BlockDefinition(
            name="spy_entry",
            kind="entry",
            params=_NoParams,
            build=lambda params: _SpyEntry(seen),
            description="test double",
        ),
    }
    raw = dict(load_spec_file(BASELINES / "ema_crossover.yaml"))  # type: ignore[call-overload]
    raw |= {"timeframe": "H1", "entry": {"block": "spy_entry", "params": {}}, "filters": []}
    bars = random_walk_bars(400, seed=1, freq="1h", start="2026-01-01 00:00")
    target = bars.index[200].date()

    review = review_strategy_day(
        group="baseline",
        spec=StrategySpec.model_validate(raw),
        symbol="EURUSD",
        target_day=target,
        bars=bars,
        registry=registry,
    )

    assert review.status == "ok"
    assert len(seen) == 1
    end_of_day = pd.Timestamp(target, tz="UTC") + pd.Timedelta(days=1)
    assert seen[0] < end_of_day
    assert seen[0].date() == target
