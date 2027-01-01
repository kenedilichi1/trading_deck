"""Durable, atomic JSON state for strategy pauses (`runtime/crypto_strategy_pauses.json`).

One entry per (desk, strategy). Fail-closed: a corrupt or unreadable file raises
`StrategyPauseStoreError`, and the caller treats every strategy as paused rather than
forgetting a pause."""

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.domain.strategy_pause import StrategyPauseEntry

_VERSION = 1


class StrategyPauseStoreError(RuntimeError):
    """The pause state is corrupt or cannot be read or written."""


def _key(desk: str, strategy: str) -> str:
    return f"{desk}:{strategy}"


class JsonStrategyPauseStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    def read_all(self) -> dict[tuple[AutopilotDesk, str], StrategyPauseEntry]:
        with self._lock:
            return self._read()

    def get(self, desk: AutopilotDesk, strategy: str) -> StrategyPauseEntry | None:
        return self.read_all().get((desk, strategy))

    def save(self, entry: StrategyPauseEntry) -> None:
        """Write `entry` (replacing the same desk and strategy), atomically. A corrupt file is
        never overwritten."""
        with self._lock:
            entries = self._read()
            entries[(entry.desk, entry.strategy)] = entry
            body = {
                "version": _VERSION,
                "entries": {
                    _key(desk, strategy): value.model_dump(mode="json")
                    for (desk, strategy), value in sorted(entries.items())
                },
            }
            self._write(json.dumps(body, indent=2, sort_keys=True) + "\n")

    def _read(self) -> dict[tuple[AutopilotDesk, str], StrategyPauseEntry]:
        if not self._path.exists():
            return {}
        try:
            raw: Any = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise StrategyPauseStoreError(f"{self._path}: unreadable ({exc})") from exc
        if not isinstance(raw, dict) or raw.get("version") != _VERSION:
            raise StrategyPauseStoreError(f"{self._path}: not a version {_VERSION} pause file")
        rows = raw.get("entries")
        if not isinstance(rows, dict):
            raise StrategyPauseStoreError(f"{self._path}: entries must be an object")
        found: dict[tuple[AutopilotDesk, str], StrategyPauseEntry] = {}
        for name, row in rows.items():
            try:
                entry = StrategyPauseEntry.model_validate(row)
            except ValidationError as exc:
                raise StrategyPauseStoreError(f"{self._path}: bad entry {name!r} ({exc})") from exc
            if name != _key(entry.desk, entry.strategy):
                raise StrategyPauseStoreError(f"{self._path}: entry {name!r} is misfiled")
            found[(entry.desk, entry.strategy)] = entry
        return found

    def _write(self, text: str) -> None:
        tmp_name: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(dir=self._path.parent, prefix=".pauses-", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._path)
            tmp_name = None
        except OSError as exc:
            raise StrategyPauseStoreError(f"{self._path}: cannot be written ({exc})") from exc
        finally:
            if tmp_name is not None:
                Path(tmp_name).unlink(missing_ok=True)
