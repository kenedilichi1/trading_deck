"""CLI entrypoint for `desk live` preflight checks and cTrader OAuth helper (M5).

Respects RiskPolicy.account_mode (demo by default). Never switches to live, never clears
the kill switch, and fails closed on missing credentials, unset leverage cap, or invalid policy.
"""

import argparse
import os
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from desk.entrypoints.api.live_charts import _read_dotenv
from desk.risk.infrastructure.policy_file import (
    RISK_POLICY_PATH,
    RiskPolicyError,
    kill_switch_engaged,
    load_risk_policy,
)
from desk.trading.infrastructure.ctrader.accounts import (
    AccountDiscoveryError,
    fetch_account_list,
)
from desk.trading.infrastructure.ctrader.broker import CTraderBroker
from desk.trading.infrastructure.ctrader.config import (
    DEFAULT_REDIRECT_URI,
    AccountModeMismatchError,
    CTraderConfigError,
    load_ctrader_config,
)
from desk.trading.infrastructure.ctrader.json_transport import JsonCTraderTransport
from desk.trading.infrastructure.ctrader.oauth import (
    OAuthError,
    build_authorize_url,
    exchange_code,
    write_tokens_to_env,
)
from desk.trading.infrastructure.dry_run_broker import DryRunBroker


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


def _exchange_auth_code(env: Mapping[str, str], code: str, env_file: Path) -> int:
    client_id = env.get("CTRADER_CLIENT_ID", "").strip()
    client_secret = env.get("CTRADER_CLIENT_SECRET", "").strip()
    if not client_id:
        print("missing required environment variable: CTRADER_CLIENT_ID", file=sys.stderr)
        return 1
    if not client_secret:
        print("missing required environment variable: CTRADER_CLIENT_SECRET", file=sys.stderr)
        return 1
    redirect_uri = env.get("CTRADER_REDIRECT_URI", DEFAULT_REDIRECT_URI).strip()
    try:
        tokens = exchange_code(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri or DEFAULT_REDIRECT_URI,
            code=code.strip(),
        )
    except OAuthError as e:
        print(f"OAUTH EXCHANGE FAILED: {e}", file=sys.stderr)
        return 1
    write_tokens_to_env(
        env_file,
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
    )
    print(f"OAuth tokens saved to {env_file} (expires_in={tokens.expires_in}s).")
    return 0


def _list_accounts(env: Mapping[str, str], risk_config: Path) -> int:
    try:
        policy = load_risk_policy(risk_config)
    except RiskPolicyError as e:
        print(f"RISK CONFIG INVALID\n{e}", file=sys.stderr)
        return 1
    client_id = env.get("CTRADER_CLIENT_ID", "").strip()
    client_secret = env.get("CTRADER_CLIENT_SECRET", "").strip()
    access_token = env.get("CTRADER_ACCESS_TOKEN", "").strip()
    for name, val in (
        ("CTRADER_CLIENT_ID", client_id),
        ("CTRADER_CLIENT_SECRET", client_secret),
        ("CTRADER_ACCESS_TOKEN", access_token),
    ):
        if not val:
            print(f"missing required environment variable: {name}", file=sys.stderr)
            return 1
    try:
        accounts = fetch_account_list(
            account_mode=policy.account_mode,
            client_id=client_id,
            client_secret=client_secret,
            access_token=access_token,
        )
    except AccountDiscoveryError as e:
        print(f"ACCOUNT DISCOVERY FAILED: {e}", file=sys.stderr)
        return 1
    if not accounts:
        print("No cTrader accounts found for this access token.")
        return 0
    for acct in accounts:
        kind = "LIVE" if acct.is_live else "DEMO"
        broker = f" ({acct.broker_title})" if acct.broker_title else ""
        login = f" traderLogin={acct.trader_login}" if acct.trader_login is not None else ""
        print(f"ctidTraderAccountId={acct.ctid_trader_account_id} mode={kind}{login}{broker}")
    return 0


def _handle_live(args: argparse.Namespace) -> int:
    env = _read_dotenv(args.env_file) if (args.probe or args.dry_run) else os.environ
    if args.auth_url:
        return _print_auth_url(env)
    if args.exchange_code:
        return _exchange_auth_code(env, args.exchange_code, args.env_file)
    if args.list_accounts:
        return _list_accounts(env, args.risk_config)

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

    if args.probe or args.dry_run:
        transport: JsonCTraderTransport | None = None
        try:
            transport = JsonCTraderTransport(cfg)
            inner_broker = CTraderBroker(
                config=cfg, transport=transport, now=lambda: datetime.now(tz=UTC)
            )
            broker = DryRunBroker(inner_broker) if args.dry_run else inner_broker
            acct = broker.account()
            positions = broker.positions()
            quote = broker.quote("EURUSD")
            label = "dry-run OK (writes blocked, 0 orders sent)" if args.dry_run else "probe OK"
            print(
                f"{label}: account={acct.account_id} balance={acct.balance} "
                f"equity={acct.equity} open_positions={len(positions)}"
            )
            print(f"EURUSD quote: bid={quote.bid} ask={quote.ask} time={quote.time.isoformat()}")
            return 0
        except AccountModeMismatchError as e:
            print(f"ACCOUNT MODE MISMATCH - refusing to continue\n{e}", file=sys.stderr)
            return 1
        except Exception as e:
            kind = "DRY-RUN FAILED" if args.dry_run else "PROBE FAILED"
            print(f"{kind}: {e}", file=sys.stderr)
            return 1
        finally:
            if transport is not None:
                transport.close()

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
    live.add_argument(
        "--exchange-code",
        type=str,
        default=None,
        help="exchange a cTrader OAuth authorization code and save tokens to --env-file",
    )
    live.add_argument(
        "--env-file",
        type=Path,
        default=Path(".env"),
        help="target .env file for --exchange-code (default: .env)",
    )
    live.add_argument(
        "--list-accounts",
        action="store_true",
        help="list cTrader ctidTraderAccountId values for CTRADER_ACCESS_TOKEN",
    )
    live.add_argument(
        "--probe",
        action="store_true",
        help="connect to cTrader demo/live account and print balance, positions, and EURUSD quote",
    )
    live.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "run against cTrader through DryRunBroker: reads live account/quote/positions, "
            "physically blocks all order writes"
        ),
    )
    live.set_defaults(handler=_handle_live)
