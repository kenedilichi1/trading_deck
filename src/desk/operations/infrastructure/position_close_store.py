"""A durable, idempotent copy of the exchange's position-close history (JSONL).

The exchange only keeps a limited history, so every fetch is merged into this file. Merging the
same close twice changes nothing, which keeps the ledger free of duplicates after restarts."""

import logging
from collections.abc import Iterable
from pathlib import Path

from desk.trading.domain.position_close import PositionClose

_log = logging.getLogger(__name__)


class JsonlPositionCloseStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def read_all(self) -> tuple[PositionClose, ...]:
        """Every stored close, oldest first; corrupt lines are skipped."""
        if not self._path.is_file():
            return ()
        closes: dict[str, PositionClose] = {}
        for line in self._path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                record = PositionClose.model_validate_json(line)
            except ValueError as exc:
                _log.warning("skipping corrupt position-close line in %s: %s", self._path, exc)
                continue
            closes.setdefault(record.model_dump_json(), record)
        return self._ordered(closes.values())

    def merge(self, closes: Iterable[PositionClose]) -> tuple[PositionClose, ...]:
        """Store the closes not seen before and return everything stored, oldest first."""
        known = {c.model_dump_json(): c for c in self.read_all()}
        fresh = {c.model_dump_json(): c for c in closes if c.model_dump_json() not in known}
        if fresh:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as fh:
                for key in fresh:
                    fh.write(key + "\n")
            known.update(fresh)
        return self._ordered(known.values())

    @staticmethod
    def _ordered(closes: Iterable[PositionClose]) -> tuple[PositionClose, ...]:
        return tuple(sorted(closes, key=lambda c: (c.closed_at, c.symbol, c.side.value)))
