"""The consistency checks added to a spec's validation report."""

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.bars import empty_bars
from desk.strategies.application.consistency_checks import NO_BARS_HINT, with_consistency_checks
from desk.strategies.application.validate_inbox import FileReport, validate_files
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.consistency import ConsistencyCheck
from desk.strategies.domain.spec import SpecReport
from desk.strategies.infrastructure.spec_file import YamlSpecFiles
from tests.bar_fixtures import random_walk_bars
from tests.strategies.domain.test_consistency import REGISTRY as PROBE_REGISTRY
from tests.strategies.domain.test_consistency import session

ROOT = Path(__file__).resolve().parents[3] / "strategies"


class Store:
    def __init__(self, frames: dict[tuple[str, Timeframe], pd.DataFrame]) -> None:
        self.frames = frames
        self.asked: list[tuple[str, Timeframe]] = []

    def read(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        self.asked.append((symbol, timeframe))
        return self.frames.get((symbol, timeframe), empty_bars())


def _report(name: str, registry: Mapping[str, BlockDefinition] = BLOCKS) -> FileReport:
    (report,) = validate_files(
        [ROOT / "baselines" / f"{name}.yaml"], YamlSpecFiles(), registry, ROOT / "baselines"
    )
    return report


def test_a_valid_spec_gets_both_checks_run_on_its_first_pair_with_bars() -> None:
    bars = random_walk_bars(3000, seed=3, volatility=0.0010, freq="4h")
    store = Store({("EURUSD", Timeframe.H4): bars})
    checked = with_consistency_checks(_report("ema_crossover"), store, BLOCKS)
    assert [c.name for c in checked.checks] == ["lookahead", "warmup"]
    assert checked.checked_on is not None and "EURUSD H4" in checked.checked_on
    assert all(c.status in ("pass", "warn") for c in checked.checks), checked.checks
    assert checked.ok


def test_a_spec_with_no_stored_bars_is_skipped_with_a_dashboard_pointer() -> None:
    checked = with_consistency_checks(_report("ema_crossover"), Store({}), BLOCKS)
    assert [c.status for c in checked.checks] == ["skipped", "skipped"]
    assert NO_BARS_HINT in checked.checks[0].summary
    assert "Market data" in NO_BARS_HINT
    assert checked.ok  # not run is not failed


def test_a_spec_needing_rate_data_is_skipped_not_run_on_made_up_rates() -> None:
    bars = random_walk_bars(500, seed=3, freq="1D")
    store = Store({("EURUSD", Timeframe.D1): bars, ("GBPUSD", Timeframe.D1): bars})
    checked = with_consistency_checks(_report("daily_trend_carry"), store, BLOCKS)
    assert [c.status for c in checked.checks] == ["skipped", "skipped"]
    assert "rate" in checked.checks[0].summary.lower()


def test_an_invalid_spec_is_left_alone() -> None:
    report = FileReport(path=Path("x.yaml"), report=SpecReport(spec=None, errors=("bad",)))
    assert with_consistency_checks(report, Store({}), BLOCKS) == report


def test_a_failing_lookahead_check_makes_the_file_invalid_and_says_why() -> None:
    probe = session("leaky_entry")
    report = FileReport(
        path=Path("leaky.yaml"),
        report=SpecReport(spec=probe.strategy.spec),
    )
    bars = random_walk_bars(2500, seed=11, volatility=0.0010, freq="1h")
    checked = with_consistency_checks(
        report, Store({("EURUSD", Timeframe.H1): bars}), PROBE_REGISTRY
    )
    assert checked.checks[0].status == "fail"
    assert not checked.ok
    assert any("future data" in e for e in checked.errors)


def test_check_statuses_reach_the_report_as_errors_and_warnings() -> None:
    checks = (
        ConsistencyCheck("lookahead", "pass", "fine"),
        ConsistencyCheck("warmup", "warn", "slightly short"),
    )
    base = _report("ema_crossover")
    warned = replace(base, checks=checks)
    assert warned.ok and warned.warnings == ("warmup check: slightly short",)
    failed = replace(base, checks=(*checks, ConsistencyCheck("warmup", "fail", "too short")))
    assert not failed.ok and failed.errors == ("warmup check failed: too short",)
    skipped = replace(base, checks=(ConsistencyCheck("warmup", "skipped", "no bars"),))
    assert skipped.ok and skipped.errors == () and skipped.warnings == ()


def test_a_bar_file_that_cannot_be_read_is_skipped_with_a_hint_and_the_next_pair_is_tried() -> None:
    bars = random_walk_bars(3000, seed=3, volatility=0.0010, freq="4h")

    class Flaky(Store):
        def read(
            self,
            symbol: str,
            timeframe: Timeframe,
            start: datetime | None = None,
            end: datetime | None = None,
        ) -> pd.DataFrame:
            if symbol == "EURUSD":
                raise OSError("corrupt parquet file")
            return super().read(symbol, timeframe)

    report = _report("ema_crossover")
    spec = report.report.spec
    assert spec is not None
    two = replace(
        report,
        report=replace(report.report, spec=spec.model_copy(update={"pairs": ("EURUSD", "GBPUSD")})),
    )
    checked = with_consistency_checks(two, Flaky({("GBPUSD", Timeframe.H4): bars}), BLOCKS)
    assert checked.checked_on is not None and "GBPUSD H4" in checked.checked_on

    only_bad = with_consistency_checks(report, Flaky({}), BLOCKS)
    assert [c.status for c in only_bad.checks] == ["skipped", "skipped"]
    assert "EURUSD" in only_bad.checks[0].summary and "Market data" in only_bad.checks[0].summary
    assert only_bad.ok


def test_the_result_records_when_the_checks_ran_and_passes_the_checkpoint_on() -> None:
    bars = random_walk_bars(3000, seed=3, volatility=0.0010, freq="4h")
    when = datetime(2025, 5, 6, tzinfo=UTC)
    beats = []
    checked = with_consistency_checks(
        _report("ema_crossover"),
        Store({("EURUSD", Timeframe.H4): bars}),
        BLOCKS,
        now=when,
        checkpoint=lambda: beats.append(1),
    )
    assert checked.checked_at == when and len(beats) > 20
    skipped = with_consistency_checks(_report("ema_crossover"), Store({}), BLOCKS, now=when)
    assert skipped.checked_at is None  # nothing ran


def test_a_cancel_raised_by_the_checkpoint_is_not_swallowed_as_a_crashed_strategy() -> None:
    class Cancel(Exception):
        pass

    def checkpoint() -> None:
        raise Cancel

    bars = random_walk_bars(3000, seed=3, volatility=0.0010, freq="4h")
    with pytest.raises(Cancel):
        with_consistency_checks(
            _report("ema_crossover"),
            Store({("EURUSD", Timeframe.H4): bars}),
            BLOCKS,
            checkpoint=checkpoint,
        )
