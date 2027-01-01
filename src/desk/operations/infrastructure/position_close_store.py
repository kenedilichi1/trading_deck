"""A durable, idempotent copy of the exchange's position-close history (JSONL).

The exchange only keeps a limited history, so every fetch is merged into this file. Merging the
same close twice changes nothing, which keeps the ledger free of duplicates after restarts."""

import logging
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from desk.trading.domain.position_close import PositionClose

_log = logging.getLogger(__name__)
_Key = tuple[str, str, datetime | None, datetime]


class JsonlPositionCloseStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def read_all(self) -> tuple[PositionClose, ...]:
        """Every stored close, oldest first; corrupt lines are skipped. A later line for the same
        close (same contract, side, first-open time and close time) replaces the earlier one."""
        return self._ordered(self._read_keyed().values())

    def _read_keyed(self) -> dict[_Key, PositionClose]:
        closes: dict[_Key, PositionClose] = {}
        if not self._path.is_file():
            return closes
        for line in self._path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                record = PositionClose.model_validate_json(line)
            except ValueError as exc:
                _log.warning("skipping corrupt position-close line in %s: %s", self._path, exc)
                continue
            closes[record.natural_key] = record
        return closes

    def merge(self, closes: Iterable[PositionClose]) -> tuple[PositionClose, ...]:
        """Store the closes that are new or revised and return everything stored, oldest first.
        A revised close is appended; reading keeps the latest line for each close."""
        known = self._read_keyed()
        changed: dict[_Key, PositionClose] = {}
        for close in closes:
            if known.get(close.natural_key) != close:
                changed[close.natural_key] = close
        if changed:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as fh:
                for close in changed.values():
                    fh.write(close.model_dump_json() + "\n")
            known.update(changed)
        return self._ordered(known.values())

    @staticmethod
    def _ordered(closes: Iterable[PositionClose]) -> tuple[PositionClose, ...]:
        return tuple(sorted(closes, key=lambda c: c.sort_key))
