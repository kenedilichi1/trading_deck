"""`desk dashboard [--port 8765] [--no-browser] [--require-sign-in]`: serve the dashboard API
(and the built frontend) on 127.0.0.1 only. There is no option for another host.

By default there is no sign-in: the browser opens `http://127.0.0.1:8765/` and every control
works. The loopback bind and the Host and Origin checks stay on. With `--require-sign-in`
each start makes a new random session token, kept only in memory, and prints the link that
carries it (`http://127.0.0.1:8765/?token=...`), which opens in the browser unless
`--no-browser` is given. The page trades the token for the session cookie (see api/security.py).

`desk dashboard --openapi PATH` writes the API's OpenAPI schema (for the frontend's generated
types) and exits without serving.
"""

import argparse
import json
import secrets
import sys
import threading
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

from desk.entrypoints.api.app import DEFAULT_PORT, DEFAULT_RUNTIME, AppConfig, create_app
from desk.risk.infrastructure.policy_file import (
    RISK_POLICY_PATH,
    RiskPolicyError,
    kill_flag_path,
    load_risk_policy,
)

LOOPBACK = "127.0.0.1"

Serve = Callable[[Any, str, int], None]
OpenBrowser = Callable[[str], None]
BROWSER_DELAY_SECONDS = 1.0


def _open_browser(url: str) -> None:
    """Open the link once the server has had a moment to start."""
    threading.Timer(BROWSER_DELAY_SECONDS, webbrowser.open, args=[url]).start()


def _uvicorn(app: Any, host: str, port: int) -> None:
    import uvicorn

    # No access log: the first page load carries the session token in its URL.
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False)


def desk_flag_from_policy(policy_path: Path, runtime_dir: Path) -> Callable[[], Path]:
    """The desk's kill flag as the risk policy names it, the same file the desk and
    `desk kill` use. Falls back to runtime/KILL only when the policy can't be loaded."""

    def flag() -> Path:
        try:
            return kill_flag_path(load_risk_policy(policy_path))
        except RiskPolicyError:
            return runtime_dir / "KILL"

    return flag


def register(
    subparsers: Any,  # argparse's _SubParsersAction, which has no public type
    *,
    runtime_dir: Path = DEFAULT_RUNTIME,
    serve: Serve = _uvicorn,
    open_browser: OpenBrowser = _open_browser,
) -> None:
    """Add `dashboard` to the desk's subcommands. `serve` and `open_browser` are test hooks."""
    dashboard = subparsers.add_parser(
        "dashboard",
        # Loopback only: the server binds 127.0.0.1 and has no TLS, so plain http is intended.
        help=f"serve the dashboard on http://{LOOPBACK}:{DEFAULT_PORT}",  # NOSONAR
    )
    dashboard.add_argument("--port", type=int, default=DEFAULT_PORT)
    dashboard.add_argument(
        "--dev-origin",
        action="append",
        default=[],
        metavar="ORIGIN",
        help="also accept this Origin (the Vite dev server, e.g. http://localhost:5173)",
    )
    dashboard.add_argument(
        "--no-browser", action="store_true", help="print the link but do not open the browser"
    )
    dashboard.add_argument(
        "--require-sign-in",
        action="store_true",
        help="ask for the session token printed at start before any change is allowed",
    )
    dashboard.add_argument(
        "--openapi", type=Path, metavar="PATH", help="write the OpenAPI schema there and exit"
    )

    def handler(args: argparse.Namespace) -> int:
        return _run(args, runtime_dir, serve, open_browser)

    dashboard.set_defaults(handler=handler)


def _write_openapi(app: Any, target: Path) -> int:
    """Write the schema; 1 (and a message) when the file can't be written."""
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n")
    except OSError as e:
        print(f"could not write the OpenAPI schema to {target}: {e}", file=sys.stderr)
        return 1
    print(f"OpenAPI schema written to {target}")
    return 0


def _run(
    args: argparse.Namespace, runtime_dir: Path, serve: Serve, open_browser: OpenBrowser
) -> int:
    token = secrets.token_urlsafe(32)
    app = create_app(
        AppConfig(
            session_token=token,
            # the schema is exported with the sign-in headers so it does not depend on the flag
            require_sign_in=args.require_sign_in or args.openapi is not None,
            runtime_dir=runtime_dir,
            port=args.port,
            extra_origins=args.dev_origin,
            desk_flag=desk_flag_from_policy(RISK_POLICY_PATH, runtime_dir),
        )
    )
    if args.openapi is not None:
        return _write_openapi(app, args.openapi)
    # Loopback only: the server binds 127.0.0.1 and has no TLS, so plain http is intended.
    address = f"http://{LOOPBACK}:{args.port}/"  # NOSONAR
    link = f"{address}?token={token}" if args.require_sign_in else address
    print(f"dashboard on {address}  (Ctrl-C to stop)")
    if args.require_sign_in:
        print(f"open this link to start a session: {link}")
    if not args.no_browser:
        open_browser(link)
    serve(app, LOOPBACK, args.port)
    return 0
