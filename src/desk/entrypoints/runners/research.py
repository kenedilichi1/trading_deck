"""The use cases behind `desk strategy validate`, `desk backtest` and the dashboard's
strategy_validate and backtest jobs.

A backtest returns an ordered list of events (a finished run, a skipped baseline, a problem)
instead of printing, so the CLI prints them in order and a job keeps them as its result.
Backtests take their risk per trade from the owner's risk policy and refuse to run without a
valid one.
"""

import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd

from desk.entrypoints.runners.progress import SILENT, Reporter, RunFailed
from desk.intelligence.application.rate_series import align_rate_differential
from desk.intelligence.domain.macro import RateObservation
from desk.intelligence.infrastructure.sqlite_store import SqliteIntelligenceStore
from desk.market_data.domain.instrument import get_instrument
from desk.research.application.backtest import (
    BacktestRun,
    BaselineComparison,
    DataNotAvailable,
    NoBars,
    RiskAbovePolicy,
    backtest_bars,
    backtest_config,
    compare_with_baselines,
    read_bars,
    stored_sources,
)
from desk.research.application.ports import BarReader
from desk.research.application.trials import TrialRecorder
from desk.research.domain.split import ResearchSplit
from desk.research.infrastructure.report import write_report
from desk.research.infrastructure.split_file import load_research_split
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.policy_file import RiskPolicyError
from desk.shared.infrastructure.database import connect, migrate
from desk.strategies.application.consistency_checks import with_consistency_checks
from desk.strategies.application.ports import BarReader as StoredBars
from desk.strategies.application.ports import SpecFileError, SpecFiles
from desk.strategies.application.validate_inbox import FileReport, validate_files
from desk.strategies.domain.blocks.base import BlockDefinition, FloatArray
from desk.strategies.domain.spec import SpecReport, StrategySpec, validate_spec
from desk.strategies.infrastructure.spec_file import YamlSpecFiles

Registry = Mapping[str, BlockDefinition]


def validate_specs(
    paths: Sequence[Path],
    *,
    registry: Registry,
    strategies_root: Path,
    files: SpecFiles | None = None,
    bars: StoredBars | None = None,
    now: datetime | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> list[FileReport]:
    """Validate spec files; with no paths, strategies/inbox and strategies/baselines. With
    `bars`, each valid spec also gets the look-ahead and warm-up checks on its stored bars."""
    baselines = strategies_root / "baselines"
    chosen = list(paths) or [strategies_root / "inbox", baselines]
    reports = validate_files(chosen, files or YamlSpecFiles(), registry, baselines)
    if bars is None:
        return reports
    return [
        with_consistency_checks(report, bars, registry, now=now, checkpoint=checkpoint)
        for report in reports
    ]


@dataclass(frozen=True)
class BacktestEntry:
    """One finished backtest, with the report files written for it."""

    run: BacktestRun
    comparison: BaselineComparison | None
    markdown: Path
    json_path: Path


@dataclass(frozen=True)
class Skipped:
    """A baseline that was not run, and why (printed to stdout, not an error)."""

    text: str


@dataclass(frozen=True)
class Problem:
    """One line of an error message (printed to stderr)."""

    text: str


BacktestEvent = BacktestEntry | Skipped | Problem


@dataclass(frozen=True)
class BacktestOutcome:
    events: tuple[BacktestEvent, ...] = field(default_factory=tuple)
    failed: bool = False


@dataclass(frozen=True)
class _Task:
    spec: StrategySpec
    pair: str
    baselines: Sequence[StrategySpec] | None  # None: a baseline run, not compared


class BacktestRunner:
    def __init__(
        self,
        *,
        registry_factory: Callable[[], Registry],
        store_factory: Callable[[], BarReader],
        strategies_root: Path,
        reports_dir: Path,
        clock: Callable[[], datetime],
        data_source: str | None,
        policy_loader: Callable[[], RiskPolicy],
        trials: TrialRecorder | None = None,
    ) -> None:
        self._trials = trials
        self._registry_factory = registry_factory
        self._store_factory = store_factory
        self._baselines = strategies_root / "baselines"
        self._reports_dir = reports_dir
        self._clock = clock
        self._data_source = data_source
        self._policy_loader = policy_loader
        self._files = YamlSpecFiles()

    def run(
        self,
        spec: Path | None,
        *,
        baselines: bool,
        pair: str | None = None,
        start: date | None = None,
        end: date | None = None,
        intelligence_db: Path | None = None,
        reporter: Reporter = SILENT,
    ) -> BacktestOutcome:
        """Backtest `spec` on its pairs (or `pair`), or every baseline. `end` is included.
        Raises Cancelled, between two backtests, if the reporter says so."""
        if (spec is None) == (not baselines):
            raise ValueError("give either a spec or baselines, not both or neither")
        try:
            policy = self._policy_loader()
        except RiskPolicyError as e:
            problem = Problem(f"cannot backtest without a valid risk policy: {e}")
            return BacktestOutcome((problem,), failed=True)
        first = _day_start(start)
        last = None if end is None else _day_start(end + timedelta(days=1))
        rates: tuple[RateObservation, ...] = ()
        if intelligence_db is not None:
            try:
                rates = _load_rates(intelligence_db, last)
            except RunFailed as e:
                return BacktestOutcome(tuple(Problem(line) for line in e.lines), failed=True)
        rate_ccys = frozenset(obs.currency.strip().upper() for obs in rates)
        registry = self._registry_factory()
        plan = (
            self._plan_baselines(registry, pair, rate_ccys=rate_ccys)
            if spec is None
            else self._plan_one(spec, registry, pair, rate_ccys=rate_ccys)
        )
        total = sum(isinstance(item, _Task) for item in plan) or 1
        events: list[BacktestEvent] = []
        failed = False
        done = 0
        for item in plan:
            if not isinstance(item, _Task):
                events.append(item)
                failed |= isinstance(item, Problem)
                continue
            reporter.checkpoint()
            reporter.log(f"backtest {item.spec.name} {item.pair}")
            result = self._run_one(
                policy, item, first, last, registry, rates=rates, rate_ccys=rate_ccys
            )
            events.extend(result)
            failed |= any(isinstance(e, Problem) for e in result)
            done += 1
            reporter.progress(done / total)
        if not any(isinstance(item, _Task) for item in plan):
            reporter.progress(1.0)
        return BacktestOutcome(tuple(events), failed)

    # --- planning: what to run, with the problems found while loading ------------------------

    def _plan_one(
        self,
        path: Path,
        registry: Registry,
        pair: str | None,
        *,
        rate_ccys: frozenset[str] = frozenset(),
    ) -> list[_Task | BacktestEvent]:
        report, problems = self._load(path, registry)
        if report is None or report.spec is None:
            return list(problems)
        compare = self._baseline_specs(registry)
        pairs = [pair] if pair else list(report.spec.pairs)
        plan: list[_Task | BacktestEvent] = []
        for p in pairs:
            unmet = _remaining_unmet(report, has_rates=_has_pair_rates(p, rate_ccys))
            if unmet:
                plan.append(Problem(f"{path}: not run: {_unmet_reason(unmet)}"))
            else:
                plan.append(_Task(report.spec, p, compare))
        return plan

    def _plan_baselines(
        self,
        registry: Registry,
        pair: str | None,
        *,
        rate_ccys: frozenset[str] = frozenset(),
    ) -> list[_Task | BacktestEvent]:
        plan: list[_Task | BacktestEvent] = []
        for path in self._files.find([self._baselines]):
            report, problems = self._load(path, registry)
            if report is None or report.spec is None:
                plan.extend(problems)
                continue
            pairs = [pair] if pair else list(report.spec.pairs)
            for p in pairs:
                unmet = _remaining_unmet(report, has_rates=_has_pair_rates(p, rate_ccys))
                if unmet:
                    plan.append(Skipped(f"SKIPPED {report.spec.name}: {_unmet_reason(unmet)}"))
                else:
                    plan.append(_Task(report.spec, p, None))
        return plan

    # --- one backtest ------------------------------------------------------------------------

    def _run_one(
        self,
        policy: RiskPolicy,
        task: _Task,
        start: datetime | None,
        end: datetime | None,
        registry: Registry,
        *,
        rates: Sequence[RateObservation] = (),
        rate_ccys: frozenset[str] = frozenset(),
    ) -> list[BacktestEvent]:
        spec, pair = task.spec, task.pair
        config = backtest_config(policy)
        try:
            store = self._store_factory()
            bars = read_bars(store, pair, spec, start, end)
            rate_diff: FloatArray | None = None
            if rates and _has_pair_rates(pair, rate_ccys):
                instrument = get_instrument(pair)
                rate_diff = align_rate_differential(
                    pd.DatetimeIndex(bars.index), rates, instrument.base, instrument.quote
                )
            run = backtest_bars(
                spec,
                bars,
                pair,
                registry,
                config,
                start=start,
                end=end,
                data_source=self._data_source or stored_sources(store, pair, start, end),
                policy=policy,
                research_split=self._research_split(),
                rate_differential=rate_diff,
            )
            comparison = (
                None
                if task.baselines is None
                else compare_with_baselines(
                    run,
                    bars,
                    task.baselines,
                    registry,
                    config,
                    policy=policy,
                    rate_differential=rate_diff,
                    on_run=self._record_baseline,
                )
            )
        except (NoBars, DataNotAvailable, RiskAbovePolicy, KeyError) as e:
            return [Problem(f"{spec.name} {pair}: {e}")]
        if self._trials is not None:
            self._trials.backtest(run, "baseline" if task.baselines is None else "backtest")
        md, js = write_report(run, comparison, self._reports_dir, self._clock())
        return [BacktestEntry(run, comparison, md, js)]

    def _record_baseline(self, run: BacktestRun) -> None:
        if self._trials is not None:
            self._trials.backtest(run, "baseline")

    def _research_split(self) -> ResearchSplit | None:
        return load_research_split()

    def _load(self, path: Path, registry: Registry) -> tuple[SpecReport | None, list[Problem]]:
        """The validation report of a spec file, or None and the problems if it can't be read
        or isn't valid."""
        try:
            raw = self._files.load(path)
        except SpecFileError as e:
            return None, [Problem(str(e))]
        report = validate_spec(raw, registry)
        if not report.ok:
            lines = [Problem(f"{path}: invalid spec")]
            lines.extend(Problem(f"  error: {error}") for error in report.errors)
            return None, lines
        return report, []

    def _baseline_specs(self, registry: Registry) -> list[StrategySpec]:
        specs = []
        for path in self._files.find([self._baselines]):
            try:
                report = validate_spec(self._files.load(path), registry)
            except SpecFileError:
                continue
            if report.spec is not None:
                specs.append(report.spec)
        return specs


def _day_start(day: date | None) -> datetime | None:
    return None if day is None else datetime(day.year, day.month, day.day, tzinfo=UTC)


def _load_rates(db_path: Path, end: datetime | None) -> tuple[RateObservation, ...]:
    if not db_path.is_file():
        raise RunFailed(f"intelligence database not found: {db_path}")
    cutoff = end if end is not None else datetime(9999, 12, 31, tzinfo=UTC)
    conn = None
    try:
        conn = connect(db_path)
        migrate(conn)
        return SqliteIntelligenceStore(conn).rates_up_to(cutoff)
    except (sqlite3.Error, OSError) as e:
        raise RunFailed(f"cannot read intelligence database {db_path}: {e}") from e
    finally:
        if conn is not None:
            conn.close()


def _has_pair_rates(pair: str, rate_ccys: frozenset[str]) -> bool:
    try:
        instrument = get_instrument(pair)
    except KeyError:
        return False
    return instrument.base in rate_ccys and instrument.quote in rate_ccys


def _remaining_unmet(report: SpecReport, *, has_rates: bool) -> tuple[str, ...]:
    return tuple(u for u in report.unmet_data if not (u == "rate_differential" and has_rates))


def _unmet_reason(unmet: Sequence[str]) -> str:
    needs = ", ".join(unmet)
    return f"needs {needs} data, which is not available yet (M4)"
