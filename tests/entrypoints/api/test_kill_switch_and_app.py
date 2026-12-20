"""POST /api/kill-switch, the missing clear endpoint, the Origin check, and the frontend."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.entrypoints.api.api_fixtures import (
    ORIGIN,
    RUN,
    Runtime,
    make_client,
    make_desk_db,
)

ENGAGED = "SELECT kind, detail, account_id FROM events WHERE kind LIKE 'kill_switch%' ORDER BY seq"


def test_engaging_a_replay_writes_its_own_flag_and_one_event(runtime: Runtime) -> None:
    client = make_client(runtime)
    assert not runtime.replay_flag.exists()
    response = client.post("/api/kill-switch", params={"run": RUN}, json={"reason": "too noisy"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["engaged"] is True and "too noisy" in body["reason"]
    assert runtime.replay_flag.exists() and "too noisy" in runtime.replay_flag.read_text()
    assert not (runtime.root / "KILL").exists()  # the desk's own flag is untouched
    (event,) = runtime.query(runtime.replay_db, ENGAGED)
    assert event[0] == "kill_switch_engaged" and "too noisy" in str(event[1])
    assert event[2] == "replay-test"
    overview = client.get("/api/overview", params={"run": RUN}).json()
    assert overview["kill_switch"]["engaged"] is True
    assert client.get("/api/system", params={"run": RUN}).json()["kill_switch"]["engaged"]


def test_engaging_twice_changes_nothing_more(runtime: Runtime) -> None:
    client = make_client(runtime)
    first = client.post("/api/kill-switch", params={"run": RUN}, json={"reason": "first"})
    again = client.post("/api/kill-switch", params={"run": RUN}, json={"reason": "second"})
    assert again.status_code == 200 and again.json()["engaged"] is True
    assert "first" in again.json()["reason"] and "second" not in again.json()["reason"]
    assert first.json()["engaged"] is True
    assert len(runtime.query(runtime.replay_db, ENGAGED)) == 1
    assert "second" not in runtime.replay_flag.read_text()


def test_a_reason_is_optional(runtime: Runtime) -> None:
    response = make_client(runtime).post("/api/kill-switch", params={"run": RUN}, json={})
    assert response.status_code == 200 and response.json()["engaged"] is True
    assert "dashboard" in response.json()["reason"]


def test_engaging_the_desk_writes_runtime_kill(runtime: Runtime) -> None:
    make_desk_db(runtime)
    response = make_client(runtime).post(
        "/api/kill-switch", params={"run": "desk"}, json={"reason": "stop"}
    )
    assert response.status_code == 200
    assert (runtime.root / "KILL").exists() and not runtime.replay_flag.exists()
    (event,) = runtime.query(runtime.desk_db, ENGAGED)
    assert event[0] == "kill_switch_engaged"


def test_there_is_no_way_to_clear_the_kill_switch(runtime: Runtime) -> None:
    client = make_client(runtime)
    client.post("/api/kill-switch", params={"run": RUN}, json={})
    for method in ("DELETE", "PUT", "PATCH"):
        assert client.request(method, "/api/kill-switch", params={"run": RUN}).status_code == 405
    for path in ("clear", "reset", "release", "disengage"):
        assert client.post(f"/api/kill-switch/{path}", params={"run": RUN}).status_code == 404
    paths = client.get("/openapi.json").json()["paths"]
    assert list(paths["/api/kill-switch"]) == ["post"]
    assert not [p for p in paths if "clear" in p or "reset" in p]
    assert runtime.replay_flag.exists()


def test_every_writing_endpoint_but_two_demands_the_session(shared_client: TestClient) -> None:
    """The kill switch (the safe direction) and the session itself are open; the rest of the
    writes carry the session dependency, which shows in the schema as the CSRF header."""
    paths = shared_client.get("/openapi.json").json()["paths"]
    open_writes = {"/api/kill-switch", "/api/session"}
    for path, methods in paths.items():
        for method, operation in methods.items():
            if method == "get" or path in open_writes:
                continue
            names = {p["name"] for p in operation.get("parameters", [])}
            assert "X-Desk-CSRF" in names, f"{method} {path} is not behind the session"


# --- origin --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "origin",
    ["http://evil.example", "http://127.0.0.1:9999", "https://127.0.0.1:8765", "null"],
)
def test_a_request_from_another_origin_is_refused(runtime: Runtime, origin: str) -> None:
    client = make_client(runtime)
    refused = client.post(
        "/api/kill-switch", params={"run": RUN}, json={}, headers={"Origin": origin}
    )
    assert refused.status_code == 403
    assert not runtime.replay_flag.exists()
    assert client.get("/api/runs", headers={"Origin": origin}).status_code == 403


@pytest.mark.parametrize("origin", [ORIGIN, "http://localhost:8765"])
def test_the_apis_own_origin_is_accepted(runtime: Runtime, origin: str) -> None:
    client = make_client(runtime)
    ok = client.post("/api/kill-switch", params={"run": RUN}, json={}, headers={"Origin": origin})
    assert ok.status_code == 200
    assert client.get("/api/runs", headers={"Origin": origin}).status_code == 200


def test_a_request_without_an_origin_is_accepted(shared_client: TestClient) -> None:
    assert shared_client.get("/api/runs").status_code == 200


def test_a_foreign_host_header_is_refused(runtime: Runtime) -> None:
    client = make_client(runtime)
    assert client.get("/api/runs", headers={"Host": "evil.example:8765"}).status_code == 403


# --- the frontend --------------------------------------------------------------------------


def test_the_built_frontend_is_served_at_the_root(runtime: Runtime, tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>desk</html>")
    client = make_client(runtime, frontend_dir=dist)
    page = client.get("/")
    assert page.status_code == 200 and "desk" in page.text
    assert client.get("/api/runs").status_code == 200  # the API still wins


def test_without_a_build_the_root_is_404(shared_client: TestClient) -> None:
    assert shared_client.get("/").status_code == 404
