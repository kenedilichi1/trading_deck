"""CLI entrypoint for `desk live` preflight checks and cTrader OAuth helper (M5).

Respects RiskPolicy.account_mode (demo by default). Never switches to live, never clears
the kill switch, and fails closed on missing credentials, unset leverage cap, or invalid policy.
"""

import argparse
import os
import sys
import threading
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from desk.entrypoints.api.live_charts import _read_dotenv
from desk.operations.application.live_runner import LiveRunner
from desk.risk.domain.book import RiskBook
from desk.risk.domain.drawdown_throttle import drawdown_throttle
from desk.risk.infrastructure.policy_file import (
    RISK_POLICY_PATH,
    RiskPolicyError,
    kill_switch_engaged,
    load_risk_policy,
)
from desk.risk.infrastructure.sqlite_risk_books import SqliteRiskBooks
from desk.shared.infrastructure.database import connect, migrate
from desk.trading.domain.intent import OrderIntent
from desk.trading.infrastructure.ctrader.accounts import (
    JSON_PORT,
    AccountDiscoveryError,
    fetch_account_list,
)
from desk.trading.infrastructure.ctrader.broker import CTraderBroker
from desk.trading.infrastructure.ctrader.config import (
    DEFAULT_REDIRECT_URI,
    AccountModeMismatchError,
    CTraderConfig,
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


class _ReadOnlyReconciler:
    """Reconciles account state safely without mutating any orders."""

    def __init__(self, broker: DryRunBroker) -> None:
        self._broker = broker

    def reconcile(self, account_id: str) -> tuple[OrderIntent, ...]:
        _ = account_id
        _ = self._broker.positions()
        return ()


def _run_dry_run_loop(
    *,
    broker: DryRunBroker,
    account_id: str,
    db_path: Path,
    risk_config: Path,
    max_ticks: int,
    interval_seconds: float,
) -> int:
    conn = connect(db_path)
    try:
        migrate(conn)
        risk_books = SqliteRiskBooks(conn)
        stop_event = threading.Event()
        ticks_seen = 0

        def _policy_kill_switch() -> bool:
            try:
                return kill_switch_engaged(load_risk_policy(risk_config))
            except RiskPolicyError:
                return True

        def _on_tick(when: datetime) -> None:
            nonlocal ticks_seen
            ticks_seen += 1
            acct = broker.account()
            positions = broker.positions()
            book = risk_books.load(account_id)
            updated = RiskBook.start(acct, when) if book is None else book.update(acct, when)
            risk_books.save(updated)
            dd_pct = Decimal("0")
            if updated.peak_equity.amount > 0:
                dd_pct = max(
                    Decimal("0"),
                    (updated.peak_equity.amount - acct.equity.amount)
                    / updated.peak_equity.amount
                    * Decimal("100"),
                )
            throttle = drawdown_throttle(dd_pct)
            print(
                f"dry-run tick #{ticks_seen} [{when.isoformat()}]: "
                f"equity={acct.equity} open_positions={len(positions)} "
                f"dd={dd_pct:.2f}% throttle={throttle.multiplier}x ({throttle.band_label}) "
                f"blocked_writes={len(broker.actions)}"
            )
            if max_ticks > 0 and ticks_seen >= max_ticks:
                stop_event.set()

        runner = LiveRunner(
            account_id=account_id,
            broker=broker,
            executor=_ReadOnlyReconciler(broker),
            risk_books=risk_books,
            kill_switch=_policy_kill_switch,
            now=lambda: datetime.now(tz=UTC),
            on_tick=_on_tick,
            on_heartbeat=lambda ts: print(f"heartbeat OK [{ts.isoformat()}]"),
        )
        outcome = runner.startup()
        if outcome == "kill_switch_engaged":
            print("KILL SWITCH ENGAGED during startup - refusing to continue", file=sys.stderr)
            return 1
        reason = runner.run_until_stopped(stop_event=stop_event, interval_seconds=interval_seconds)
        print(f"LiveRunner stopped: reason={reason} ticks={ticks_seen} orders_sent=0")
        return 0 if reason == "stopped" else 1
    finally:
        conn.close()


def _preflight(args: argparse.Namespace, env: Mapping[str, str]) -> CTraderConfig | None:
    try:
        policy = load_risk_policy(args.risk_config)
    except RiskPolicyError as e:
        print(f"RISK CONFIG INVALID - refusing to start\n{e}", file=sys.stderr)
        return None

    if kill_switch_engaged(policy):
        print(
            "KILL SWITCH ENGAGED - refusing to start (clear in System -> Clear kill switch)",
            file=sys.stderr,
        )
        return None

    if policy.leverage.max_leverage is None:
        print(
            "leverage.max_leverage is not set in config/risk.yaml - refusing to start",
            file=sys.stderr,
        )
        return None

    try:
        cfg = load_ctrader_config(env, account_mode=policy.account_mode)
    except CTraderConfigError as e:
        print(f"CTRADER CONFIG INVALID - refusing to start\n{e}", file=sys.stderr)
        return None

    print(
        f"preflight OK: mode={cfg.account_mode.upper()} host={cfg.host}:{JSON_PORT} "
        f"account_id={cfg.account_id} leverage_cap={policy.leverage.max_leverage}:1"
    )
    return cfg


def _probe_broker(inner_broker: CTraderBroker, *, dry_run: bool) -> int:
    broker = DryRunBroker(inner_broker) if dry_run else inner_broker
    acct = broker.account()
    positions = broker.positions()
    quote = broker.quote("EURUSD")
    label = "dry-run OK (writes blocked, 0 orders sent)" if dry_run else "probe OK"
    print(
        f"{label}: account={acct.account_id} balance={acct.balance} "
        f"equity={acct.equity} open_positions={len(positions)}"
    )
    print(f"EURUSD quote: bid={quote.bid} ask={quote.ask} time={quote.time.isoformat()}")
    return 0


def _run_connected(args: argparse.Namespace, cfg: CTraderConfig) -> int:
    transport: JsonCTraderTransport | None = None
    try:
        transport = JsonCTraderTransport(cfg)
        inner_broker = CTraderBroker(
            config=cfg, transport=transport, now=lambda: datetime.now(tz=UTC)
        )
        if args.run_loop:
            # Shadow/dry-run by default: wraps broker so zero orders can be sent.
            return _run_dry_run_loop(
                broker=DryRunBroker(inner_broker),
                account_id=f"ctrader-{cfg.account_id}",
                db_path=args.db,
                risk_config=args.risk_config,
                max_ticks=args.max_ticks,
                interval_seconds=args.interval_seconds,
            )
        return _probe_broker(inner_broker, dry_run=bool(args.dry_run))
    except AccountModeMismatchError as e:
        print(f"ACCOUNT MODE MISMATCH - refusing to continue\n{e}", file=sys.stderr)
        return 1
    except Exception as e:
        kind = "DRY-RUN FAILED" if (args.dry_run or args.run_loop) else "PROBE FAILED"
        print(f"{kind}: {e}", file=sys.stderr)
        return 1
    finally:
        if transport is not None:
            transport.close()


def _handle_live(args: argparse.Namespace) -> int:
    connects = bool(args.probe or args.dry_run or args.run_loop)
    env = _read_dotenv(args.env_file) if connects else os.environ
    if args.auth_url:
        return _print_auth_url(env)
    if args.exchange_code:
        return _exchange_auth_code(env, args.exchange_code, args.env_file)
    if args.list_accounts:
        return _list_accounts(env, args.risk_config)

    cfg = _preflight(args, env)
    if cfg is None:
        return 1
    if args.check_only:
        return 0
    if connects:
        return _run_connected(args, cfg)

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
    live.add_argument(
        "--run-loop",
        action="store_true",
        help="run LiveRunner in dry-run shadow mode (0 orders sent) with RiskBook & heartbeat",
    )
    live.add_argument(
        "--db",
        type=Path,
        default=Path("runtime/desk.db"),
        help="SQLite DB path for RiskBook persistence in --run-loop (default: runtime/desk.db)",
    )
    live.add_argument(
        "--max-ticks",
        type=int,
        default=1,
        help="number of ticks to run in --run-loop (default: 1; 0 = run until stopped)",
    )
    live.add_argument(
        "--interval-seconds",
        type=float,
        default=60.0,
        help="sleep interval between ticks in --run-loop (default: 60)",
    )
    live.set_defaults(handler=_handle_live)
