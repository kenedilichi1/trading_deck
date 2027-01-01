"""What a runner may tell its caller while it works, and how a caller stops it.

The CLI passes SILENT and prints the outcome; the dashboard's jobs pass a reporter that
records the log tail and progress and raises Cancelled at a checkpoint when the owner cancels.
"""

from collections.abc import Sequence
from typing import Protocol


class Cancelled(Exception):
    """Raised at a checkpoint when the caller asked the run to stop."""


class RunFailed(Exception):
    """The run could not start or finish; `lines` say why, one message per line."""

    def __init__(self, *lines: str) -> None:
        super().__init__("; ".join(lines))
        self.lines: Sequence[str] = lines


class Reporter(Protocol):
    def log(self, line: str) -> None: ...

    def progress(self, fraction: float) -> None:
        """How far along the run is, in [0, 1]."""
        ...

    def checkpoint(self) -> None:
        """Called between steps; raises Cancelled if the run should stop."""
        ...


class SilentReporter:
    def log(self, line: str) -> None:
        pass

    def progress(self, fraction: float) -> None:
        pass

    def checkpoint(self) -> None:
        pass


SILENT = SilentReporter()


class NetworkRunFailed(RunFailed):
    """The run failed because the exchange or data source could not be reached."""
