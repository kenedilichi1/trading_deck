"""CLI module for `desk strategy validate` and `desk backtest`.

cli.py calls `register(commands, registry_factory, store_factory)`; the factories are only
called when a command needs them, so validating specs never opens the bar store. Backtests
take their risk per trade from the owner's risk policy (config/risk.yaml) and refuse to run
without a valid one.
"""

import argparse
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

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
from desk.research.infrastructure.report import REPORTS_DIR, write_report
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.policy_file import RiskPolicyError, load_risk_policy
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.application.ports import SpecFileError
from desk.strategies.application.validate_inbox import FileReport, validate_files
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.domain.spec import SpecReport, StrategySpec, validate_spec
from desk.strategies.infrastructure.spec_file import YamlSpecFiles

RegistryFactory = Callable[[], Mapping[str, BlockDefinition]]
StoreFactory = Callable[[], BarReader]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def register(
    subparsers: Any,  # argparse's _SubParsersAction, which has no public type
    registry_factory: RegistryFactory,
    store_factory: StoreFactory,
    *,
    strategies_root: Path = REPO_ROOT / "strategies",
    reports_dir: Path = REPORTS_DIR,
    clock: Callable[[], datetime] = _utc_now,
    data_source: str | None = None,
    policy_loader: Callable[[], RiskPolicy] = load_risk_policy,
) -> None:
    cli = _ResearchCli(
        registry_factory,
        store_factory,
        strategies_root,
        reports_dir,
        clock,
        data_source,
        policy_loader,
    )

    strategy = subparsers.add_parser("strategy", help="strategy specs")
    strategy_commands = strategy.add_subparsers(required=True)
    validate = strategy_commands.add_parser(
        "validate", help="check spec files (default: strategies/inbox and strategies/baselines)"
    )
    validate.add_argument("paths", nargs="*", type=Path, metavar="PATH")
    validate.set_defaults(handler=cli.validate)

    backtest = subparsers.add_parser(
        "backtest", help="backtest a spec, or every baseline, net of costs"
    )
    backtest.add_argument("spec", nargs="?", type=Path, metavar="SPEC.yaml")
    backtest.add_argument("--baselines", action="store_true", help="backtest every baseline")
    backtest.add_argument("--start", type=date.fromisoformat, help="first UTC day (YYYY-MM-DD)")
    backtest.add_argument(
        "--end", type=date.fromisoformat, help="last UTC day, included (YYYY-MM-DD)"
    )
    backtest.add_argument("--pair", help="run on this pair instead of the spec's pairs")
    backtest.set_defaults(handler=cli.backtest, parser=backtest)


class _ResearchCli:
    def __init__(
        self,
        registry_factory: RegistryFactory,
        store_factory: StoreFactory,
        strategies_root: Path,
        reports_dir: Path,
        clock: Callable[[], datetime],
        data_source: str | None,
        policy_loader: Callable[[], RiskPolicy],
    ) -> None:
        self.registry_factory = registry_factory
        self.store_factory = store_factory
        self.inbox = strategies_root / "inbox"
        self.baselines = strategies_root / "baselines"
        self.reports_dir = reports_dir
        self.clock = clock
        self.data_source = data_source
        self.policy_loader = policy_loader
        self.files = YamlSpecFiles()

    # --- strategy validate --------------------------------------------------------------

    def validate(self, args: argparse.Namespace) -> int:
        paths = args.paths or [self.inbox, self.baselines]
        reports = validate_files(paths, self.files, self.registry_factory(), self.baselines)
        if not reports:
            print("no spec files found")
            return 0
        for report in reports:
            _print_file_report(report)
        invalid = sum(not r.ok for r in reports)
        print(f"\n{len(reports)} files: {len(reports) - invalid} ok, {invalid} invalid")
        return 1 if invalid else 0

    # --- backtest -----------------------------------------------------------------------

    def backtest(self, args: argparse.Namespace) -> int:
        if (args.spec is None) == (not args.baselines):
            args.parser.error("give either SPEC.yaml or --baselines, not both or neither")
        start = _day_start(args.start)
        end = _day_start(args.end + timedelta(days=1)) if args.end else None
        try:
            policy = self.policy_loader()
        except RiskPolicyError as e:
            _err(f"cannot backtest without a valid risk policy: {e}")
            return 1
        if args.baselines:
            return self._backtest_baselines(policy, args.pair, start, end)
        return self._backtest_one(policy, args.spec, args.pair, start, end)

    def _backtest_one(
        self,
        policy: RiskPolicy,
        path: Path,
        pair: str | None,
        start: datetime | None,
        end: datetime | None,
    ) -> int:
        registry = self.registry_factory()
        report = self._load(path, registry)
        if report is None or report.spec is None:
            return 1
        spec = report.spec
        if report.unmet_data:
            _err(f"{path}: not run: {_unmet_reason(report)}")
            return 1
        baselines = self._baseline_specs(registry)
        code = 0
        for p in [pair] if pair else spec.pairs:
            code |= self._run(policy, spec, p, start, end, registry, baselines)
        return code

    def _backtest_baselines(
        self, policy: RiskPolicy, pair: str | None, start: datetime | None, end: datetime | None
    ) -> int:
        registry = self.registry_factory()
        code = 0
        for path in self.files.find([self.baselines]):
            report = self._load(path, registry)
            if report is None or report.spec is None:
                code = 1
                continue
            if report.unmet_data:
                print(f"SKIPPED {report.spec.name}: {_unmet_reason(report)}")
                continue
            for p in [pair] if pair else report.spec.pairs:
                code |= self._run(policy, report.spec, p, start, end, registry, None)
        return code

    def _run(
        self,
        policy: RiskPolicy,
        spec: StrategySpec,
        pair: str,
        start: datetime | None,
        end: datetime | None,
        registry: Mapping[str, BlockDefinition],
        baselines: Sequence[StrategySpec] | None,
    ) -> int:
        """Backtest one pair; compare with `baselines` unless None (baseline runs)."""
        config = backtest_config(policy)
        try:
            store = self.store_factory()
            bars = read_bars(store, pair, spec, start, end)
            run = backtest_bars(
                spec,
                bars,
                pair,
                registry,
                config,
                start=start,
                end=end,
                data_source=self.data_source or stored_sources(store, pair, start, end),
                policy=policy,
            )
            comparison = (
                None
                if baselines is None
                else compare_with_baselines(run, bars, baselines, registry, config, policy=policy)
            )
        except (NoBars, DataNotAvailable, RiskAbovePolicy, KeyError) as e:
            _err(f"{spec.name} {pair}: {e}")
            return 1
        md, _ = write_report(run, comparison, self.reports_dir, self.clock())
        _print_run(run, comparison, md)
        return 0

    def _load(self, path: Path, registry: Mapping[str, BlockDefinition]) -> SpecReport | None:
        """The validation report of a spec file; prints the problems and returns None if it
        can't be read or isn't valid."""
        try:
            raw = self.files.load(path)
        except SpecFileError as e:
            _err(str(e))
            return None
        report = validate_spec(raw, registry)
        if not report.ok:
            _err(f"{path}: invalid spec")
            for error in report.errors:
                _err(f"  error: {error}")
            return None
        return report

    def _baseline_specs(self, registry: Mapping[str, BlockDefinition]) -> list[StrategySpec]:
        specs = []
        for path in self.files.find([self.baselines]):
            try:
                report = validate_spec(self.files.load(path), registry)
            except SpecFileError:
                continue
            if report.spec is not None:
                specs.append(report.spec)
        return specs


def _day_start(day: date | None) -> datetime | None:
    return None if day is None else datetime(day.year, day.month, day.day, tzinfo=UTC)


def _unmet_reason(report: SpecReport) -> str:
    needs = ", ".join(report.unmet_data)
    return f"needs {needs} data, which is not available yet (M4)"


def _err(message: str) -> None:
    print(message, file=sys.stderr)


def _print_file_report(report: FileReport) -> None:
    print(f"{'OK' if report.ok else 'INVALID':<8} {report.path}")
    for error in report.errors:
        print(f"  error: {error}")
    for warning in report.warnings:
        print(f"  warning: {warning}")
    if report.missing_blocks:
        print(f"  missing blocks: {'; '.join(report.missing_blocks)}")
    for line in report.baseline_lines():
        print(f"  baseline to beat: {line}")


def _print_run(run: BacktestRun, comparison: BaselineComparison | None, report: Path) -> None:
    m = run.result.metrics
    ccy = run.config.account_currency
    pf = "n/a" if m.profit_factor is None else f"{m.profit_factor:.2f}"
    print(
        f"{run.spec.name} {run.pair} {run.spec.timeframe}"
        f"  {run.first_bar:%Y-%m-%d} to {run.last_bar:%Y-%m-%d} ({run.bars:,} bars, net of costs)"
    )
    print(
        f"  net P&L {m.net_pnl:,.2f} {ccy} ({m.return_pct:.2f}%)  CAGR {m.cagr_pct:.2f}%"
        f"  max DD {m.max_drawdown_pct:.2f}%  Sharpe {m.sharpe:.2f}  PF {pf}"
        f"  win {m.win_rate_pct:.1f}%  trades {m.trades}  avg R {m.average_r:.2f}"
        f"  exposure {m.exposure_pct:.1f}%"
    )
    if run.data_warning is not None:
        print(f"  warning: {run.data_warning}")
    if run.limit_warning is not None:
        print(f"  warning: {run.limit_warning}")
    if comparison is not None:
        print(f"  {comparison.verdict}")
    print(f"  report: {report}")
