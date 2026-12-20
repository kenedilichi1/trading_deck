"""Request checks for a loopback-only API: the Host must be this machine and an Origin, when
the browser sends one, must be this API's own (or one the owner added for development)."""

from collections.abc import Awaitable, Callable, Iterable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

LOOPBACK_HOSTS = ("127.0.0.1", "localhost")


def own_origins(port: int, extra: Iterable[str] = ()) -> frozenset[str]:
    return frozenset({f"http://{host}:{port}" for host in LOOPBACK_HOSTS} | set(extra))


def _hostname(host_header: str) -> str:
    return host_header.rsplit(":", 1)[0] if ":" in host_header else host_header


def install_origin_check(app: FastAPI, origins: frozenset[str]) -> None:
    @app.middleware("http")
    async def check(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if _hostname(request.headers.get("host", "")) not in LOOPBACK_HOSTS:
            return JSONResponse({"detail": "unexpected Host header"}, status_code=403)
        origin = request.headers.get("origin")
        if origin is not None and origin not in origins:
            return JSONResponse({"detail": "request from another origin"}, status_code=403)
        return await call_next(request)
