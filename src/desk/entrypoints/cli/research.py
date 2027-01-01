"""CLI module for `desk strategy validate` and `desk backtest`.

cli.py calls `register(commands, registry_factory, store_factory)`; the factories are only
called when a command needs them, so validating specs never opens the bar store. Backtests
take their risk per trade from the owner's risk policy (config/risk.yaml) and refuse to run
without a valid one.
"""

import argparse
import sys
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from desk.entrypoints.runners.research import (
    BacktestEntry,
    BacktestRunner,
    Problem,
    Skipped,
    validate_specs,
)
from desk.research.application.backtest import BacktestRun, BaselineComparison
from desk.research.application.ports import BarReader, TrialStore
from desk.research.application.trials import TrialRecorder
from desk.research.infrastructure.report import REPORTS_DIR
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.policy_file import load_risk_policy
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.application.validate_inbox import FileReport
from desk.strategies.domain.blocks.base import BlockDefinition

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
    trial_store: TrialStore | None = None,
) -> None:
    cli = _ResearchCli(
        registry_factory,
        store_factory,
        strategies_root,
        reports_dir,
        clock,
        data_source,
        policy_loader,
        None if trial_store is None else TrialRecorder(trial_store, clock),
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
    backtest.add_argument(
        "--intelligence-db",
        type=Path,
        default=None,
        help="SQLite database with policy-rate observations for carry strategies",
    )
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
        trials: TrialRecorder | None,
    ) -> None:
        self.registry_factory = registry_factory
        self.strategies_root = strategies_root
        self.runner = BacktestRunner(
            registry_factory=registry_factory,
            store_factory=store_factory,
            strategies_root=strategies_root,
            reports_dir=reports_dir,
            clock=clock,
            data_source=data_source,
            policy_loader=policy_loader,
            trials=trials,
        )

    def validate(self, args: argparse.Namespace) -> int:
        reports = validate_specs(
            args.paths, registry=self.registry_factory(), strategies_root=self.strategies_root
        )
        if not reports:
            print("no spec files found")
            return 0
        for report in reports:
            _print_file_report(report)
        invalid = sum(not r.ok for r in reports)
        print(f"\n{len(reports)} files: {len(reports) - invalid} ok, {invalid} invalid")
        return 1 if invalid else 0

    def backtest(self, args: argparse.Namespace) -> int:
        if (args.spec is None) == (not args.baselines):
            args.parser.error("give either SPEC.yaml or --baselines, not both or neither")
        outcome = self.runner.run(
            args.spec,
            baselines=args.baselines,
            pair=args.pair,
            start=args.start,
            end=args.end,
            intelligence_db=args.intelligence_db,
        )
        for event in outcome.events:
            match event:
                case BacktestEntry():
                    _print_run(event.run, event.comparison, event.markdown)
                case Skipped():
                    print(event.text)
                case Problem():
                    _err(event.text)
        return 1 if outcome.failed else 0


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
