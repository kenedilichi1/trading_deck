"""The risk settings routes: read the limits, preview a change, save it (confirmed), and read
the audit log. Saving goes through the PolicyEditor, which validates, backs up, writes
atomically and audits. `account_mode`, the kill-flag path and `require_stop_loss` are shown
read-only and refused when a change names them."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StrictFloat, StrictInt, StrictStr

from desk.market_data.domain.instrument import INSTRUMENTS
from desk.risk.domain.policy import RiskPolicy
from desk.risk.domain.policy_changes import (
    EDITABLE,
    FROZEN,
    PolicyChange,
    UnknownOrFrozenSetting,
    setting_value,
)
from desk.risk.infrastructure.policy_editor import (
    InvalidChange,
    NoChanges,
    PolicyEditor,
    PolicyPreview,
    WrongConfirmation,
)
from desk.risk.infrastructure.policy_file import RiskPolicyError

SettingValue = str | int | bool | list[str] | None
# Strict types: JSON true/false must not pass as the numbers 1/0.
SettingInput = StrictStr | StrictInt | StrictFloat | list[StrictStr] | None
IMPACTS = ["low", "medium", "high"]
_FROZEN_LABELS = {
    "account_mode": "Account mode",
    "kill_switch.flag_file": "Kill-switch flag file",
    "per_trade.require_stop_loss": "Stop-loss required on every order",
    "shock.severe_blocks_new_trades": "A severe shock blocks new trades",
}
_COUNTS = {
    "exposure.max_open_trades",
    "news_blackout.minutes_before",
    "news_blackout.minutes_after",
}


class SettingField(BaseModel):
    path: str
    label: str
    value: SettingValue
    editable: bool
    note: str | None = None  # why a field is read-only
    kind: Literal["percent", "count", "pairs", "choice", "text", "flag", "multiplier", "leverage"]
    choices: list[str] = Field(default_factory=list)


class RiskSettingsView(BaseModel):
    valid: bool
    error: str | None
    fields: list[SettingField]
    available_pairs: list[str]


class RiskChangesRequest(BaseModel):
    changes: dict[str, SettingInput]


class RiskSaveRequest(RiskChangesRequest):
    confirmation: str = Field(max_length=50)


class RiskPreview(BaseModel):
    changes: list[PolicyChange]
    increases_risk: bool
    required_confirmation: Literal["INCREASE RISK", "CONFIRM"]
    fields: list[SettingField]  # the policy as it would be


class RiskSaved(BaseModel):
    changes: list[PolicyChange]
    increases_risk: bool
    backup: str
    saved_at: str
    fields: list[SettingField]


class AuditEntry(BaseModel):
    time: str
    event: str
    confirmation: str
    increases_risk: bool
    changes: list[PolicyChange]
    backup: str


def settings_router(editor: PolicyEditor, audit_log: Path, write: Callable[..., None]) -> APIRouter:
    router = APIRouter(prefix="/api/settings/risk")
    session = [Depends(write)]

    def fields_or_409() -> RiskPolicy:
        try:
            return editor.current()
        except RiskPolicyError as e:
            raise HTTPException(status_code=409, detail=f"the risk file is not valid: {e}") from e

    @router.get("")
    def get_settings() -> RiskSettingsView:
        pairs = sorted(INSTRUMENTS)
        try:
            policy = editor.current()
        except RiskPolicyError as e:
            return RiskSettingsView(valid=False, error=str(e), fields=[], available_pairs=pairs)
        return RiskSettingsView(
            valid=True, error=None, fields=_fields(policy), available_pairs=pairs
        )

    @router.post("/preview", dependencies=session)
    def preview(body: RiskChangesRequest) -> RiskPreview:
        fields_or_409()
        result = _guarded(lambda: editor.preview(body.changes))
        return RiskPreview(
            changes=result.changes,
            increases_risk=result.increases_risk,
            required_confirmation=_confirmation(result),
            fields=_fields(result.policy),
        )

    @router.post("", dependencies=session)
    def save(body: RiskSaveRequest) -> RiskSaved:
        fields_or_409()
        saved = _guarded(lambda: editor.save(body.changes, body.confirmation))
        return RiskSaved(
            changes=saved.preview.changes,
            increases_risk=saved.preview.increases_risk,
            backup=str(saved.backup),
            saved_at=saved.saved_at.isoformat(),
            fields=_fields(saved.preview.policy),
        )

    @router.get("/audit")
    def audit() -> list[AuditEntry]:
        return _read_audit(audit_log)

    return router


def _guarded[T](action: Callable[[], T]) -> T:
    try:
        return action()
    except (UnknownOrFrozenSetting, InvalidChange, NoChanges, WrongConfirmation) as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except RiskPolicyError as e:
        raise HTTPException(status_code=409, detail=f"the risk file is not valid: {e}") from e


def _confirmation(preview: PolicyPreview) -> Literal["INCREASE RISK", "CONFIRM"]:
    return "INCREASE RISK" if preview.increases_risk else "CONFIRM"


def _fields(policy: RiskPolicy) -> list[SettingField]:
    out = [
        SettingField(
            path=path,
            label=label,
            value=setting_value(policy, path),
            editable=True,
            kind=_kind(path),
            choices=IMPACTS if path == "news_blackout.impact" else [],
        )
        for path, label in EDITABLE.items()
    ]
    for path, reason in FROZEN.items():
        out.append(
            SettingField(
                path=path,
                label=_FROZEN_LABELS[path],
                value=_frozen_value(policy, path),
                editable=False,
                note=reason,
                kind="flag" if isinstance(_frozen_value(policy, path), bool) else "text",
            )
        )
    return out


def _frozen_value(policy: RiskPolicy, path: str) -> Any:
    value: Any = policy
    for name in path.split("."):
        value = getattr(value, name)
    return str(value) if isinstance(value, Path) else value


def _kind(path: str) -> Literal["percent", "count", "pairs", "choice", "multiplier", "leverage"]:
    if path == "allowed_pairs":
        return "pairs"
    if path == "news_blackout.impact":
        return "choice"
    if path in _COUNTS:
        return "count"
    if path == "shock.elevated_size_multiplier":
        return "multiplier"
    if path == "leverage.max_leverage":
        return "leverage"
    return "percent"


def _read_audit(path: Path) -> list[AuditEntry]:
    """The entries, newest first. A line that is not an entry is skipped."""
    if not path.is_file():
        return []
    entries: list[AuditEntry] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entries.append(AuditEntry.model_validate(json.loads(line)))
        except ValueError:
            continue
    return entries[::-1]
