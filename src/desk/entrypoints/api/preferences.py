"""Dashboard owner preferences (planning balance, setup status, chosen $100 path).

Stored separately in runtime/preferences.json — never touches config/risk.yaml or account_mode.
"""

import json
import os
import tempfile
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, field_validator

MAX_BALANCE = Decimal("100000000")


class DashboardPreferences(BaseModel):
    account_balance: str = "100"
    wizard_completed: bool = False
    account_path: Literal["demo", "percent", "cent"] = "demo"

    @field_validator("account_balance")
    @classmethod
    def _positive_balance(cls, value: str) -> str:
        text = value.strip()
        try:
            amount = Decimal(text)
        except InvalidOperation as e:
            raise ValueError("enter a valid dollar amount") from e
        if not amount.is_finite() or amount <= 0 or amount > MAX_BALANCE:
            raise ValueError("balance must be greater than 0 and at most 100,000,000")
        return text


def _load(path: Path) -> DashboardPreferences:
    if not path.is_file():
        return DashboardPreferences()
    try:
        return DashboardPreferences.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return DashboardPreferences()


def _save(path: Path, prefs: DashboardPreferences) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".preferences-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(prefs.model_dump(mode="json"), f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def preferences_router(path: Path, write: Callable[..., None]) -> APIRouter:
    router = APIRouter(prefix="/api/preferences")

    @router.get("")
    def get_preferences() -> DashboardPreferences:
        return _load(path)

    @router.post("", dependencies=[Depends(write)])
    def save_preferences(body: DashboardPreferences) -> DashboardPreferences:
        _save(path, body)
        return body

    return router
