"""The trial registry on disk: one JSON line per trial in runtime/research_trials.jsonl.

Append-only (a line is never rewritten or removed) and idempotent (a trial whose id is
already in the file is not added again). A line torn by a crash is skipped on reading, and
the next record starts on a fresh line.
"""

import logging
import threading
from pathlib import Path

from pydantic import ValidationError

from desk.research.domain.trial import Trial

_LOG = logging.getLogger(__name__)
_LOCK = threading.Lock()  # the dashboard's jobs run in threads of one process


class JsonlTrialStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def record(self, trial: Trial) -> bool:
        """Add `trial` unless its id is already stored. True when it was added."""
        line = trial.model_dump_json()
        with _LOCK:
            if self._has(trial.trial_id):
                return False
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("ab") as f:
                torn = f.tell() > 0 and not self._ends_with_newline()
                f.write((b"\n" if torn else b"") + line.encode() + b"\n")
            return True

    def all(self) -> list[Trial]:
        if not self.path.is_file():
            return []
        trials = []
        with self.path.open(encoding="utf-8", errors="replace") as f:
            for number, raw in enumerate(f, start=1):
                if not raw.strip():
                    continue
                try:
                    trials.append(Trial.model_validate_json(raw))
                except ValidationError:
                    _LOG.warning("%s line %d is not a trial; skipped", self.path, number)
        return trials

    def _has(self, trial_id: str) -> bool:
        if not self.path.is_file():
            return False
        needle = f'{{"trial_id":"{trial_id}"'
        with self.path.open(encoding="utf-8", errors="replace") as f:
            return any(raw.startswith(needle) for raw in f)

    def _ends_with_newline(self) -> bool:
        with self.path.open("rb") as f:
            f.seek(-1, 2)
            return f.read(1) == b"\n"
