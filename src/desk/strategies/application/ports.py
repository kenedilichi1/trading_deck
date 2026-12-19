from collections.abc import Sequence
from pathlib import Path
from typing import Protocol


class SpecFileError(Exception):
    """A spec file that can't be read or parsed. The message names the file and the problem."""


class SpecFiles(Protocol):
    def find(self, paths: Sequence[Path]) -> list[Path]:
        """Expand folders to their *.yaml files (sorted); other paths pass through as given."""
        ...

    def load(self, path: Path) -> object:
        """The parsed content of one spec file. Raises SpecFileError."""
        ...
