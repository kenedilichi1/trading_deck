"""Durable JSONL journal for crypto execution decisions."""

import json
import logging
from pathlib import Path

from desk.operations.application.crypto_executor import CryptoDecisionEntry

_log = logging.getLogger(__name__)


_KNOWN_KEYS = frozenset(CryptoDecisionEntry.model_fields)


def _parse_entry(line: str) -> CryptoDecisionEntry:
    """Read tolerantly: a key this build does not know (written by a newer build) is ignored, so
    the row is still seen (`already_processed` depends on it). Writing stays strict."""
    raw = json.loads(line)
    if not isinstance(raw, dict):
        raise ValueError("journal line is not an object")
    return CryptoDecisionEntry.model_validate({k: v for k, v in raw.items() if k in _KNOWN_KEYS})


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
            # exclude_none: a row without a take-profit has no such key, so an older build's
            # strict model can still read it.
            fh.write(entry.model_dump_json(exclude_none=True) + "\n")

    def read_all(self) -> tuple[CryptoDecisionEntry, ...]:
        """Return all valid recorded entries newest-first, skipping corrupt/truncated lines."""
        if not self._path.is_file():
            return ()
        raw_lines = self._path.read_text(encoding="utf-8", errors="replace").splitlines()
        return self._parse_newest_first(raw_lines)

    def _tail_lines(self, limit: int) -> list[str]:
        """About the last `limit` lines (a few more, never fewer), reading only the file's tail."""
        chunk = 64 * 1024
        with self._path.open("rb") as fh:
            size = fh.seek(0, 2)
            pos = size
            data = b""
            while pos > 0 and data.count(b"\n") <= limit + 1:
                step = min(chunk, pos)
                pos -= step
                fh.seek(pos)
                data = fh.read(step) + data
        lines = data.decode("utf-8", errors="replace").splitlines()
        return lines[1:] if pos > 0 and lines else lines  # the first line may be cut

    def _parse_newest_first(self, raw_lines: list[str]) -> tuple[CryptoDecisionEntry, ...]:
        entries: list[CryptoDecisionEntry] = []
        for idx, line in enumerate(reversed(raw_lines), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                entries.append(_parse_entry(stripped))
            except ValueError as exc:
                _log.warning(
                    "skipping corrupt crypto journal line (-%d) in %s: %s",
                    idx,
                    self._path,
                    exc,
                )
        return tuple(entries)

    def read_recent(self, limit: int = 50) -> tuple[CryptoDecisionEntry, ...]:
        if limit <= 0 or not self._path.is_file():
            return ()
        return self._parse_newest_first(self._tail_lines(limit))[:limit]
