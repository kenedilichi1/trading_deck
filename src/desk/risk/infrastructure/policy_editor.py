"""Edit config/risk.yaml on the owner's behalf, from the authenticated dashboard page.

The file is owner-only for build agents (the settings deny rules stay). This is the owner's own
action: a change is validated with `RiskPolicy`, needs a typed confirmation, keeps the file's
comments and layout (ruamel.yaml round trip), is written atomically after the old file is
copied to a backup, and is appended to an audit log. Frozen settings (account_mode, the kill
flag path, require_stop_loss) are refused. All locations are injectable so tests use copies.
"""

import io
import json
import os
import shutil
import tempfile
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import ValidationError
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from desk.risk.domain.policy import RiskPolicy
from desk.risk.domain.policy_changes import (
    PolicyChange,
    apply_changes,
    diff_policies,
    setting_value,
)
from desk.risk.infrastructure.policy_file import load_risk_policy
from desk.shared.infrastructure.yaml_file import UniqueKeyLoader, load_yaml

INCREASE_CONFIRMATION: Final = "INCREASE RISK"
PLAIN_CONFIRMATION: Final = "CONFIRM"


_SAVE_LOCK = threading.Lock()


class InvalidChange(ValueError):
    """The changes make an invalid policy."""


class NoChanges(ValueError):
    """The changes leave every setting as it is."""


class WrongConfirmation(ValueError):
    def __init__(self, required: str) -> None:
        super().__init__(f"type {required} to confirm")
        self.required = required


@dataclass(frozen=True)
class PolicyPreview:
    policy: RiskPolicy
    changes: list[PolicyChange]
    increases_risk: bool

    @property
    def required_confirmation(self) -> str:
        return INCREASE_CONFIRMATION if self.increases_risk else PLAIN_CONFIRMATION


@dataclass(frozen=True)
class SavedPolicy:
    preview: PolicyPreview
    backup: Path
    saved_at: datetime


class PolicyEditor:
    def __init__(
        self,
        path: Path,
        backups_dir: Path,
        audit_log: Path,
        *,
        clock: Callable[[], datetime],
    ) -> None:
        self._path = path
        self._backups = backups_dir
        self._audit = audit_log
        self._clock = clock

    def current(self) -> RiskPolicy:
        return load_risk_policy(self._path)

    def preview(self, changes: Mapping[str, Any]) -> PolicyPreview:
        """What the changes would do. Raises UnknownOrFrozenSetting, InvalidChange or
        RiskPolicyError (the file as it is now is not a valid policy)."""
        before = self.current()
        try:
            raw = load_yaml(self._path)
            after = apply_changes(raw, changes)
        except ValidationError as e:
            raise InvalidChange(_describe(e)) from e
        diff = diff_policies(before, after)
        return PolicyPreview(after, diff, any(c.increases_risk for c in diff))

    def save(self, changes: Mapping[str, Any], confirmation: str) -> SavedPolicy:
        # One save at a time: overlapping saves must not silently undo each other.
        with _SAVE_LOCK:
            return self._save(changes, confirmation)

    def _save(self, changes: Mapping[str, Any], confirmation: str) -> SavedPolicy:
        preview = self.preview(changes)
        if not preview.changes:
            raise NoChanges("these values are the ones already set")
        if confirmation != preview.required_confirmation:
            raise WrongConfirmation(preview.required_confirmation)
        text = self._edited_text(preview)
        self._check_round_trip(text, preview.policy)
        now = self._clock()
        backup = self._backup(now)
        self._write_atomically(text)
        self._append_audit(now, preview, confirmation, backup)
        return SavedPolicy(preview, backup, now)

    # --- the file ----------------------------------------------------------------------------

    def _edited_text(self, preview: PolicyPreview) -> str:
        yaml_rt = YAML()
        yaml_rt.preserve_quotes = True
        yaml_rt.indent(mapping=2, sequence=4, offset=2)
        yaml_rt.width = 4096
        data = yaml_rt.load(self._path.read_text(encoding="utf-8"))
        for change in preview.changes:
            *parents, leaf = change.field.split(".")
            section: Any = data
            for name in parents:
                if name not in section:
                    section[name] = CommentedMap()
                section = section[name]
            _set(section, leaf, _yaml_value(preview.policy, change.field))
        out = io.StringIO()
        yaml_rt.dump(data, out)
        return out.getvalue()

    def _check_round_trip(self, text: str, expected: RiskPolicy) -> None:
        try:
            written = RiskPolicy.model_validate(yaml.load(text, Loader=UniqueKeyLoader))
        except (yaml.YAMLError, ValidationError) as e:
            raise InvalidChange(f"the edited file would not load: {e}") from e
        if written != expected:
            raise InvalidChange("the edited file would not hold the values asked for")

    def _backup(self, now: datetime) -> Path:
        self._backups.mkdir(parents=True, exist_ok=True)
        stem = f"risk-{now:%Y%m%dT%H%M%SZ}"
        target, n = self._backups / f"{stem}.yaml", 1
        while target.exists():
            target, n = self._backups / f"{stem}-{n}.yaml", n + 1
        shutil.copy2(self._path, target)
        return target

    def _write_atomically(self, text: str) -> None:
        fd, temp = tempfile.mkstemp(dir=self._path.parent, prefix=".risk-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            shutil.copymode(self._path, temp)
            os.replace(temp, self._path)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise

    def _append_audit(
        self, now: datetime, preview: PolicyPreview, confirmation: str, backup: Path
    ) -> None:
        entry = {
            "time": now.isoformat(),
            "event": "risk_settings_saved",
            "confirmation": confirmation,
            "increases_risk": preview.increases_risk,
            "changes": [c.model_dump(mode="json") for c in preview.changes],
            "backup": str(backup),
        }
        self._audit.parent.mkdir(parents=True, exist_ok=True)
        with self._audit.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")


def _set(section: Any, key: str, value: Any) -> None:
    """Assign into a ruamel mapping, replacing a list in place so its comments stay."""
    current = section.get(key)
    if isinstance(value, list) and isinstance(current, CommentedSeq):
        current[:] = value
    else:
        section[key] = value


def _yaml_value(policy: RiskPolicy, path: str) -> Any:
    value = setting_value(policy, path)
    if isinstance(value, str) and path not in ("news_blackout.impact",):
        number = Decimal(value)
        return int(number) if number == number.to_integral_value() else float(number)
    return value


def _describe(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or 'policy'}: {e['msg']}" for e in error.errors()
    )
