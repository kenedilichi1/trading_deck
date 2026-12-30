"""Durable JSONL journal for crypto execution decisions."""

import logging
from pathlib import Path

from desk.operations.application.crypto_executor import CryptoDecisionEntry

_log = logging.getLogger(__name__)


class JsonlCryptoDecisionJournal:
    """Append-only JSONL implementation of `CryptoDecisionJournal`."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def record(self, entry: CryptoDecisionEntry) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(entry.model_dump_json() + "\n")

    def read_all(self) -> tuple[CryptoDecisionEntry, ...]:
        """Return all valid recorded entries newest-first, skipping corrupt/truncated lines."""
        if not self._path.is_file():
            return ()
        raw_lines = self._path.read_text(encoding="utf-8", errors="replace").splitlines()
        entries: list[CryptoDecisionEntry] = []
        for idx, line in enumerate(reversed(raw_lines), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                entries.append(CryptoDecisionEntry.model_validate_json(stripped))
            except ValueError as exc:
                _log.warning(
                    "skipping corrupt crypto journal line (-%d) in %s: %s",
                    idx,
                    self._path,
                    exc,
                )
        return tuple(entries)

    def read_recent(self, limit: int = 50) -> tuple[CryptoDecisionEntry, ...]:
        if limit <= 0:
            return ()
        return self.read_all()[:limit]
