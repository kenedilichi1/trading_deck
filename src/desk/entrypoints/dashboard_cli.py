"""`desk dashboard [--port 8765]`: serve the dashboard API (and the built frontend) on
127.0.0.1 only. There is no option for another host.

`desk dashboard --openapi PATH` writes the API's OpenAPI schema (for the frontend's generated
types) and exits without serving.
"""

import argparse
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from desk.entrypoints.api.app import DEFAULT_PORT, DEFAULT_RUNTIME, create_app

LOOPBACK = "127.0.0.1"

Serve = Callable[[Any, str, int], None]


def _uvicorn(app: Any, host: str, port: int) -> None:
    import uvicorn

    uvicorn.run(app, host=host, port=port, log_level="info")


def register(
    subparsers: Any,  # argparse's _SubParsersAction, which has no public type
    *,
    runtime_dir: Path = DEFAULT_RUNTIME,
    serve: Serve = _uvicorn,
) -> None:
    """Add `dashboard` to the desk's subcommands. `serve` is a test hook."""
    dashboard = subparsers.add_parser(
        "dashboard", help=f"serve the dashboard on http://{LOOPBACK}:{DEFAULT_PORT}"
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
        "--openapi", type=Path, metavar="PATH", help="write the OpenAPI schema there and exit"
    )
    dashboard.set_defaults(handler=lambda args: _run(args, runtime_dir, serve))


def _run(args: argparse.Namespace, runtime_dir: Path, serve: Serve) -> int:
    app = create_app(runtime_dir=runtime_dir, port=args.port, extra_origins=args.dev_origin)
    if args.openapi is not None:
        args.openapi.parent.mkdir(parents=True, exist_ok=True)
        args.openapi.write_text(json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n")
        print(f"OpenAPI schema written to {args.openapi}")
        return 0
    print(f"dashboard on http://{LOOPBACK}:{args.port}  (Ctrl-C to stop)")
    serve(app, LOOPBACK, args.port)
    return 0
