from datetime import UTC, date, datetime
from typing import Any

import pandas as pd
import pytest

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.calendar import trade_dates
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.research.application.backtest import (
    BacktestRun,
    DataNotAvailable,
    NoBars,
    RiskAbovePolicy,
    backtest_bars,
    backtest_config,
    backtest_spec,
    compare_with_baselines,
)
from desk.research.domain.config import BacktestConfig
from desk.research.domain.engine import run_backtest
from desk.research.domain.fingerprint import bars_hash
from desk.research.domain.split import ResearchSplit
from desk.risk.domain.policy import RiskPolicy
from desk.strategies.domain.spec import InvalidSpec, StrategySpec, build_strategy
from tests.bar_fixtures import random_walk_bars
from tests.fake_blocks import FAKE_REGISTRY
from tests.risk.domain.test_policy import raw_policy
from tests.strategies.domain.test_spec import valid_raw

BARS = random_walk_bars(800, seed=7, freq="4h")


def make_spec(name: str = "candidate", fast: int = 20, **changes: Any) -> StrategySpec:
    raw = valid_raw()
    raw["name"] = name
    raw["entry"]["params"]["fast"] = fast
    raw["exits"] = [{"block": "time_stop", "params": {"bars": 6}}]
    raw.update(changes)
    return StrategySpec.model_validate(raw)


class FakeStore:
    """Returns its whole frame whatever the range, so the use case must slice it itself."""

    def __init__(
        self,
        frames: dict[tuple[str, Timeframe], pd.DataFrame],
        sources: set[str] | None = None,
    ) -> None:
        self.frames = frames
        self.stored_sources = {"dukascopy"} if sources is None else sources
        self.calls: list[tuple[str, Timeframe, datetime | None, datetime | None]] = []

    def read(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        self.calls.append((symbol, timeframe, start, end))
        return self.frames.get((symbol, timeframe), BARS.iloc[:0])

    def sources(
        self, symbol: str, start: datetime | None = None, end: datetime | None = None
    ) -> set[str]:
        return set(self.stored_sources)


def test_backtest_bars_runs_the_engine_and_records_provenance() -> None:
    spec, config = make_spec(), BacktestConfig()
    run = backtest_bars(spec, BARS, "EURUSD", FAKE_REGISTRY, config, policy=POLICY)
    direct = run_backtest(
        build_strategy(spec, FAKE_REGISTRY), BARS, INSTRUMENTS["EURUSD"], config, policy=POLICY
    )
    assert run.result.trades == direct.trades
    assert run.result.trades  # the fixture produces trades
    assert (run.spec, run.pair, run.config) == (spec, "EURUSD", config)
    assert run.data_hash == bars_hash(BARS)
    assert (run.first_bar, run.last_bar, run.bars) == (BARS.index[0], BARS.index[-1], 800)


def test_backtest_spec_reads_the_store_and_slices_start_inclusive_end_exclusive() -> None:
    store = FakeStore({("EURUSD", Timeframe.H4): BARS})
    start, end = BARS.index[100].to_pydatetime(), BARS.index[500].to_pydatetime()
    run = backtest_spec(
        make_spec(),
        store,
        FAKE_REGISTRY,
        BacktestConfig(),
        pair="EURUSD",
        start=start,
        end=end,
        policy=POLICY,
    )
    assert store.calls == [("EURUSD", Timeframe.H4, start, end)]
    assert (run.first_bar, run.last_bar, run.bars) == (BARS.index[100], BARS.index[499], 400)
    assert (run.start, run.end) == (start, end)
    assert run.data_hash == bars_hash(BARS.iloc[100:500])


def test_same_inputs_same_results() -> None:
    store = FakeStore({("EURUSD", Timeframe.H4): BARS})
    a = backtest_spec(
        make_spec(), store, FAKE_REGISTRY, BacktestConfig(), pair="EURUSD", policy=POLICY
    )
    b = backtest_spec(
        make_spec(), store, FAKE_REGISTRY, BacktestConfig(), pair="EURUSD", policy=POLICY
    )
    assert a.result.trades == b.result.trades
    assert a.result.metrics == b.result.metrics
    assert a.data_hash == b.data_hash


def test_no_bars_says_what_to_fetch() -> None:
    store = FakeStore({})
    with pytest.raises(NoBars, match=r"no EURUSD H4 bars.*Market data → Update"):
        backtest_spec(
            make_spec(), store, FAKE_REGISTRY, BacktestConfig(), pair="EURUSD", policy=POLICY
        )


def test_unknown_pair() -> None:
    with pytest.raises(KeyError, match="XAUUSD"):
        backtest_bars(make_spec(), BARS, "XAUUSD", FAKE_REGISTRY, BacktestConfig(), policy=POLICY)


def test_unmet_data_needs_are_refused_with_the_reason() -> None:
    spec = make_spec(filters=[{"block": "carry_filter", "params": {}}])
    with pytest.raises(DataNotAvailable, match="rate_differential"):
        backtest_bars(spec, BARS, "EURUSD", FAKE_REGISTRY, BacktestConfig(), policy=POLICY)


def test_invalid_spec_is_refused() -> None:
    spec = make_spec(entry={"block": "nope"})
    with pytest.raises(InvalidSpec):
        backtest_bars(spec, BARS, "EURUSD", FAKE_REGISTRY, BacktestConfig(), policy=POLICY)


# --- comparison with the baselines -------------------------------------------------------


def test_compares_with_the_best_matching_baseline_on_the_same_bars() -> None:
    config = BacktestConfig()
    candidate = backtest_bars(
        make_spec(fast=20), BARS, "EURUSD", FAKE_REGISTRY, config, policy=POLICY
    )
    baselines = [
        make_spec("base_a", fast=10),
        make_spec("base_b", fast=30),
        make_spec("other_tf", fast=5, timeframe="D1"),
        make_spec("other_pair", fast=5, pairs=["GBPUSD"]),
        make_spec("needs_rates", fast=5, filters=[{"block": "carry_filter", "params": {}}]),
        make_spec("candidate", fast=5),  # the candidate itself, when it is a baseline
    ]
    comparison = compare_with_baselines(
        candidate, BARS, baselines, FAKE_REGISTRY, config, policy=POLICY
    )

    nets = {
        name: backtest_bars(
            make_spec(name, fast=f), BARS, "EURUSD", FAKE_REGISTRY, config, policy=POLICY
        ).result.metrics.net_pnl
        for name, f in (("base_a", 10), ("base_b", 30))
    }
    best = max(nets, key=lambda n: nets[n])
    assert comparison.baseline == best
    assert comparison.baseline_net_pnl == pytest.approx(nets[best])
    assert comparison.candidate_net_pnl == pytest.approx(candidate.result.metrics.net_pnl)
    assert comparison.beats == (candidate.result.metrics.net_pnl > nets[best])
    word = "BEATS" if comparison.beats else "does NOT beat"
    assert comparison.verdict.startswith(
        f"candidate {word} the best baseline, {best}, on EURUSD H4"
    )


def test_verdict_wording() -> None:
    config = BacktestConfig()
    candidate = backtest_bars(make_spec(), BARS, "EURUSD", FAKE_REGISTRY, config, policy=POLICY)
    none = compare_with_baselines(candidate, BARS, [], FAKE_REGISTRY, config, policy=POLICY)
    assert (none.baseline, none.beats) == (None, None)
    assert none.verdict == "no baseline on EURUSD H4 to compare with (none on this timeframe)"


# --- the risk policy ------------------------------------------------------------------------


def policy(
    risk_pct: str = "0.5",
    max_risk_pct: str = "1.0",
    loss_limits: dict[str, str] | None = None,
) -> RiskPolicy:
    raw = raw_policy()
    if loss_limits is not None:
        raw["loss_limits"] = loss_limits
    raw["per_trade"].update(risk_pct=risk_pct, max_risk_pct=max_risk_pct)
    raw["exposure"]["max_risk_per_currency_pct"] = max_risk_pct
    return RiskPolicy.model_validate(raw)


POLICY = policy()


def test_the_backtest_config_takes_its_risk_from_the_risk_policy() -> None:
    config = backtest_config(policy(risk_pct="0.25"))
    assert config.risk_pct == 0.25
    assert config == BacktestConfig(risk_pct=0.25)  # everything else at the defaults


def test_the_use_case_refuses_risk_above_the_policy_ceiling() -> None:
    config = BacktestConfig(risk_pct=1.5)
    with pytest.raises(RiskAbovePolicy, match=r"1\.5% .*max_risk_pct 1\.0%"):
        backtest_bars(make_spec(), BARS, "EURUSD", FAKE_REGISTRY, config, policy=policy())


def test_risk_at_the_policy_ceiling_is_allowed() -> None:
    config = BacktestConfig(risk_pct=1.0)
    run = backtest_bars(make_spec(), BARS, "EURUSD", FAKE_REGISTRY, config, policy=policy())
    assert run.config.risk_pct == 1.0


def test_backtest_spec_refuses_risk_above_the_policy_ceiling() -> None:
    spec = make_spec()
    store = FakeStore({("EURUSD", spec.timeframe): BARS})
    with pytest.raises(RiskAbovePolicy, match="max_risk_pct"):
        backtest_spec(
            spec,
            store,
            FAKE_REGISTRY,
            BacktestConfig(risk_pct=1.5),
            pair="EURUSD",
            policy=policy(),
        )
    assert store.calls == []  # refused before any data is read


def test_compare_with_baselines_refuses_risk_above_the_policy_ceiling() -> None:
    config = BacktestConfig(risk_pct=1.0)
    candidate = backtest_bars(make_spec(), BARS, "EURUSD", FAKE_REGISTRY, config, policy=policy())
    with pytest.raises(RiskAbovePolicy, match="max_risk_pct"):
        compare_with_baselines(
            candidate,
            BARS,
            [make_spec("base", fast=10)],
            FAKE_REGISTRY,
            BacktestConfig(risk_pct=1.5),
            policy=policy(),
        )


def test_every_entry_point_needs_a_policy() -> None:
    config = BacktestConfig()
    with pytest.raises(TypeError, match="policy"):
        backtest_bars(make_spec(), BARS, "EURUSD", FAKE_REGISTRY, config)  # type: ignore[call-arg]


# --- missing data ---------------------------------------------------------------------------


def without_trade_date(bars: pd.DataFrame, day: str) -> pd.DataFrame:
    keep = trade_dates(pd.DatetimeIndex(bars.index)) != pd.Timestamp(day)
    return bars.loc[keep]


def test_trade_dates_without_bars_are_reported_with_the_data_source() -> None:
    gappy = without_trade_date(BARS, "2024-01-10")
    run = backtest_bars(
        make_spec(),
        gappy,
        "EURUSD",
        FAKE_REGISTRY,
        BacktestConfig(),
        data_source="test store",
        policy=POLICY,
    )
    assert run.missing_days == (date(2024, 1, 10),)
    assert run.data_source == "test store"


def test_missing_days_are_counted_over_the_range_asked_for() -> None:
    # Bars from 2024-01-01 only; asking from 2023-12-27 (a Wednesday) finds Thursday's and
    # Friday's sessions before the data starts, and nothing at the weekend.
    store = FakeStore({("EURUSD", Timeframe.H4): BARS})
    start = datetime(2023, 12, 27, tzinfo=UTC)
    run = backtest_spec(
        make_spec(),
        store,
        FAKE_REGISTRY,
        BacktestConfig(),
        pair="EURUSD",
        start=start,
        policy=POLICY,
    )
    assert run.missing_days == (date(2023, 12, 28), date(2023, 12, 29))
    assert run.data_source == "dukascopy"  # labelled from the store's source records


def test_complete_data_has_no_missing_days() -> None:
    run = backtest_bars(make_spec(), BARS, "EURUSD", FAKE_REGISTRY, BacktestConfig(), policy=POLICY)
    assert run.missing_days == ()


def test_period_is_reported_in_utc() -> None:
    run = backtest_bars(make_spec(), BARS, "EURUSD", FAKE_REGISTRY, BacktestConfig(), policy=POLICY)
    assert run.first_bar.tzinfo is not None
    assert run.first_bar == datetime(2024, 1, 1, tzinfo=UTC)


def _run_with_sources(sources: set[str]) -> BacktestRun:
    spec = make_spec()
    store = FakeStore({("EURUSD", spec.timeframe): BARS}, sources=sources)
    return backtest_spec(spec, store, FAKE_REGISTRY, BacktestConfig(), pair="EURUSD", policy=POLICY)


def test_run_is_labelled_with_the_stored_data_sources() -> None:
    run = _run_with_sources({"dukascopy", "csv"})
    assert run.data_source == "csv, dukascopy"


def test_real_bid_ask_data_gives_no_cost_warning() -> None:
    run = _run_with_sources({"dukascopy"})
    assert run.data_warning is None or "assumed" not in run.data_warning


@pytest.mark.parametrize("source", ["csv with assumed spread", "unknown"])
def test_assumed_or_unknown_costs_are_warned_about(source: str) -> None:
    run = _run_with_sources({"dukascopy", source})
    assert run.data_warning is not None
    assert "costs" in run.data_warning and source in run.data_warning


def test_locked_test_overlap_is_warned_about() -> None:
    split = ResearchSplit(
        data_start=date(2015, 1, 1),
        train_start=date(2016, 1, 1),
        train_end=date(2023, 12, 31),
        locked_test_start=date(2024, 1, 1),
        locked_test_end=date(2025, 12, 31),
    )
    run = backtest_bars(
        make_spec(),
        BARS,
        "EURUSD",
        FAKE_REGISTRY,
        BacktestConfig(),
        policy=POLICY,
        research_split=split,
    )
    assert run.data_warning is not None
    assert "locked test" in run.data_warning and "2024-01-01" in run.data_warning


# --- the policy's loss limits ---------------------------------------------------------------

TIGHT = policy(loss_limits={"daily_pct": "0.2", "weekly_pct": "0.5", "max_drawdown_pct": "1"})


def test_backtest_bars_applies_the_policys_loss_limits() -> None:
    run = backtest_bars(make_spec(), BARS, "EURUSD", FAKE_REGISTRY, BacktestConfig(), policy=TIGHT)
    reasons = {s.reason for s in run.result.skipped}
    assert reasons & {"daily_limit", "weekly_limit", "kill_switch"}
    assert {b.limit for b in run.result.breaches} == {"daily", "weekly", "drawdown"}
    direct = run_backtest(
        build_strategy(make_spec(), FAKE_REGISTRY),
        BARS,
        INSTRUMENTS["EURUSD"],
        BacktestConfig(),
        policy=TIGHT,
    )
    assert run.result.trades == direct.trades


def test_the_run_warns_in_one_line_when_a_limit_was_hit() -> None:
    run = backtest_bars(make_spec(), BARS, "EURUSD", FAKE_REGISTRY, BacktestConfig(), policy=TIGHT)
    warning = run.limit_warning
    assert warning is not None
    assert "\n" not in warning
    assert warning.startswith("loss limits hit:")
    assert "daily" in warning
    assert "drawdown (kill switch)" in warning


def test_no_limit_warning_when_none_was_hit() -> None:
    wide = policy(loss_limits={"daily_pct": "50", "weekly_pct": "60", "max_drawdown_pct": "90"})
    run = backtest_bars(make_spec(), BARS, "EURUSD", FAKE_REGISTRY, BacktestConfig(), policy=wide)
    assert run.result.breaches == ()
    assert run.limit_warning is None
