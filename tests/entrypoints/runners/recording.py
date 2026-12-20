"""A Reporter that records what a runner told it, and can cancel after a number of checks."""

from desk.entrypoints.runners.progress import Cancelled


class RecordingReporter:
    def __init__(self, *, cancel_at_check: int | None = None) -> None:
        self.lines: list[str] = []
        self.fractions: list[float] = []
        self.checks = 0
        self._cancel_at = cancel_at_check

    def log(self, line: str) -> None:
        self.lines.append(line)

    def progress(self, fraction: float) -> None:
        self.fractions.append(fraction)

    def checkpoint(self) -> None:
        self.checks += 1
        if self._cancel_at is not None and self.checks >= self._cancel_at:
            raise Cancelled
