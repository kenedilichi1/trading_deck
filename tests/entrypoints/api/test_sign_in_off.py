"""With sign-in off (the default) writes need no session or CSRF header; the loopback checks
(Host and Origin) stay on in both modes."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from desk.entrypoints.api.app import AppConfig, create_app
from tests.entrypoints.api.api_fixtures import ORIGIN, RUN, Runtime, make_client

VALIDATE: dict[str, Any] = {"kind": "strategy_validate", "params": {}}
KILL_SWITCH_BODY: dict[str, Any] = {}
WRITES: tuple[tuple[str, dict[str, Any]], ...] = (
    ("/api/kill-switch", KILL_SWITCH_BODY),
    ("/api/jobs", VALIDATE),
)


def test_create_app_signs_in_off_by_default(runtime: Runtime) -> None:
    app = create_app(
        AppConfig(runtime_dir=runtime.root, data_root=runtime.store.root, frontend_dir=None)
    )
    client = TestClient(app, base_url=ORIGIN)
    assert client.get("/api/session").json() == {"active": True, "csrf": None, "required": False}


def test_session_status_says_sign_in_is_not_required(runtime: Runtime) -> None:
    client = make_client(runtime, require_sign_in=False)
    assert client.get("/api/session").json() == {"active": True, "csrf": None, "required": False}


def test_a_write_without_session_or_csrf_works(runtime: Runtime) -> None:
    client = make_client(runtime, require_sign_in=False)
    response = client.post("/api/jobs", json=VALIDATE)
    assert response.status_code == 200, response.text
    client.app.state.jobs.wait_idle(30)  # type: ignore[attr-defined]


def test_with_sign_in_on_the_same_write_is_401(runtime: Runtime) -> None:
    client = make_client(runtime, require_sign_in=True)
    assert client.post("/api/jobs", json=VALIDATE).status_code == 401


def test_a_risk_preview_needs_no_session_when_sign_in_is_off(runtime: Runtime) -> None:
    client = make_client(runtime, require_sign_in=False)
    response = client.post("/api/settings/risk/preview", json={"changes": {}})
    assert response.status_code not in (401, 403)


@pytest.mark.parametrize("origin", ["http://evil.example", "http://127.0.0.1:9999", "null"])
def test_a_foreign_origin_is_still_refused_on_writes(runtime: Runtime, origin: str) -> None:
    client = make_client(runtime, require_sign_in=False)
    for path, body in WRITES:
        refused = client.post(path, params={"run": RUN}, json=body, headers={"Origin": origin})
        assert refused.status_code == 403
    assert not runtime.replay_flag.exists()


def test_a_foreign_host_is_still_refused_with_sign_in_off(runtime: Runtime) -> None:
    client = make_client(runtime, require_sign_in=False)
    assert client.get("/api/runs", headers={"Host": "evil.example:8765"}).status_code == 403


def test_the_built_frontend_still_serves(runtime: Runtime, tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>desk</html>")
    client = make_client(runtime, frontend_dir=dist, require_sign_in=False)
    assert client.get("/").status_code == 200
