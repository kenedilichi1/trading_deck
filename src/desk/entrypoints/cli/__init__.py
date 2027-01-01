"""Command line: `desk check`, `desk init-db`, `desk data ...`, `desk strategy ...`,
`desk backtest ...`, `desk replay ...`, `desk dashboard`. This is where adapters are wired
into the use cases."""

import argparse
import sys
from pathlib import Path

from desk.entrypoints.cli import dashboard, data, kill, live, news, replay, research
from desk.market_data.infrastructure.parquet_store import DEFAULT_DATA_ROOT, ParquetBarStore
from desk.research.infrastructure.report import REPORTS_DIR
from desk.research.infrastructure.trial_store import JsonlTrialStore
from desk.risk.infrastructure.policy_file import (
    RISK_POLICY_PATH,
    RiskPolicyError,
    kill_flag_path,
    kill_switch_engaged,
    load_risk_policy,
)
from desk.shared.infrastructure.database import DEFAULT_DB_PATH, connect, migrate
from desk.strategies.domain.blocks.registry import BLOCKS

DATA_ROOT = DEFAULT_DATA_ROOT
TRIALS_PATH = DEFAULT_DB_PATH.parent / "research_trials.jsonl"


def _check(args: argparse.Namespace) -> int:
    try:
        config = load_risk_policy(args.risk_config)
    except RiskPolicyError as e:
        print(f"RISK CONFIG INVALID - no trading allowed\n{e}", file=sys.stderr)
        return 1
    flag = kill_flag_path(config)
    killed = kill_switch_engaged(config)
    print(f"account mode:   {config.account_mode.upper()}")
    print(f"allowed pairs:  {', '.join(config.allowed_pairs)}")
    print(f"per trade:      {config.per_trade.risk_pct}% (max {config.per_trade.max_risk_pct}%)")
    limits = config.loss_limits
    print(
        f"loss limits:    {limits.daily_pct}% day / {limits.weekly_pct}% week /"
        f" {limits.max_drawdown_pct}% drawdown"
    )
    cap = config.leverage.max_leverage
    print(
        f"leverage cap:   {f'{cap}:1' if cap else 'NOT SET (no trading until the owner sets it)'}"
    )
    print(f"kill switch:    {'ENGAGED' if killed else 'off'} ({flag})")
    return 0


def _init_db(args: argparse.Namespace) -> int:
    conn = connect(args.db)
    try:
        version = migrate(conn)
    finally:
        conn.close()
    print(f"database {args.db} at schema version {version}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="desk")
    commands = parser.add_subparsers(required=True)

    check = commands.add_parser("check", help="validate risk config and show desk status")
    check.add_argument("--risk-config", type=Path, default=RISK_POLICY_PATH)
    check.set_defaults(handler=_check)

    init_db = commands.add_parser("init-db", help="create or migrate the database")
    init_db.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    init_db.set_defaults(handler=_init_db)

    dashboard.register(commands)
    data.register(commands)
    kill.register(commands)
    live.register(commands)
    news.register(commands)
    research.register(
        commands,
        registry_factory=lambda: BLOCKS,
        store_factory=lambda: ParquetBarStore(DATA_ROOT),
        reports_dir=REPORTS_DIR,
        trial_store=JsonlTrialStore(TRIALS_PATH),
    )
    replay.register(
        commands,
        registry_factory=lambda: BLOCKS,
        store_factory=lambda: ParquetBarStore(DATA_ROOT),
    )

    args = parser.parse_args(argv)
    code: int = args.handler(args)
    return code
