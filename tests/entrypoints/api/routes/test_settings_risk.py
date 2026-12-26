"""The risk settings endpoints. The policy file, its backups and the audit log are all copies
under tmp_path (see make_client); the real config/risk.yaml is never given to the app."""

import json
import re
from typing import Any

import pytest

from tests.entrypoints.api.api_fixtures import Runtime, make_client, open_session
from tests.risk.risk_fixtures import RISK_YAML


class Desk:
    def __init__(self, runtime: Runtime) -> None:
        self.client = make_client(runtime)
        self.csrf = open_session(self.client)
        self.policy = runtime.root.parent / "config" / "risk.yaml"
        self.backups = runtime.root.parent / "config" / "backups"
        self.audit = runtime.root / "audit.log"

    def post(self, path: str, body: dict[str, Any]) -> Any:
        return self.client.post(path, json=body, headers=self.csrf)


@pytest.fixture
def desk(runtime: Runtime) -> Desk:
    return Desk(runtime)


def untouched(desk: Desk) -> bool:
    return (
        desk.policy.read_text() == RISK_YAML
        and not desk.backups.exists()
        and not desk.audit.exists()
    )


def test_the_settings_are_listed_field_by_field_with_the_editable_ones_marked(desk: Desk) -> None:
    body = desk.client.get("/api/settings/risk").json()
    assert body["valid"] is True and body["error"] is None
    fields = {f["path"]: f for f in body["fields"]}
    assert fields["per_trade.risk_pct"]["value"] == "0.5"
    assert fields["per_trade.risk_pct"]["editable"] is True
    assert fields["allowed_pairs"]["value"] == ["EURUSD"]
    assert fields["news_blackout.impact"]["choices"] == ["low", "medium", "high"]
    for frozen in ("account_mode", "kill_switch.flag_file", "per_trade.require_stop_loss"):
        assert fields[frozen]["editable"] is False and fields[frozen]["note"]
    assert "edit config/risk.yaml by hand" in fields["account_mode"]["note"]
    assert fields["leverage.max_leverage"]["value"] is None
    assert "USDJPY" in body["available_pairs"]


def test_reading_the_settings_needs_no_session(runtime: Runtime) -> None:
    client = make_client(runtime)
    assert client.get("/api/settings/risk").status_code == 200
    assert client.get("/api/settings/risk/audit").status_code == 200


def test_the_settings_say_so_when_the_file_is_invalid(desk: Desk) -> None:
    desk.policy.write_text("per_trade: [")
    body = desk.client.get("/api/settings/risk").json()
    assert body["valid"] is False and body["error"] and body["fields"] == []
    response = desk.post("/api/settings/risk/preview", {"changes": {"per_trade.risk_pct": 0.3}})
    assert response.status_code == 409


def test_preview_shows_the_diff_and_what_confirmation_it_needs(desk: Desk) -> None:
    response = desk.post(
        "/api/settings/risk/preview",
        {"changes": {"per_trade.risk_pct": 0.75, "loss_limits.daily_pct": "1.5"}},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    changes = {c["field"]: c for c in body["changes"]}
    assert changes["per_trade.risk_pct"] == {
        "field": "per_trade.risk_pct",
        "label": "Risk per trade (%)",
        "old": "0.5",
        "new": "0.75",
        "increases_risk": True,
    }
    assert changes["loss_limits.daily_pct"]["increases_risk"] is False
    assert body["increases_risk"] is True and body["required_confirmation"] == "INCREASE RISK"
    after = {f["path"]: f["value"] for f in body["fields"]}
    assert after["per_trade.risk_pct"] == "0.75"
    assert untouched(desk)


def test_a_decrease_needs_only_confirm(desk: Desk) -> None:
    body = desk.post("/api/settings/risk/preview", {"changes": {"exposure.max_open_trades": 2}})
    assert body.json()["required_confirmation"] == "CONFIRM"
    assert body.json()["increases_risk"] is False


def test_save_writes_the_file_keeping_comments_backs_up_and_audits(desk: Desk) -> None:
    response = desk.post(
        "/api/settings/risk",
        {"changes": {"per_trade.risk_pct": "0.25"}, "confirmation": "CONFIRM"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["increases_risk"] is False and body["changes"][0]["new"] == "0.25"
    text = desk.policy.read_text()
    assert "risk_pct: 0.25" in text and "# % of account equity risked per trade" in text
    assert "# OWNER-ONLY FILE" in text
    (backup,) = desk.backups.glob("risk-*.yaml")
    assert backup.read_text() == RISK_YAML and body["backup"] == str(backup)
    (line,) = desk.audit.read_text().splitlines()
    assert json.loads(line)["confirmation"] == "CONFIRM"
    # the new value is what the settings and the audit view show now
    fields = {f["path"]: f["value"] for f in desk.client.get("/api/settings/risk").json()["fields"]}
    assert fields["per_trade.risk_pct"] == "0.25"
    (entry,) = desk.client.get("/api/settings/risk/audit").json()
    assert entry["changes"][0]["field"] == "per_trade.risk_pct" and entry["backup"] == str(backup)


def test_an_increase_needs_the_stronger_confirmation(desk: Desk) -> None:
    changes = {"per_trade.risk_pct": "0.75"}
    for wrong in ("CONFIRM", "", "increase risk"):
        response = desk.post("/api/settings/risk", {"changes": changes, "confirmation": wrong})
        assert response.status_code == 422 and "INCREASE RISK" in response.json()["detail"]
    assert untouched(desk)
    ok = desk.post("/api/settings/risk", {"changes": changes, "confirmation": "INCREASE RISK"})
    assert ok.status_code == 200 and ok.json()["increases_risk"] is True


def test_an_invalid_value_is_rejected_and_nothing_is_written(desk: Desk) -> None:
    response = desk.post(
        "/api/settings/risk",
        {"changes": {"per_trade.risk_pct": "5"}, "confirmation": "INCREASE RISK"},
    )
    assert response.status_code == 422 and "risk_pct" in response.json()["detail"]
    assert untouched(desk)


@pytest.mark.parametrize(
    "setting",
    [
        "account_mode",
        "kill_switch.flag_file",
        "per_trade.require_stop_loss",
        "shock.severe_blocks_new_trades",
        "unknown.thing",
    ],
)
def test_frozen_settings_are_refused_whatever_the_confirmation(desk: Desk, setting: str) -> None:
    changes = {setting: "live"}
    save = desk.post("/api/settings/risk", {"changes": changes, "confirmation": "INCREASE RISK"})
    preview = desk.post("/api/settings/risk/preview", {"changes": changes})
    for response in (save, preview):
        assert response.status_code == 422, response.text
        assert re.search("cannot be changed|not a setting", response.json()["detail"])
    assert untouched(desk)


def test_account_mode_stays_demo_in_the_file(desk: Desk) -> None:
    desk.post(
        "/api/settings/risk",
        {"changes": {"account_mode": "live"}, "confirmation": "INCREASE RISK"},
    )
    assert "account_mode: demo" in desk.policy.read_text()


def test_the_writes_need_the_session(runtime: Runtime) -> None:
    client = make_client(runtime)
    body = {"changes": {"per_trade.risk_pct": "0.25"}, "confirmation": "CONFIRM"}
    assert client.post("/api/settings/risk", json=body).status_code == 401
    assert client.post("/api/settings/risk/preview", json={"changes": {}}).status_code == 401
    open_session(client)
    assert client.post("/api/settings/risk", json=body).status_code == 403  # no CSRF header
    assert not (runtime.root.parent / "config" / "backups").exists()


def test_the_audit_view_survives_a_damaged_line(desk: Desk) -> None:
    desk.post(
        "/api/settings/risk", {"changes": {"per_trade.risk_pct": "0.4"}, "confirmation": "CONFIRM"}
    )
    with desk.audit.open("a") as f:
        f.write("not json\n")
    assert len(desk.client.get("/api/settings/risk/audit").json()) == 1


@pytest.mark.parametrize("value", [True, False])
def test_booleans_are_not_accepted_as_numbers(desk: Desk, value: bool) -> None:
    response = desk.post("/api/settings/risk/preview", {"changes": {"per_trade.risk_pct": value}})
    assert response.status_code == 422
