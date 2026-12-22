"""CLI entrypoint for `desk live` preflight checks and cTrader OAuth helper (M5).

Respects RiskPolicy.account_mode (demo by default). Never switches to live, never clears
the kill switch, and fails closed on missing credentials, unset leverage cap, or invalid policy.
"""

import argparse
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from desk.risk.infrastructure.policy_file import (
    RISK_POLICY_PATH,
    RiskPolicyError,
    kill_switch_engaged,
    load_risk_policy,
)
from desk.trading.infrastructure.ctrader.config import (
    DEFAULT_REDIRECT_URI,
    CTraderConfigError,
    load_ctrader_config,
)
from desk.trading.infrastructure.ctrader.oauth import build_authorize_url


def _print_auth_url(env: Mapping[str, str]) -> int:
    client_id = env.get("CTRADER_CLIENT_ID", "").strip()
    if not client_id:
        print("missing required environment variable: CTRADER_CLIENT_ID", file=sys.stderr)
        return 1
    redirect_uri = env.get("CTRADER_REDIRECT_URI", DEFAULT_REDIRECT_URI).strip()
    url = build_authorize_url(
        client_id=client_id,
        redirect_uri=redirect_uri or DEFAULT_REDIRECT_URI,
    )
    print(url)
    return 0


def _handle_live(args: argparse.Namespace) -> int:
    env = os.environ
    if args.auth_url:
        return _print_auth_url(env)

    try:
        policy = load_risk_policy(args.risk_config)
    except RiskPolicyError as e:
        print(f"RISK CONFIG INVALID - refusing to start\n{e}", file=sys.stderr)
        return 1

    if kill_switch_engaged(policy):
        print(
            "KILL SWITCH ENGAGED - refusing to start (clear in System -> Clear kill switch)",
            file=sys.stderr,
        )
        return 1

    if policy.leverage.max_leverage is None:
        print(
            "leverage.max_leverage is not set in config/risk.yaml - refusing to start",
            file=sys.stderr,
        )
        return 1

    try:
        cfg = load_ctrader_config(env, account_mode=policy.account_mode)
    except CTraderConfigError as e:
        print(f"CTRADER CONFIG INVALID - refusing to start\n{e}", file=sys.stderr)
        return 1

    print(
        f"preflight OK: mode={cfg.account_mode.upper()} host={cfg.host}:{cfg.port} "
        f"account_id={cfg.account_id} leverage_cap={policy.leverage.max_leverage}:1"
    )
    if args.check_only:
        return 0

    print(
        "cTrader live socket loop waits for Spotware SDK transport credentials; "
        "see docs/RUNBOOK-M5.md to bootstrap OAuth tokens.",
        file=sys.stderr,
    )
    return 2


def register(commands: Any) -> None:
    live = commands.add_parser(
        "live",
        help="run preflight checks, print OAuth URL, or connect to cTrader (demo by default)",
    )
    live.add_argument("--risk-config", type=Path, default=RISK_POLICY_PATH)
    live.add_argument(
        "--check-only",
        action="store_true",
        help="validate policy, kill switch, leverage cap, and cTrader env without connecting",
    )
    live.add_argument(
        "--auth-url",
        action="store_true",
        help="print the cTrader OAuth authorization URL using CTRADER_CLIENT_ID",
    )
    live.set_defaults(handler=_handle_live)
