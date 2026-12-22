"""Request checks for a loopback-only API: the Host must be this machine and an Origin, when
the browser sends one, must be this API's own (or one the owner added for development)."""

import secrets
from collections.abc import Awaitable, Callable, Iterable
from typing import Annotated

from fastapi import Cookie, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse

LOOPBACK_HOSTS = ("127.0.0.1", "localhost")


def own_origins(port: int, extra: Iterable[str] = ()) -> frozenset[str]:
    # Loopback origins only: the dashboard has no TLS, so browsers send plain http origins.
    return frozenset({f"http://{host}:{port}" for host in LOOPBACK_HOSTS} | set(extra))  # NOSONAR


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
        response = await call_next(request)
        # Never send the URL (which may carry the session token) as a Referer.
        response.headers["Referrer-Policy"] = "no-referrer"
        return response


SESSION_COOKIE = "desk_session"
CSRF_HEADER = "X-Desk-CSRF"


class Sessions:
    """In-memory sessions. The startup token is traded once for a session id (the HttpOnly
    cookie) and a CSRF value (sent back in the X-Desk-CSRF header). They end with the process."""

    def __init__(self, token: str) -> None:
        self._token = token
        self._csrf: dict[str, str] = {}

    def open(self, token: str) -> tuple[str, str] | None:
        if not secrets.compare_digest(token.encode(), self._token.encode()):
            return None
        session_id, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self._csrf[session_id] = csrf
        return session_id, csrf

    def csrf_of(self, session_id: str | None) -> str | None:
        return None if session_id is None else self._csrf.get(session_id)

    def require(
        self,
        session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
        csrf: Annotated[str | None, Header(alias=CSRF_HEADER)] = None,
    ) -> None:
        """Dependency of every write but engaging the kill switch: 401 without a session,
        403 when the CSRF header is missing or is not this session's."""
        expected = self.csrf_of(session)
        if expected is None:
            raise HTTPException(
                status_code=401,
                detail="not signed in: open the dashboard from its sign-in link",
            )
        if csrf is None or not secrets.compare_digest(csrf.encode(), expected.encode()):
            raise HTTPException(status_code=403, detail="missing or wrong X-Desk-CSRF header")
