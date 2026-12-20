"""Editing the risk policy file: comments kept, a backup, an audit line, nothing written on a
refusal. Every test works on a copy under tmp_path; the real config/risk.yaml is never opened
for writing."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from desk.risk.domain.policy_changes import UnknownOrFrozenSetting
from desk.risk.infrastructure.policy_editor import (
    InvalidChange,
    NoChanges,
    PolicyEditor,
    WrongConfirmation,
)
from desk.risk.infrastructure.policy_file import RiskPolicyError, load_risk_policy
from tests.risk.risk_fixtures import RISK_YAML

NOW = datetime(2026, 12, 20, 9, 30, 15, tzinfo=UTC)


class Files:
    def __init__(self, root: Path) -> None:
        self.policy = root / "config" / "risk.yaml"
        self.backups = root / "config" / "backups"
        self.audit = root / "runtime" / "audit.log"
        self.policy.parent.mkdir(parents=True)
        self.policy.write_text(RISK_YAML)
        self.editor = PolicyEditor(self.policy, self.backups, self.audit, clock=lambda: NOW)

    def nothing_else_written(self) -> bool:
        return (
            self.policy.read_text() == RISK_YAML
            and not self.backups.exists()
            and not self.audit.exists()
            and [p.name for p in self.policy.parent.iterdir()] == ["risk.yaml"]
        )


@pytest.fixture
def files(tmp_path: Path) -> Files:
    return Files(tmp_path)


def test_a_preview_changes_nothing_on_disk(files: Files) -> None:
    preview = files.editor.preview({"per_trade.risk_pct": "0.75"})
    assert preview.policy.per_trade.risk_pct == 0.75
    assert [(c.field, c.increases_risk) for c in preview.changes] == [("per_trade.risk_pct", True)]
    assert preview.increases_risk and preview.required_confirmation == "INCREASE RISK"
    assert files.nothing_else_written()


def test_a_save_changes_the_value_and_keeps_every_comment_and_the_layout(files: Files) -> None:
    saved = files.editor.save({"per_trade.risk_pct": "0.25"}, "CONFIRM")
    assert not saved.preview.increases_risk
    text = files.policy.read_text()
    assert load_risk_policy(files.policy).per_trade.risk_pct == 0.25
    expected = RISK_YAML.replace("risk_pct: 0.5     ", "risk_pct: 0.25    ")
    assert text == expected  # only that value changed: comments, spacing and order intact


def test_a_list_and_a_new_section_are_written_with_the_comments_kept(files: Files) -> None:
    files.editor.save(
        {"allowed_pairs": ["EURUSD", "GBPUSD"], "leverage.max_leverage": 30}, "INCREASE RISK"
    )
    text = files.policy.read_text()
    policy = load_risk_policy(files.policy)
    assert policy.allowed_pairs == ("EURUSD", "GBPUSD") and policy.leverage.max_leverage == 30
    assert "# add a pair only after the current set holds up on demo" in text
    assert "# OWNER-ONLY FILE. Build agents must never edit it." in text
    assert "# from equity peak; triggers the kill switch" in text


def test_a_save_backs_up_the_old_file_and_appends_an_audit_line(files: Files) -> None:
    saved = files.editor.save({"exposure.max_open_trades": 5}, "INCREASE RISK")
    assert saved.backup == files.backups / "risk-20261220T093015Z.yaml"
    assert saved.backup.read_text() == RISK_YAML
    (line,) = files.audit.read_text().splitlines()
    entry: dict[str, Any] = json.loads(line)
    assert entry["time"] == "2026-12-20T09:30:15+00:00"
    assert entry["event"] == "risk_settings_saved" and entry["confirmation"] == "INCREASE RISK"
    assert entry["changes"] == [
        {
            "field": "exposure.max_open_trades",
            "label": "Maximum open trades",
            "old": 3,
            "new": 5,
            "increases_risk": True,
        }
    ]
    assert entry["backup"] == str(saved.backup)


def test_two_saves_in_one_second_keep_both_backups_and_both_audit_lines(files: Files) -> None:
    first = files.editor.save({"per_trade.risk_pct": "0.4"}, "CONFIRM")
    second = files.editor.save({"per_trade.risk_pct": "0.3"}, "CONFIRM")
    assert first.backup != second.backup and second.backup.is_file()
    assert len(files.audit.read_text().splitlines()) == 2


def test_the_write_leaves_no_temporary_file(files: Files) -> None:
    files.editor.save({"per_trade.risk_pct": "0.4"}, "CONFIRM")
    assert [p.name for p in files.policy.parent.iterdir() if p.is_file()] == ["risk.yaml"]


@pytest.mark.parametrize(
    "changes",
    [
        {"per_trade.risk_pct": "5"},  # above max_risk_pct
        {"per_trade.risk_pct": "abc"},
        {"loss_limits.daily_pct": "9"},  # above weekly
        {"allowed_pairs": ["EURUSD", "USDCAD"]},
        {"allowed_pairs": []},
        {"exposure.max_open_trades": 0},
        {"shock.elevated_size_multiplier": "1.5"},
    ],
)
def test_an_invalid_value_is_rejected_with_nothing_written(
    files: Files, changes: dict[str, Any]
) -> None:
    with pytest.raises(InvalidChange):
        files.editor.save(changes, "INCREASE RISK")
    with pytest.raises(InvalidChange):
        files.editor.preview(changes)
    assert files.nothing_else_written()


@pytest.mark.parametrize(
    "changes",
    [
        {"account_mode": "live"},
        {"kill_switch.flag_file": "/tmp/elsewhere"},
        {"per_trade.require_stop_loss": False},
        {"shock.severe_blocks_new_trades": False},
        {"nonsense": 1},
        {"per_trade": {"risk_pct": 0.1}},
    ],
)
def test_frozen_and_unknown_settings_are_refused_with_nothing_written(
    files: Files, changes: dict[str, Any]
) -> None:
    with pytest.raises(UnknownOrFrozenSetting):
        files.editor.save({**changes, "per_trade.risk_pct": "0.4"}, "INCREASE RISK")
    assert files.nothing_else_written()


def test_the_confirmation_must_match_the_kind_of_change(files: Files) -> None:
    for wrong in ("", "confirm", "CONFIRM", "yes"):  # an increase needs INCREASE RISK
        with pytest.raises(WrongConfirmation) as raised:
            files.editor.save({"per_trade.risk_pct": "0.75"}, wrong)
        assert raised.value.required == "INCREASE RISK"
    with pytest.raises(WrongConfirmation) as raised:
        files.editor.save({"per_trade.risk_pct": "0.25"}, "INCREASE RISK")
    assert raised.value.required == "CONFIRM"
    assert files.nothing_else_written()


def test_a_save_that_changes_nothing_is_refused(files: Files) -> None:
    with pytest.raises(NoChanges):
        files.editor.save({"per_trade.risk_pct": "0.50"}, "CONFIRM")
    with pytest.raises(NoChanges):
        files.editor.save({}, "CONFIRM")
    assert files.nothing_else_written()


def test_a_broken_policy_file_cannot_be_edited(files: Files) -> None:
    files.policy.write_text("per_trade: [")
    with pytest.raises(RiskPolicyError):
        files.editor.preview({"per_trade.risk_pct": "0.4"})
    with pytest.raises(RiskPolicyError):
        files.editor.current()
    assert files.policy.read_text() == "per_trade: ["
