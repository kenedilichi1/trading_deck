"""`desk replay SPEC.yaml --start --end`: a strategy over stored history through the whole
pipeline (strategy session, risk manager, journal, executor) on a throwaway paper broker.
See runners/replay.py for where its files go. The dashboard's replay job runs the same use case.
"""

import argparse
import sys
from collections.abc import Callable, Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from desk.entrypoints.runners.progress import RunFailed
from desk.entrypoints.runners.replay import REPLAYS_DIR, ReplayRunner
from desk.market_data.application.ports import BarStore
from desk.operations.application.replay import ReplaySummary
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.policy_file import load_risk_policy
from desk.strategies.domain.blocks.base import BlockDefinition

RegistryFactory = Callable[[], Mapping[str, BlockDefinition]]
StoreFactory = Callable[[], BarStore]


def register(
    subparsers: Any,  # argparse's _SubParsersAction, which has no public type
    registry_factory: RegistryFactory,
    store_factory: StoreFactory,
    *,
    replays_dir: Path = REPLAYS_DIR,
    policy_loader: Callable[[], RiskPolicy] = load_risk_policy,
) -> None:
    runner = ReplayRunner(
        registry_factory=registry_factory,
        store_factory=store_factory,
        replays_dir=replays_dir,
        policy_loader=policy_loader,
    )
    replay = subparsers.add_parser(
        "replay", help="run a strategy over stored history through the whole desk pipeline"
    )
    replay.add_argument("spec", type=Path, metavar="SPEC.yaml")
    replay.add_argument("--start", type=date.fromisoformat, required=True, help="first UTC day")
    replay.add_argument(
        "--end", type=date.fromisoformat, required=True, help="last UTC day, included"
    )
    replay.add_argument("--pair", help="run on this pair instead of the spec's first pair")
    replay.add_argument(
        "--account-id", help="names the replay database (default: replay-<strategy>-<pair>)"
    )
    replay.add_argument(
        "--balance", type=Decimal, default=Decimal(10_000), help="USD to start with"
    )
    replay.add_argument(
        "--intelligence-db",
        type=Path,
        default=None,
        help="SQLite database with news, calendar, and policy-rate observations",
    )
    replay.add_argument(
        "--assessment-config",
        type=Path,
        default=None,
        help="YAML config for the desk-head assessor (default: pass-through)",
    )

    def _handler(args: argparse.Namespace) -> int:
        return _run(runner, args)

    replay.set_defaults(handler=_handler)


def _run(runner: ReplayRunner, args: argparse.Namespace) -> int:
    try:
        outcome = runner.run(
            args.spec,
            args.start,
            args.end,
            pair=args.pair,
            account_id=args.account_id,
            balance=args.balance,
            intelligence_db=args.intelligence_db,
            assessment_config=args.assessment_config,
        )
    except RunFailed as e:
        for line in e.lines:
            print(line, file=sys.stderr)
        return 1
    _print(outcome.summary, outcome.db, outcome.flag)
    return 0


def _print(summary: ReplaySummary, db: Path, flag: Path) -> None:
    ccy = summary.net_pnl.currency
    wins = sum(1 for t in summary.trades if t.pnl.amount > 0)
    print(f"{summary.strategy} {summary.pair} replay of {summary.bars:,} bars, net of costs")
    print(
        f"  trades {len(summary.trades)} ({wins} winners)"
        f"  net P&L {summary.net_pnl.amount:,.2f} {ccy}"
        f"  final balance {summary.final_balance.amount:,.2f} {ccy}"
        f"  still open {summary.open_positions}"
    )
    decisions = ", ".join(f"{n} {k}" for k, n in sorted(summary.decisions.items())) or "none"
    print(f"  decisions: {decisions}")
    events = ", ".join(f"{n} {k}" for k, n in sorted(summary.events.items())) or "none"
    print(f"  events: {events}")
    print(f"  database: {db}  (kill switch: {flag})")
