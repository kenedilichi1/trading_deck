"""The validate and backtest use cases that the CLI and the dashboard jobs share."""

import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from desk.entrypoints.runners.progress import Cancelled
from desk.entrypoints.runners.research import (
    BacktestEntry,
    BacktestRunner,
    Problem,
    Skipped,
    validate_specs,
)
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.policy_file import RiskPolicyError
from desk.shared.infrastructure.paths import REPO_ROOT
from tests.entrypoints.cli.test_research import full_store, write_spec
from tests.entrypoints.runners.recording import RecordingReporter
from tests.fake_blocks import FAKE_REGISTRY
from tests.research.application.test_backtest import policy

NOW = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "strategies" / "inbox").mkdir(parents=True)
    shutil.copytree(REPO_ROOT / "strategies" / "baselines", tmp_path / "strategies" / "baselines")
    return tmp_path


def runner(
    root: Path, *, loader: Callable[[], RiskPolicy] = lambda: policy(), reports: str = "reports"
) -> BacktestRunner:
    return BacktestRunner(
        registry_factory=lambda: FAKE_REGISTRY,
        store_factory=full_store,
        strategies_root=root / "strategies",
        reports_dir=root / reports,
        clock=lambda: NOW,
        data_source="test",
        policy_loader=loader,
    )


def test_validate_defaults_to_the_inbox_and_the_baselines(root: Path) -> None:
    write_spec(root / "strategies" / "inbox" / "mine.yaml", name="mine")
    reports = validate_specs([], registry=FAKE_REGISTRY, strategies_root=root / "strategies")
    names = sorted(r.path.name for r in reports)
    assert "mine.yaml" in names and "ema_crossover.yaml" in names and len(names) == 6


def test_a_backtest_returns_its_entries_and_reports_progress(root: Path) -> None:
    spec = write_spec(root / "strategies" / "inbox" / "mine.yaml", name="mine")
    reporter = RecordingReporter()
    outcome = runner(root).run(spec, baselines=False, reporter=reporter)
    (entry,) = outcome.events
    assert isinstance(entry, BacktestEntry) and not outcome.failed
    assert entry.markdown.is_file() and entry.json_path.is_file()
    assert entry.run.pair == "EURUSD" and entry.comparison is not None
    assert reporter.fractions[-1] == 1.0 and reporter.checks == 1


def test_baselines_run_each_pair_and_a_cancel_stops_between_steps(root: Path) -> None:
    outcome = runner(root).run(None, baselines=True)
    entries = [e for e in outcome.events if isinstance(e, BacktestEntry)]
    skipped = [e for e in outcome.events if isinstance(e, Skipped)]
    assert len(entries) + len(skipped) >= 4
    reporter = RecordingReporter(cancel_at_check=2)
    with pytest.raises(Cancelled):
        runner(root, reports="cancelled").run(None, baselines=True, reporter=reporter)
    assert len(list((root / "cancelled").glob("*.json"))) == 1  # one done, then it stopped


def test_without_a_valid_policy_nothing_runs(root: Path) -> None:
    def broken() -> RiskPolicy:
        raise RiskPolicyError("config/risk.yaml: per_trade.risk_pct is missing")

    spec = write_spec(root / "strategies" / "inbox" / "mine.yaml", name="mine")
    outcome = runner(root, loader=broken).run(spec, baselines=False)
    (problem,) = outcome.events
    assert isinstance(problem, Problem) and "risk policy" in problem.text and outcome.failed


def test_an_invalid_spec_is_a_problem_with_its_errors(root: Path) -> None:
    spec = write_spec(root / "strategies" / "inbox" / "bad.yaml", name="bad", timeframe="W9")
    outcome = runner(root).run(spec, baselines=False)
    assert outcome.failed
    assert all(isinstance(e, Problem) for e in outcome.events)
    assert "invalid spec" in outcome.events[0].text  # type: ignore[union-attr]


def test_validate_with_bars_runs_the_consistency_checks_and_a_leak_makes_a_file_invalid(
    tmp_path: Path,
) -> None:
    from desk.market_data.domain.bar import Timeframe
    from tests.bar_fixtures import random_walk_bars
    from tests.strategies.domain.test_consistency import REGISTRY

    inbox = tmp_path / "strategies" / "inbox"
    inbox.mkdir(parents=True)
    (tmp_path / "strategies" / "baselines").mkdir()
    for name, entry in (("leaky", "leaky_entry"), ("clean", "sma_cross")):
        (inbox / f"{name}.yaml").write_text(
            f"name: {name}\nversion: 1\nsource: test\npairs: [EURUSD]\ntimeframe: H1\n"
            f"direction: both\nentry: {{block: {entry}, params: {{period: 20}}}}\n"
            "stop: {block: stop, params: {}}\nexits:\n  - {block: hold, params: {}}\n"
            "tunable:\n  entry.params.period: [3, 500]\n"
        )

    class Bars:
        def read(self, symbol: str, timeframe: Timeframe, start: object = None, end: object = None):  # type: ignore[no-untyped-def]
            return random_walk_bars(2500, seed=11, volatility=0.0010, freq="1h")

    reports = validate_specs(
        [inbox], registry=REGISTRY, strategies_root=tmp_path / "strategies", bars=Bars()
    )
    by_name = {r.path.stem: r for r in reports}
    assert not by_name["leaky"].ok
    assert any("future data" in e for e in by_name["leaky"].errors)
    assert by_name["clean"].ok and len(by_name["clean"].checks) == 2
