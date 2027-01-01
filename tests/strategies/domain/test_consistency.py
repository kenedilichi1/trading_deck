"""Bar-by-bar consistency checks: look-ahead and warm-up (recursive) analysis.

The leaky and the understated-warm-up blocks exist only here. The look-ahead check reruns
a strategy on history cut at a bar and demands the same decision at that bar; the warm-up
check reruns it from shorter histories and demands the same signal as with everything.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
import pytest

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.strategies.domain.blocks.base import (
    Block,
    BlockDefinition,
    BlockKind,
    BlockParams,
    Entries,
    ExitInstruction,
    MarketContext,
    Permission,
    PreparedExit,
)
from desk.strategies.domain.consistency import (
    WARMUP_FAIL_RATE,
    check_lookahead,
    check_warmup,
    run_consistency_checks,
)
from desk.strategies.domain.session import StrategySession
from desk.strategies.domain.spec import StrategySpec, build_strategy
from tests.bar_fixtures import random_walk_bars
from tests.fake_blocks import DistanceStop, ScriptedEntry, ScriptedExit, SmaCrossEntry, no_change

BARS = random_walk_bars(2500, seed=11, volatility=0.0010, freq="1h")


class P(BlockParams):
    period: int = 20


@dataclass(frozen=True)
class LeakyEntry:
    """Long when the NEXT close is higher: reads the future."""

    def entries(self, ctx: MarketContext) -> Entries:
        close = ctx.bars["bid_close"]
        nxt = close.shift(-1)
        return Entries(
            long=(nxt > close + 0.0002).to_numpy(np.bool_),
            short=(nxt < close - 0.0002).to_numpy(np.bool_),
        )


@dataclass(frozen=True)
class SeededEmaEntry:
    """Crosses of the close and a slow EMA seeded at the first bar of whatever history it
    is given: the signal depends on how much history is loaded."""

    span: int

    def entries(self, ctx: MarketContext) -> Entries:
        close = ctx.bars["bid_close"]
        ema = close.ewm(span=self.span, adjust=False).mean()
        above = (close > ema).to_numpy()
        was = np.concatenate([[above[0]], above[:-1]])
        return Entries(long=above & ~was, short=~above & was)


class _FutureVeto:
    """A filter that vetoes a side when the close 10 bars LATER is lower (long) or higher
    (short): it reads the future. On cut history the future is missing and nothing is vetoed."""

    def permits(self, ctx: MarketContext) -> Permission:
        close = ctx.bars["bid_close"]
        later = close.shift(-10)
        return Permission(
            long=(~(later < close)).to_numpy(np.bool_),
            short=(~(later > close)).to_numpy(np.bool_),
        )


class _FutureExit:
    def prepare(self, ctx: MarketContext) -> PreparedExit:
        close = ctx.bars["bid_close"].to_numpy()

        class Prepared:
            def on_close(self, i: int, trade: Any) -> ExitInstruction:
                if i + 1 < len(close) and close[i + 1] < close[i]:
                    return ExitInstruction(close=True, reason="peeked")
                return ExitInstruction()

        return Prepared()


def _definition(
    name: str, kind: BlockKind, build: Callable[[BlockParams], Block], lookback: int | None = None
) -> tuple[str, BlockDefinition]:
    return name, BlockDefinition(
        name=name,
        kind=kind,
        params=P,
        build=build,
        description=name,
        provides=frozenset({"entry_signals"}) if kind == "entry" else frozenset(),
        lookback=lambda p, tf: p.period if lookback is None else lookback,  # type: ignore[attr-defined]
    )


REGISTRY: dict[str, BlockDefinition] = dict(
    [
        _definition("sma_cross", "entry", lambda p: SmaCrossEntry(p.period)),  # type: ignore[attr-defined]
        _definition("leaky_entry", "entry", lambda p: LeakyEntry()),
        _definition("seeded_ema", "entry", lambda p: SeededEmaEntry(p.period)),  # type: ignore[attr-defined]
        _definition(
            "scripted",
            "entry",
            lambda p: ScriptedEntry(long_at=frozenset({800, 1500, 2200})),
            lookback=10,
        ),
        _definition("future_veto", "filter", lambda p: _FutureVeto(), lookback=1),
        _definition("stop", "stop", lambda p: DistanceStop(0.005), lookback=1),
        _definition("hold", "exit", lambda p: ScriptedExit(no_change), lookback=1),
        _definition("future_exit", "exit", lambda p: _FutureExit(), lookback=1),
    ]
)


def session(
    entry: str,
    *,
    period: int = 20,
    exit_block: str = "hold",
    filters: tuple[str, ...] = (),
    timeframe: Timeframe = Timeframe.H1,
) -> StrategySession:
    spec = StrategySpec.model_validate(
        {
            "name": "probe",
            "version": 1,
            "source": "test",
            "pairs": ["EURUSD"],
            "timeframe": timeframe.value,
            "direction": "both",
            "entry": {"block": entry, "params": {"period": period}},
            "filters": [{"block": name, "params": {}} for name in filters],
            "stop": {"block": "stop", "params": {}},
            "exits": [{"block": exit_block, "params": {}}],
            "tunable": {"entry.params.period": [3, 500]},
        }
    )
    strategy = build_strategy(spec, REGISTRY)
    return StrategySession(strategy, INSTRUMENTS["EURUSD"], timeframe, registry=REGISTRY)


# --- look-ahead -----------------------------------------------------------------------------


def test_a_causal_strategy_passes_the_lookahead_check() -> None:
    result = check_lookahead(session("sma_cross"), BARS)
    assert result.name == "lookahead" and result.status == "pass"
    assert "50" in result.summary or "bars" in result.summary
    assert result.details == ()


def test_a_block_that_reads_the_next_close_fails_and_is_named() -> None:
    result = check_lookahead(session("leaky_entry"), BARS)
    assert result.status == "fail"
    assert "future" in result.summary
    assert result.details, "a failing check names the bar and the block"
    first = result.details[0]
    assert "leaky_entry" in first and "20" in first  # the bar time (2024 or later) is shown
    assert "long" in first or "short" in first


def test_an_exit_that_peeks_at_the_next_bar_fails_too() -> None:
    result = check_lookahead(session("sma_cross", exit_block="future_exit"), BARS)
    assert result.status == "fail"
    assert any("future_exit" in line for line in result.details)


def test_the_lookahead_sample_is_evenly_spaced_after_the_warmup_and_seeded() -> None:
    a = check_lookahead(session("sma_cross"), BARS, samples=30)
    b = check_lookahead(session("sma_cross"), BARS, samples=30)
    assert a == b
    assert a.status == "pass"


def test_too_little_history_is_skipped_not_passed() -> None:
    result = check_lookahead(session("sma_cross"), BARS.iloc[:40])
    assert result.status == "skipped" and "history" in result.summary


# --- warm-up --------------------------------------------------------------------------------


def test_a_strategy_with_enough_warmup_passes() -> None:
    result = check_warmup(session("sma_cross", period=20), BARS)
    assert result.name == "warmup" and result.status == "pass"


def test_a_recursive_indicator_with_an_understated_warmup_fails() -> None:
    # A 300-bar EMA that reports a lookback of 5 (warm-up 15 bars).
    result = check_warmup(_with_lookback(session("seeded_ema", period=300), 5), BARS)
    assert result.status == "fail"
    assert "warm-up is understated" in result.summary
    assert result.details and "x1" in result.details[0]


def test_a_small_disagreement_is_a_warning_not_a_failure() -> None:
    result = check_warmup(_with_lookback(session("seeded_ema", period=12), 5), BARS)
    assert result.status == "warn", result
    assert "depend on how much history" in result.summary


def test_the_failure_threshold_is_ten_percent_of_sampled_bars() -> None:
    assert pytest.approx(0.10) == WARMUP_FAIL_RATE


def test_too_little_history_skips_the_warmup_check() -> None:
    result = check_warmup(session("sma_cross"), BARS.iloc[:30])
    assert result.status == "skipped"


def test_run_consistency_checks_returns_both_in_order() -> None:
    results = run_consistency_checks(session("sma_cross"), BARS)
    assert [r.name for r in results] == ["lookahead", "warmup"]


def _with_lookback(base: StrategySession, lookback: int) -> StrategySession:
    registry = {
        name: (
            BlockDefinition(**{**definition.__dict__, "lookback": lambda p, tf: lookback})
            if name == "seeded_ema"
            else definition
        )
        for name, definition in REGISTRY.items()
    }
    return StrategySession(base.strategy, base.instrument, base.timeframe, registry=registry)


def test_the_same_recursive_indicator_with_an_honest_warmup_passes() -> None:
    result = check_warmup(_with_lookback(session("seeded_ema", period=12), 12), BARS)
    assert result.status == "pass", result


# --- review fixes -----------------------------------------------------------------------------


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_a_filter_that_vetoes_on_future_data_is_caught_reliably(seed: int) -> None:
    bars = random_walk_bars(2500, seed=seed, volatility=0.0010, freq="1h")
    result = check_lookahead(session("sma_cross", period=10, filters=("future_veto",)), bars)
    assert result.status == "fail", (seed, result)
    assert any("future_veto" in line for line in result.details)


def test_the_warmup_sample_includes_bars_where_the_raw_entry_fires() -> None:
    sess = session("sma_cross", period=10, filters=("future_veto",))
    # every signal is vetoed in the full run, so permitted signals alone would sample nothing
    from desk.strategies.domain.consistency import sample_bars

    bars = random_walk_bars(1500, seed=2, volatility=0.0010, freq="1h")
    times = sample_bars(sess, bars, None, sess.prepare(bars), 50)
    raw = sess.strategy.entry.entries(
        MarketContext(bars=bars, instrument=sess.instrument, timeframe=sess.timeframe)
    )
    fired = set(np.flatnonzero(raw.long | raw.short).tolist())
    assert len(fired & set(times)) >= 20


def test_the_warmup_rate_counts_only_bars_where_a_signal_fired() -> None:
    # Three signals in 2500 daily bars, all lost when the history is cut to the warm-up: with
    # every sampled bar as the denominator that is ~5% (a warning); of the bars with a signal
    # it is 100%.
    bars = random_walk_bars(2500, seed=4, volatility=0.005, freq="1D")
    result = check_warmup(session("scripted", period=10, timeframe=Timeframe.D1), bars)
    assert result.status == "fail", result
    assert "warm-up is understated" in result.summary


def test_the_pass_text_names_only_the_history_lengths_actually_checked() -> None:
    # 150 bars leave no room for x2 (60) or x4 (120) windows before the sampled bars... but x1 fits
    bars = random_walk_bars(120, seed=3, volatility=0.0010, freq="1h")
    result = check_warmup(session("sma_cross", period=10), bars)
    assert result.status == "pass"
    assert "x1" in result.summary and "x4" not in result.summary


def test_the_lookahead_check_needs_a_minimum_sample() -> None:
    result = check_lookahead(session("sma_cross", period=10), BARS.iloc[:40])
    assert result.status == "skipped"
    barely = check_lookahead(session("sma_cross", period=10), BARS.iloc[:45])
    assert barely.status == "skipped" and "history" in barely.summary


def test_failing_bars_are_counted_by_full_timestamp_not_by_the_hour() -> None:
    bars = random_walk_bars(2000, seed=6, volatility=0.0003, freq="15min")
    sess = session("leaky_entry")
    result = check_lookahead(sess, bars, samples=10_000)
    full = sess.prepare(bars)
    expected = int((full.long | full.short)[sess.warmup_bars :].sum())
    assert result.status == "fail"
    assert f"{expected} of " in result.summary


def test_the_checks_can_be_cancelled_between_bars() -> None:
    class Stop(Exception):
        pass

    calls = 0

    def checkpoint() -> None:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise Stop

    with pytest.raises(Stop):
        check_lookahead(session("sma_cross"), BARS, checkpoint=checkpoint)
    calls = 0
    with pytest.raises(Stop):
        check_warmup(session("sma_cross"), BARS, checkpoint=checkpoint)
