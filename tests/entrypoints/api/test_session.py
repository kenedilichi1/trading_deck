"""The session: the printed token becomes an HttpOnly cookie plus a CSRF value, and every
write but engaging the kill switch needs both."""

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from desk.entrypoints.api.security import SESSION_COOKIE, Sessions
from tests.entrypoints.api.api_fixtures import (
    ORIGIN,
    RUN,
    TOKEN,
    Runtime,
    make_client,
    open_session,
)


def guarded(sessions: Sessions, *, cookie: str | None = None) -> TestClient:
    app = FastAPI()

    @app.post("/write", dependencies=[Depends(sessions.require)])
    def write() -> dict[str, bool]:
        return {"ok": True}

    client = TestClient(app, base_url=ORIGIN)
    if cookie is not None:
        client.cookies.set(SESSION_COOKIE, cookie)
    return client


def test_the_right_token_opens_a_session_with_a_strict_http_only_cookie(runtime: Runtime) -> None:
    client = make_client(runtime)
    response = client.post("/api/session", json={"token": TOKEN})
    assert response.status_code == 200
    assert response.json()["csrf"]
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert TOKEN not in response.text and TOKEN not in cookie


def test_a_wrong_or_missing_token_opens_nothing(runtime: Runtime) -> None:
    client = make_client(runtime)
    wrong = client.post("/api/session", json={"token": "nope"})
    assert wrong.status_code == 401 and "set-cookie" not in wrong.headers
    assert client.post("/api/session", json={}).status_code == 422
    assert client.get("/api/session").json() == {"active": False, "csrf": None, "required": True}


def test_the_session_status_shows_the_csrf_value_again(runtime: Runtime) -> None:
    client = make_client(runtime)
    csrf = open_session(client)["X-Desk-CSRF"]
    assert client.get("/api/session").json() == {"active": True, "csrf": csrf, "required": True}


def test_a_write_without_a_session_is_401_and_names_no_command() -> None:
    response = guarded(Sessions(TOKEN)).post("/write")
    assert response.status_code == 401
    assert "desk " not in response.json()["detail"] and "`" not in response.json()["detail"]


def test_an_unknown_cookie_is_401() -> None:
    client = guarded(Sessions(TOKEN), cookie="forged")
    assert client.post("/write", headers={"X-Desk-CSRF": "x"}).status_code == 401


def test_a_cookie_without_a_matching_csrf_header_is_403() -> None:
    sessions = Sessions(TOKEN)
    opened = sessions.open(TOKEN)
    assert opened is not None
    session_id, csrf = opened
    client = guarded(sessions, cookie=session_id)
    assert client.post("/write").status_code == 403
    assert client.post("/write", headers={"X-Desk-CSRF": "wrong"}).status_code == 403
    assert client.post("/write", headers={"X-Desk-CSRF": csrf}).json() == {"ok": True}


def test_a_csrf_value_belongs_to_its_own_session() -> None:
    sessions = Sessions(TOKEN)
    first, second = sessions.open(TOKEN), sessions.open(TOKEN)
    assert first is not None and second is not None
    client = guarded(sessions, cookie=first[0])
    assert client.post("/write", headers={"X-Desk-CSRF": second[1]}).status_code == 403


def test_engaging_the_kill_switch_needs_no_session(runtime: Runtime) -> None:
    client = make_client(runtime)
    response = client.post("/api/kill-switch", params={"run": RUN}, json={"reason": "stop"})
    assert response.status_code == 200 and response.json()["engaged"] is True


def test_pages_tell_the_browser_not_to_send_the_token_as_a_referrer(runtime: Runtime) -> None:
    client = make_client(runtime)
    assert client.get("/api/runs").headers.get("referrer-policy") == "no-referrer"


def test_the_server_does_not_log_request_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    from desk.entrypoints.cli import dashboard as dashboard_cli

    seen: dict[str, object] = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: seen.update(kwargs))
    dashboard_cli._uvicorn(object(), "127.0.0.1", 8765)
    assert seen.get("access_log") is False  # the URL carries the session token
