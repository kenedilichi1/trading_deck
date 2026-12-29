"""Durable JSONL journal for crypto execution decisions."""

from pathlib import Path

from desk.operations.application.crypto_executor import CryptoDecisionEntry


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

    def read_recent(self, limit: int = 50) -> tuple[CryptoDecisionEntry, ...]:
        if limit <= 0 or not self._path.exists():
            return ()
        lines = [
            line for line in self._path.read_text(encoding="utf-8").splitlines() if line.strip()
        ]
        recent = lines[-limit:]
        return tuple(CryptoDecisionEntry.model_validate_json(line) for line in reversed(recent))
