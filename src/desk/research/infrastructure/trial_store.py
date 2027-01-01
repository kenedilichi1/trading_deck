"""The trial registry on disk: JSON lines in runtime/research_trials.jsonl.

Append-only: a line is never rewritten or removed. A trial is identified by what was varied
(research.domain.trial), so running it again on newer data appends a line with the same id
and the latest line is the current result; reading returns one trial per id. Recording a
result that changed nothing (same returns, same data, same kinds of run) appends nothing,
and the kinds of run accumulate across runs. A line torn by a crash is skipped on reading,
and the next record starts on a fresh line.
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
        """Store `trial`. False when it changes nothing about what is already stored."""
        with _LOCK:
            previous = self._latest(trial.trial_id)
            if previous is not None:
                kinds = tuple(dict.fromkeys((*previous.kinds, *trial.kinds)))
                trial = trial.model_copy(update={"kinds": kinds})
                if trial.model_dump(exclude={"recorded_at"}) == previous.model_dump(
                    exclude={"recorded_at"}
                ):
                    return False
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("ab") as f:
                torn = f.tell() > 0 and not self._ends_with_newline()
                f.write((b"\n" if torn else b"") + trial.model_dump_json().encode() + b"\n")
            return True

    def all(self) -> list[Trial]:
        """One trial per id, the latest result of each, in order of first appearance."""
        latest: dict[str, Trial] = {}
        for trial in self._lines():
            latest[trial.trial_id] = trial
        return list(latest.values())

    def _latest(self, trial_id: str) -> Trial | None:
        found = None
        for trial in self._lines():
            if trial.trial_id == trial_id:
                found = trial
        return found

    def _lines(self) -> list[Trial]:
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

    def _ends_with_newline(self) -> bool:
        with self.path.open("rb") as f:
            f.seek(-1, 2)
            return f.read(1) == b"\n"
