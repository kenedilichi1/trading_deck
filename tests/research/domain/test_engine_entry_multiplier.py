"""The multiplier an assessment hands the engine for an entry: how it sizes, skips or refuses
the trade, and that a loss limit is checked before it is even asked."""

from decimal import Decimal

import pytest

from desk.research.domain.config import BacktestConfig
from desk.research.domain.engine import run_backtest
from desk.research.domain.result import BacktestResult
from desk.strategies.domain.session import EntryIntent
from tests.bar_fixtures import bars_from_ohlc
from tests.research.domain.test_engine import EURUSD, FLAT, UP, long_at, make_strategy
from tests.research.domain.test_engine_loss_limits import (
    CRASH,
    MONDAY,
    flat_rows,
    limits,
    strategy,
)
from tests.research.domain.test_engine_loss_limits import long_at as limit_long_at

ROWS = [FLAT, UP, FLAT, FLAT]


def run_with(multiplier: Decimal | None, seen: list[EntryIntent] | None = None) -> BacktestResult:
    def assess(entry: EntryIntent) -> Decimal:
        if seen is not None:
            seen.append(entry)
        assert multiplier is not None
        return multiplier

    return run_backtest(
        make_strategy(long_at(0)),
        bars_from_ohlc(ROWS),
        EURUSD,
        BacktestConfig(),
        entry_multiplier=None if multiplier is None else assess,
    )


def test_without_an_assessment_the_entry_is_full_size() -> None:
    [trade] = run_with(None).trades
    assert trade.units == 23_000


def test_a_multiplier_of_one_is_full_size() -> None:
    [trade] = run_with(Decimal(1)).trades
    assert trade.units == 23_000


def test_a_fractional_multiplier_shrinks_the_entry() -> None:
    [full] = run_with(None).trades
    [half] = run_with(Decimal("0.5")).trades
    assert half.units == 11_000  # 11,500 rounded down to the 1,000-unit step, never up
    assert half.units * 2 <= full.units


def test_a_multiplier_of_zero_skips_the_entry_and_says_why() -> None:
    result = run_with(Decimal(0))
    assert result.trades == ()
    [skip] = result.skipped
    assert skip.reason == "assessment_skip"
    assert skip.side is not None and skip.side.value == "buy"


def test_the_assessment_is_shown_the_entry_it_is_judging() -> None:
    seen: list[EntryIntent] = []
    run_with(Decimal(1), seen)
    assert len(seen) == 1
    assert seen[0].signal_index == 0


@pytest.mark.parametrize("bad", [Decimal("1.01"), Decimal("-0.1"), Decimal(2)])
def test_a_multiplier_outside_zero_to_one_is_refused(bad: Decimal) -> None:
    with pytest.raises(ValueError, match=r"entry_multiplier must be in \[0, 1\]"):
        run_with(bad)


def test_a_loss_limit_blocks_the_entry_before_the_assessment_is_asked() -> None:
    asked: list[EntryIntent] = []

    def assess(entry: EntryIntent) -> Decimal:
        asked.append(entry)
        return Decimal(1)

    bars = bars_from_ohlc(flat_rows(26, b1=CRASH), start=MONDAY)
    config = BacktestConfig(risk_pct=1.5)
    result = run_backtest(
        strategy(limit_long_at(0, 2)),
        bars,
        EURUSD,
        config,
        policy=limits("1", "5", "10"),
        entry_multiplier=assess,
    )
    assert [s.reason for s in result.skipped] == ["daily_limit"]
    assert [e.signal_index for e in asked] == [0]  # signal 2 was blocked, never assessed
