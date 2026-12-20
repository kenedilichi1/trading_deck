"""POST /api/kill-switch/clear: the owner clears the switch from the dashboard by typing CLEAR
and giving a reason; the event and an audit line record it."""

import json

import pytest
from fastapi.testclient import TestClient

from tests.entrypoints.api.api_fixtures import (
    RUN,
    Runtime,
    make_client,
    make_desk_db,
    open_session,
)

KINDS = "SELECT kind, detail, account_id FROM events WHERE kind LIKE 'kill_switch%' ORDER BY seq"
GOOD = {"confirmation": "CLEAR", "reason": "false alarm, feed is back"}


def engaged_client(runtime: Runtime) -> TestClient:
    client = make_client(runtime, require_sign_in=False)
    assert client.post("/api/kill-switch", params={"run": RUN}, json={}).status_code == 200
    assert runtime.replay_flag.exists()
    return client


def test_a_good_request_clears_the_flag_and_records_an_event(runtime: Runtime) -> None:
    client = engaged_client(runtime)
    response = client.post("/api/kill-switch/clear", params={"run": RUN}, json=GOOD)
    assert response.status_code == 200, response.text
    assert response.json()["engaged"] is False
    assert not runtime.replay_flag.exists()
    engaged, cleared = runtime.query(runtime.replay_db, KINDS)
    assert engaged[0] == "kill_switch_engaged"
    assert cleared[0] == "kill_switch_cleared" and "false alarm" in str(cleared[1])
    assert cleared[2] == "replay-test"
    state = client.get("/api/system", params={"run": RUN}).json()["kill_switch"]
    assert state["engaged"] is False


def test_the_audit_log_gets_a_line(runtime: Runtime) -> None:
    client = engaged_client(runtime)
    client.post("/api/kill-switch/clear", params={"run": RUN}, json=GOOD)
    lines = (runtime.root / "audit.log").read_text().splitlines()
    entry = json.loads(lines[-1])
    assert entry["event"] == "kill_switch_cleared"
    assert entry["run"] == RUN and entry["reason"] == GOOD["reason"]
    assert entry["time"]


@pytest.mark.parametrize("word", ["clear", "CLEAR ", "Clear", "", "YES", "CONFIRM"])
def test_a_wrong_word_is_422_and_changes_nothing(runtime: Runtime, word: str) -> None:
    client = engaged_client(runtime)
    body = {"confirmation": word, "reason": "because"}
    assert client.post("/api/kill-switch/clear", params={"run": RUN}, json=body).status_code == 422
    assert runtime.replay_flag.exists()
    assert len(runtime.query(runtime.replay_db, KINDS)) == 1


@pytest.mark.parametrize("reason", ["", "   "])
def test_an_empty_reason_is_422(runtime: Runtime, reason: str) -> None:
    client = engaged_client(runtime)
    body = {"confirmation": "CLEAR", "reason": reason}
    assert client.post("/api/kill-switch/clear", params={"run": RUN}, json=body).status_code == 422
    assert runtime.replay_flag.exists()


def test_a_missing_body_is_422(runtime: Runtime) -> None:
    client = engaged_client(runtime)
    assert client.post("/api/kill-switch/clear", params={"run": RUN}).status_code == 422
    assert runtime.replay_flag.exists()


def test_clearing_when_not_engaged_changes_nothing(runtime: Runtime) -> None:
    client = make_client(runtime, require_sign_in=False)
    response = client.post("/api/kill-switch/clear", params={"run": RUN}, json=GOOD)
    assert response.status_code == 200 and response.json()["engaged"] is False
    assert runtime.query(runtime.replay_db, KINDS) == []


def test_an_unknown_run_is_404(runtime: Runtime) -> None:
    client = make_client(runtime, require_sign_in=False)
    unknown = client.post("/api/kill-switch/clear", params={"run": "nope"}, json=GOOD)
    assert unknown.status_code == 404


def test_the_desk_run_clears_the_flag_the_policy_names(runtime: Runtime) -> None:
    make_desk_db(runtime)
    named = runtime.root / "policy-named.KILL"
    client = make_client(runtime, require_sign_in=False, desk_flag=lambda: named)
    client.post("/api/kill-switch", params={"run": "desk"}, json={})
    assert named.exists()
    response = client.post("/api/kill-switch/clear", params={"run": "desk"}, json=GOOD)
    assert response.status_code == 200 and not named.exists()
    kinds = [r[0] for r in runtime.query(runtime.desk_db, KINDS)]
    assert kinds == ["kill_switch_engaged", "kill_switch_cleared"]


def test_with_sign_in_on_clearing_needs_the_session(runtime: Runtime) -> None:
    client = make_client(runtime, require_sign_in=True)
    client.post("/api/kill-switch", params={"run": RUN}, json={})
    assert client.post("/api/kill-switch/clear", params={"run": RUN}, json=GOOD).status_code == 401
    assert runtime.replay_flag.exists()
    headers = open_session(client)
    ok = client.post("/api/kill-switch/clear", params={"run": RUN}, json=GOOD, headers=headers)
    assert ok.status_code == 200 and not runtime.replay_flag.exists()


def test_a_foreign_origin_cannot_clear(runtime: Runtime) -> None:
    client = engaged_client(runtime)
    refused = client.post(
        "/api/kill-switch/clear",
        params={"run": RUN},
        json=GOOD,
        headers={"Origin": "http://evil.example"},
    )
    assert refused.status_code == 403 and runtime.replay_flag.exists()
