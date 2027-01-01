"""The last consistency-check results per spec file, in one small JSON file
(runtime/validation_checks.json), written atomically."""

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from desk.strategies.application.ports import StoredChecks
from desk.strategies.domain.consistency import ConsistencyCheck

_LOG = logging.getLogger(__name__)


class JsonCheckResults:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self, key: str) -> StoredChecks | None:
        raw = self._read().get(key)
        if raw is None:
            return None
        try:
            return StoredChecks(
                spec_hash=str(raw["spec_hash"]),
                checks=tuple(
                    ConsistencyCheck(
                        c["name"], c["status"], c["summary"], tuple(c.get("details", ()))
                    )
                    for c in raw["checks"]
                ),
                checked_on=str(raw["checked_on"]),
                checked_at=datetime.fromisoformat(raw["checked_at"]),
            )
        except (KeyError, TypeError, ValueError):
            _LOG.warning("stored check results for %s are unreadable; ignored", key)
            return None

    def save(self, key: str, results: StoredChecks) -> None:
        data = self._read()
        data[key] = {
            "spec_hash": results.spec_hash,
            "checks": [
                {
                    "name": c.name,
                    "status": c.status,
                    "summary": c.summary,
                    "details": list(c.details),
                }
                for c in results.checks
            ],
            "checked_on": results.checked_on,
            "checked_at": results.checked_at.isoformat(),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temp, self.path)

    def _read(self) -> dict[str, Any]:
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return cast(dict[str, Any], loaded) if isinstance(loaded, dict) else {}
